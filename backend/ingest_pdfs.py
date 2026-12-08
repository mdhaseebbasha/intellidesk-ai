"""CLI script to ingest IntelliDesk AI knowledge-base PDFs into ChromaDB."""

import argparse
import logging
from pathlib import Path
import sys

from app.services.embedding_service import EmbeddingService
from app.services.pdf_ingestion_service import (
    DEFAULT_CHUNK_OVERLAP,
    DEFAULT_CHUNK_SIZE,
    DEFAULT_KNOWLEDGE_BASE_DIR,
    PDFIngestionError,
    get_pdf_ingestion_service,
)


def parse_args() -> argparse.Namespace:
    """Parse CLI arguments for knowledge-base PDF ingestion."""
    parser = argparse.ArgumentParser(
        description="Ingest IT support PDFs into the IntelliDesk AI ChromaDB collection."
    )
    parser.add_argument(
        "--dir",
        type=Path,
        default=DEFAULT_KNOWLEDGE_BASE_DIR,
        help="Directory containing PDF files (default: backend/data/knowledge_base).",
    )
    parser.add_argument(
        "--chunk-size",
        type=int,
        default=DEFAULT_CHUNK_SIZE,
        help=f"Maximum characters per chunk (default: {DEFAULT_CHUNK_SIZE}).",
    )
    parser.add_argument(
        "--chunk-overlap",
        type=int,
        default=DEFAULT_CHUNK_OVERLAP,
        help=f"Overlap characters between consecutive chunks (default: {DEFAULT_CHUNK_OVERLAP}).",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Re-ingest all PDFs even if file hashes are unchanged.",
    )
    parser.add_argument(
        "--local-only",
        action="store_true",
        help="Load BGE-M3 strictly from the local cache without contacting Hugging Face.",
    )
    return parser.parse_args()


def main() -> int:
    """Run PDF ingestion and print an execution summary."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    )
    args = parse_args()

    embedding_service = EmbeddingService(local_files_only=True if args.local_only else None)

    try:
        ingestion_service = get_pdf_ingestion_service(
            knowledge_base_dir=args.dir,
            chunk_size=args.chunk_size,
            chunk_overlap=args.chunk_overlap,
            embedding_service=embedding_service,
        )
        summary = ingestion_service.ingest_directory(force=args.force)
    except PDFIngestionError as exc:
        print(f"Ingestion error: {exc}", file=sys.stderr)
        return 1

    print("\n=== IntelliDesk AI PDF Ingestion Summary ===")
    print(f"Knowledge base dir : {summary.knowledge_base_dir}")
    print(f"Chroma collection  : {summary.collection_name}")
    print(f"PDFs discovered    : {summary.pdfs_discovered}")
    print(f"PDFs processed     : {summary.pdfs_processed}")
    print(f"  - Ingested       : {summary.pdfs_ingested}")
    print(f"  - Updated        : {summary.pdfs_updated}")
    print(f"  - Unchanged      : {summary.pdfs_unchanged}")
    print(f"  - Failed         : {summary.pdfs_failed}")
    print(f"Pages extracted    : {summary.pages_extracted}")
    print(f"Skipped pages      : {summary.skipped_pages}")
    print(f"Chunks created     : {summary.chunks_created}")
    print(f"Collection total   : {summary.total_collection_count}")

    print("\nPer-file details:")
    for item in summary.file_reports:
        detail = (
            f"  - {item.filename}: status={item.status}, "
            f"pages_extracted={item.pages_extracted}/{item.pages_total}, "
            f"skipped_pages={item.skipped_pages}, "
            f"chunks_created={item.chunks_created}, "
            f"chunks_stored={item.chunks_stored}"
        )
        if item.error:
            detail += f", error={item.error}"
        print(detail)

    if summary.failures:
        print("\nFailures:")
        for err in summary.failures:
            print(f"  * {err}")
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
