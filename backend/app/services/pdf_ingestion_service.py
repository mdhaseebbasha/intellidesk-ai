"""PDF ingestion service for the IntelliDesk AI RAG knowledge base."""

from dataclasses import dataclass, field
import hashlib
import logging
from pathlib import Path
import re
from typing import Optional

from app.services.chroma_service import ChromaService, ChromaServiceError, get_chroma_service
from app.services.embedding_service import (
    EmbeddingService,
    EmbeddingServiceError,
    get_embedding_service,
)

logger = logging.getLogger("intellidesk.services.pdf_ingestion")

BASE_DIR = Path(__file__).resolve().parent.parent.parent
DEFAULT_KNOWLEDGE_BASE_DIR = BASE_DIR / "data" / "knowledge_base"
DEFAULT_CHUNK_SIZE = 800
DEFAULT_CHUNK_OVERLAP = 120

_ENTRY_HEADER_RE = re.compile(r"^((?:KB-[A-Z]+-\d+|HIST-\d+)\s+[—-]\s+.+)$")
_CONTINUATION_START_RE = re.compile(
    r"^(?:Category|Diagnostic question|Approved procedure|Verification|Escalation|"
    r"Reported issue|Reference|Recorded action|Simulated outcome|Status)\s*:",
    re.IGNORECASE,
)
_BOILERPLATE_LINE_PATTERNS = (
    re.compile(r"^NexaTech Solutions\s*[•·|]\s*SIMULATED\s*[•·|]\s*v\d+(?:\.\d+)?(?:\s+\d+)?$", re.IGNORECASE),
    re.compile(r"^NexaTech Solutions\s*\|\s*Simulated IT knowledge base\s*\|\s*v\d+(?:\.\d+)?$", re.IGNORECASE),
)


class PDFIngestionError(Exception):
    """Raised for invalid ingestion configuration or directory issues."""


@dataclass(frozen=True)
class TextChunk:
    """Represents one extracted, chunked segment ready for embedding and storage."""

    chunk_id: str
    document_id: str
    source_filename: str
    page_number: int
    document_category: str
    chunk_index: int
    text: str
    file_hash: str
    chunk_config: str


@dataclass
class PDFFileReport:
    """Per-file outcome reported by PDFIngestionService."""

    filename: str
    status: str  # "ingested" | "updated" | "unchanged" | "failed"
    pages_total: int = 0
    pages_extracted: int = 0
    skipped_pages: int = 0
    chunks_created: int = 0
    chunks_stored: int = 0
    error: Optional[str] = None


@dataclass
class IngestionSummary:
    """Aggregate summary across an ingestion run."""

    knowledge_base_dir: str
    collection_name: str
    pdfs_discovered: int = 0
    pdfs_processed: int = 0
    pdfs_ingested: int = 0
    pdfs_updated: int = 0
    pdfs_unchanged: int = 0
    pdfs_failed: int = 0
    pages_extracted: int = 0
    skipped_pages: int = 0
    chunks_created: int = 0
    total_collection_count: int = 0
    file_reports: list[PDFFileReport] = field(default_factory=list)
    failures: list[str] = field(default_factory=list)


def _compute_sha256(file_path: Path) -> str:
    """Compute SHA-256 hex digest of a file."""
    hasher = hashlib.sha256()
    with file_path.open("rb") as handle:
        for block in iter(lambda: handle.read(65536), b""):
            hasher.update(block)
    return hasher.hexdigest()


def _derive_document_category(pdf_path: Path) -> str:
    """Derive a normalized document category slug from a PDF filename."""
    stem = pdf_path.stem.strip().lower()
    cleaned = re.sub(r"^\d+_", "", stem)
    cleaned = re.sub(r"[^a-z0-9_]+", "_", cleaned).strip("_")
    return cleaned or "general"


def _derive_document_id(pdf_path: Path) -> str:
    """Derive a stable, filesystem-safe document ID from the PDF filename."""
    stem = re.sub(r"[^a-zA-Z0-9_-]+", "_", pdf_path.stem.strip()).strip("_")
    return stem or hashlib.sha256(pdf_path.name.encode("utf-8")).hexdigest()[:12]


def _clean_page_text(raw_text: str) -> str:
    """Normalize extracted PDF page text and strip repeating boilerplate headers/footers."""
    cleaned_lines: list[str] = []
    for raw_line in raw_text.splitlines():
        line = " ".join(raw_line.split()).strip()
        if not line:
            if cleaned_lines and cleaned_lines[-1] != "":
                cleaned_lines.append("")
            continue
        if any(pattern.match(line) for pattern in _BOILERPLATE_LINE_PATTERNS):
            continue
        cleaned_lines.append(line)

    while cleaned_lines and cleaned_lines[0] == "":
        cleaned_lines.pop(0)
    while cleaned_lines and cleaned_lines[-1] == "":
        cleaned_lines.pop()

    return "\n".join(cleaned_lines)


def _split_long_block(text: str, chunk_size: int, chunk_overlap: int) -> list[str]:
    """Split an oversized text block cleanly along line, sentence, or word boundaries."""
    cleaned = text.strip()
    if not cleaned:
        return []
    if len(cleaned) <= chunk_size:
        return [cleaned]

    chunks: list[str] = []
    start = 0
    text_len = len(cleaned)

    while start < text_len:
        end = min(start + chunk_size, text_len)
        if end < text_len:
            window = cleaned[start:end]
            split_at = -1
            for sep in ("\n\n", "\n", ". ", "; ", " "):
                pos = window.rfind(sep)
                if pos > chunk_size // 3:
                    split_at = start + pos + len(sep)
                    break
            if split_at > start:
                end = split_at

        piece = cleaned[start:end].strip()
        if piece:
            chunks.append(piece)

        if end >= text_len:
            break

        next_start = max(end - chunk_overlap, start + 1)
        # Advance to next word start if overlap lands inside a word.
        if next_start < text_len and next_start > 0 and not cleaned[next_start - 1].isspace():
            next_space = cleaned.find(" ", next_start, end)
            if next_space != -1 and next_space + 1 < end:
                next_start = next_space + 1
        start = next_start

    return chunks


def _split_into_semantic_blocks(page_text: str) -> list[str]:
    """Group page lines into semantic entry blocks (KB-*/HIST-* or paragraphs)."""
    blocks: list[str] = []
    current_lines: list[str] = []

    for line in page_text.splitlines():
        stripped = line.strip()
        if not stripped:
            if current_lines:
                blocks.append("\n".join(current_lines))
                current_lines = []
            continue

        if _ENTRY_HEADER_RE.match(stripped) and current_lines:
            blocks.append("\n".join(current_lines))
            current_lines = [stripped]
            continue

        current_lines.append(stripped)

    if current_lines:
        blocks.append("\n".join(current_lines))

    return [b for b in blocks if b.strip()]


def chunk_page_text(
    page_text: str,
    *,
    chunk_size: int,
    chunk_overlap: int,
) -> list[str]:
    """Chunk a single page's cleaned text into non-empty, boundary-aware chunks."""
    blocks = _split_into_semantic_blocks(page_text)
    if not blocks:
        return []

    chunks: list[str] = []
    current_parts: list[str] = []
    current_len = 0

    for block in blocks:
        if len(block) > chunk_size:
            if current_parts:
                chunks.append("\n\n".join(current_parts))
                current_parts = []
                current_len = 0
            chunks.extend(_split_long_block(block, chunk_size, chunk_overlap))
            continue

        separator_len = 2 if current_parts else 0
        if current_len + separator_len + len(block) <= chunk_size:
            current_parts.append(block)
            current_len += separator_len + len(block)
        else:
            if current_parts:
                chunks.append("\n\n".join(current_parts))
            # Preserve overlap from the trailing part if it fits cleanly before the next block.
            if chunk_overlap > 0 and current_parts:
                tail = current_parts[-1]
                overlap_text = tail[-chunk_overlap:].strip()
                if overlap_text and len(overlap_text) + 2 + len(block) <= chunk_size and overlap_text != block:
                    current_parts = [overlap_text, block]
                    current_len = len(overlap_text) + 2 + len(block)
                    continue
            current_parts = [block]
            current_len = len(block)

    if current_parts:
        chunks.append("\n\n".join(current_parts))

    return [c.strip() for c in chunks if c and c.strip()]


class PDFIngestionService:
    """Service for idempotent PDF extraction, chunking, embedding, and ChromaDB storage."""

    def __init__(
        self,
        *,
        knowledge_base_dir: Optional[Path] = None,
        chunk_size: int = DEFAULT_CHUNK_SIZE,
        chunk_overlap: int = DEFAULT_CHUNK_OVERLAP,
        embedding_service: Optional[EmbeddingService] = None,
        chroma_service: Optional[ChromaService] = None,
    ) -> None:
        if chunk_size <= 0:
            raise PDFIngestionError("chunk_size must be a positive integer.")
        if chunk_overlap < 0 or chunk_overlap >= chunk_size:
            raise PDFIngestionError("chunk_overlap must be >= 0 and smaller than chunk_size.")

        self.knowledge_base_dir = Path(knowledge_base_dir or DEFAULT_KNOWLEDGE_BASE_DIR)
        self.chunk_size = chunk_size
        self.chunk_overlap = chunk_overlap
        self.chunk_config = f"{chunk_size}:{chunk_overlap}"
        self.embedding_service = embedding_service or get_embedding_service()
        self.chroma_service = chroma_service or get_chroma_service()

    def _extract_and_chunk_pdf(
        self,
        pdf_path: Path,
        file_hash: str,
    ) -> tuple[list[TextChunk], int, int, int]:
        """Extract pages with PyMuPDF and produce validated non-empty chunks."""
        import pymupdf as fitz

        try:
            doc = fitz.open(pdf_path)
        except Exception as exc:
            raise ValueError(f"Corrupt or unreadable PDF file: {exc}") from exc

        try:
            pages_total = int(doc.page_count)
            if pages_total == 0:
                raise ValueError("PDF contains 0 pages.")

            document_id = _derive_document_id(pdf_path)
            document_category = _derive_document_category(pdf_path)

            all_chunks: list[TextChunk] = []
            pages_extracted = 0
            skipped_pages = 0
            saw_images = False
            last_entry_header: Optional[str] = None
            chunk_index = 0

            for page_idx in range(pages_total):
                page_number = page_idx + 1
                page = doc.load_page(page_idx)
                if page.get_images():
                    saw_images = True

                raw_text = page.get_text("text") or ""
                cleaned_text = _clean_page_text(raw_text)
                if not cleaned_text:
                    skipped_pages += 1
                    logger.warning(
                        "Skipped empty page %d in '%s'.", page_number, pdf_path.name
                    )
                    continue

                pages_extracted += 1
                lines = [ln for ln in cleaned_text.splitlines() if ln.strip()]
                if (
                    last_entry_header
                    and lines
                    and _CONTINUATION_START_RE.match(lines[0])
                    and not _ENTRY_HEADER_RE.match(lines[0])
                ):
                    cleaned_text = f"{last_entry_header} (continued)\n{cleaned_text}"

                for ln in lines:
                    header_match = _ENTRY_HEADER_RE.match(ln)
                    if header_match:
                        last_entry_header = header_match.group(1)

                page_chunks = chunk_page_text(
                    cleaned_text,
                    chunk_size=self.chunk_size,
                    chunk_overlap=self.chunk_overlap,
                )

                for piece in page_chunks:
                    chunk_id = f"{document_id}_p{page_number}_c{chunk_index}"
                    all_chunks.append(
                        TextChunk(
                            chunk_id=chunk_id,
                            document_id=document_id,
                            source_filename=pdf_path.name,
                            page_number=page_number,
                            document_category=document_category,
                            chunk_index=chunk_index,
                            text=piece,
                            file_hash=file_hash,
                            chunk_config=self.chunk_config,
                        )
                    )
                    chunk_index += 1

            if pages_extracted == 0 or len(all_chunks) == 0:
                if saw_images:
                    raise ValueError(
                        "Scanned PDF detected with no extractable text; OCR is required."
                    )
                raise ValueError("PDF contains no extractable text across all pages.")

            return all_chunks, pages_total, pages_extracted, skipped_pages
        finally:
            doc.close()

    def _get_existing_chunks_for_file(self, filename: str) -> tuple[list[str], list[dict]]:
        """Fetch existing ChromaDB chunk IDs and metadatas for a given source filename."""
        existing = self.chroma_service.get_contents(
            where={"source_filename": filename},
            limit=10000,
        )
        ids = list(existing.get("ids") or [])
        metadatas = list(existing.get("metadatas") or [])
        return ids, metadatas

    def ingest_pdf(self, pdf_path: Path, *, force: bool = False) -> PDFFileReport:
        """Ingest a single PDF idempotently into ChromaDB."""
        pdf_path = Path(pdf_path)
        if not pdf_path.is_file():
            return PDFFileReport(
                filename=pdf_path.name,
                status="failed",
                error=f"File not found: {pdf_path}",
            )

        try:
            file_hash = _compute_sha256(pdf_path)
            existing_ids, existing_metas = self._get_existing_chunks_for_file(pdf_path.name)
        except (OSError, ChromaServiceError) as exc:
            logger.exception("Failed pre-check for '%s'.", pdf_path.name)
            return PDFFileReport(
                filename=pdf_path.name,
                status="failed",
                error=str(exc),
            )

        is_unchanged = (
            not force
            and len(existing_ids) > 0
            and len(existing_metas) == len(existing_ids)
            and all(
                isinstance(meta, dict)
                and meta.get("file_hash") == file_hash
                and meta.get("chunk_config") == self.chunk_config
                for meta in existing_metas
            )
        )

        if is_unchanged:
            logger.info("Skipping unchanged PDF '%s' (%d existing chunks).", pdf_path.name, len(existing_ids))
            return PDFFileReport(
                filename=pdf_path.name,
                status="unchanged",
                chunks_created=0,
                chunks_stored=len(existing_ids),
            )

        try:
            chunks, pages_total, pages_extracted, skipped_pages = self._extract_and_chunk_pdf(
                pdf_path, file_hash
            )
        except Exception as exc:
            logger.warning("Failed to extract '%s': %s", pdf_path.name, exc)
            return PDFFileReport(
                filename=pdf_path.name,
                status="failed",
                error=str(exc),
            )

        try:
            embeddings = self.embedding_service.embed_texts([c.text for c in chunks])
            ids = [c.chunk_id for c in chunks]
            documents = [c.text for c in chunks]
            metadatas = [
                {
                    "source_filename": c.source_filename,
                    "page_number": c.page_number,
                    "document_category": c.document_category,
                    "chunk_index": c.chunk_index,
                    "document_id": c.document_id,
                    "chunk_id": c.chunk_id,
                    "file_hash": c.file_hash,
                    "chunk_config": c.chunk_config,
                }
                for c in chunks
            ]

            had_existing = len(existing_ids) > 0
            if had_existing:
                self.chroma_service.delete_documents(existing_ids)

            created_count = self.chroma_service.add_documents(
                ids=ids,
                documents=documents,
                embeddings=embeddings,
                metadatas=metadatas,
                upsert=True,
            )
            status = "updated" if had_existing else "ingested"
            logger.info(
                "PDF '%s' %s: %d pages extracted, %d skipped, %d chunks stored.",
                pdf_path.name,
                status,
                pages_extracted,
                skipped_pages,
                created_count,
            )
            return PDFFileReport(
                filename=pdf_path.name,
                status=status,
                pages_total=pages_total,
                pages_extracted=pages_extracted,
                skipped_pages=skipped_pages,
                chunks_created=created_count,
                chunks_stored=created_count,
            )
        except (EmbeddingServiceError, ChromaServiceError) as exc:
            logger.exception("Embedding/Chroma storage failed for '%s'.", pdf_path.name)
            return PDFFileReport(
                filename=pdf_path.name,
                status="failed",
                pages_total=pages_total,
                pages_extracted=pages_extracted,
                skipped_pages=skipped_pages,
                error=exc.message,
            )

    def ingest_directory(
        self,
        directory: Optional[Path] = None,
        *,
        force: bool = False,
    ) -> IngestionSummary:
        """Ingest all PDFs in the configured knowledge base directory."""
        target_dir = Path(directory or self.knowledge_base_dir)
        if not target_dir.is_dir():
            raise PDFIngestionError(f"Knowledge base directory not found: {target_dir}")

        pdf_files = sorted(target_dir.glob("*.pdf"))
        summary = IngestionSummary(
            knowledge_base_dir=str(target_dir),
            collection_name=self.chroma_service.collection_name,
            pdfs_discovered=len(pdf_files),
        )

        for pdf_path in pdf_files:
            report = self.ingest_pdf(pdf_path, force=force)
            summary.file_reports.append(report)
            summary.pdfs_processed += 1
            summary.pages_extracted += report.pages_extracted
            summary.skipped_pages += report.skipped_pages
            summary.chunks_created += report.chunks_created

            if report.status == "ingested":
                summary.pdfs_ingested += 1
            elif report.status == "updated":
                summary.pdfs_updated += 1
            elif report.status == "unchanged":
                summary.pdfs_unchanged += 1
            elif report.status == "failed":
                summary.pdfs_failed += 1
                summary.failures.append(f"{report.filename}: {report.error}")

        summary.total_collection_count = self.chroma_service.count()
        return summary


def get_pdf_ingestion_service(
    *,
    knowledge_base_dir: Optional[Path] = None,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    chunk_overlap: int = DEFAULT_CHUNK_OVERLAP,
    embedding_service: Optional[EmbeddingService] = None,
    chroma_service: Optional[ChromaService] = None,
) -> PDFIngestionService:
    """Create a PDFIngestionService configured with existing embedding and Chroma services."""
    return PDFIngestionService(
        knowledge_base_dir=knowledge_base_dir,
        chunk_size=chunk_size,
        chunk_overlap=chunk_overlap,
        embedding_service=embedding_service,
        chroma_service=chroma_service,
    )
