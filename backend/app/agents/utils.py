"""Shared parsing, deduplication, and citation utilities for IntelliDesk AI agents."""

import json
import re
from typing import Any, Optional

from app.schemas.retrieval import RetrievedSource

_THINK_BLOCK_RE = re.compile(r"<think>.*?</think>", flags=re.IGNORECASE | re.DOTALL)
_CODE_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)\s*```", flags=re.IGNORECASE | re.DOTALL)
_LEADING_NUMBER_RE = re.compile(r"^\s*\d+[\.\)]\s*")

_IT_DOMAIN_HINT_RE = re.compile(
    r"\b("
    r"it|it\s+help\s*desk|service\s*desk|helpdesk|tech\s*support|technical|"
    r"wi-?fi|vpn|network|dns|dhcp|ethernet|lan|wan|ip|proxy|firewall|ssl|tls|https?|url|"
    r"laptop|desktop|computer|pc|mac|macbook|monitor|keyboard|mouse|dock|usb|headset|webcam|"
    r"printer|scanner|hardware|device|battery|charger|bios|firmware|"
    r"software|app|application|program|tool|portal|platform|dashboard|plugin|extension|"
    r"erp|sap|jira|confluence|slack|teams|outlook|office|excel|word|sharepoint|onedrive|"
    r"salesforce|workday|servicenow|okta|azure|aws|gcp|docker|kubernetes|git|github|"
    r"windows|linux|ubuntu|macos|os|citrix|vdi|zoom|webex|voip|intranet|badge\s*reader|"
    r"password|passcode|pin|login|log\s*in|sign\s*in|sign\s*on|sso|mfa|2fa|otp|token|saml|oauth|"
    r"account|username|user\s*id|permission|access|role|privilege|shared\s*folder|drive|"
    r"email|mail|inbox|calendar|sync|backup|storage|disk|cpu|memory|ram|boot|install|"
    r"uninstall|update|upgrade|patch|license|certificate|"
    r"error|bug|exception|crash|crashed|crashing|freeze|froze|frozen|hang|timeout|"
    r"timed\s*out|401|403|404|500|502|503|504|unauthorized|forbidden|failed|failing|"
    r"broken|slow|issue|problem|disconnect|disconnected|dropping|cannot\s+connect|"
    r"phishing|malware|ransomware|virus|breach|compromise|compromised|security|"
    r"bitlocker|encrypt|encryption|auth|authentication"
    r")\b",
    re.IGNORECASE,
)

_NON_IT_OUT_OF_SCOPE_RE = re.compile(
    r"\b("
    r"president|prime\s+minister|election|politics|political|parliament|senate|congress|"
    r"joke|jokes|funny|riddle|poem|story|lyrics|song|songs|music|movie|movies|film|"
    r"actor|actress|celebrity|entertainment|netflix|tv\s*show|series|"
    r"cricket|football|soccer|basketball|tennis|nba|nfl|fifa|ipl|world\s+cup|match\s+score|"
    r"sports?|olympics|cafeteria|canteen|lunch|breakfast|dinner|menu|food|recipe|coffee|"
    r"restaurant|weather|forecast|temperature|horoscope|zodiac|stock\s+market|"
    r"crypto|bitcoin|capital\s+of|who\s+won|who\s+is\s+the"
    r")\b",
    re.IGNORECASE,
)

_CONVERSATIONAL_GREETING_RE = re.compile(
    r"^\s*(?:hi|hello|hey|good\s+(?:morning|afternoon|evening)|thanks?|thank\s+you|bye|ok|okay)[!.?\s]*$",
    re.IGNORECASE,
)

_CLASSIFICATION_NON_IT_REASON_RE = re.compile(
    r"\b(non-?it|not\s+(?:an?\s+)?it|unrelated\s+to\s+it|general\s+knowledge|"
    r"out\s+of\s+scope|outside\s+it|greeting|casual|chitchat|small\s+talk|"
    r"politics|political|sports|entertainment|joke|cafeteria|food)\b",
    re.IGNORECASE,
)

OUT_OF_SCOPE_RESPONSE_TEXT = (
    "I'm IntelliDesk AI, your enterprise IT Help Desk assistant. I can help with IT "
    "technical troubleshooting, software and hardware requests, and account or network "
    "access issues, so your question appears to be outside IT support scope. No support "
    "ticket has been created—please share an IT-related issue or request if you need assistance."
)

GREETING_RESPONSE_TEXT = (
    "Hello! I'm IntelliDesk AI, your enterprise IT Help Desk assistant. How can I help "
    "you with an IT technical issue, software or hardware request, or account access today?"
)


def is_out_of_scope_non_it_query(
    query: str,
    *,
    classification_intent: Optional[str] = None,
    classification_reason: Optional[str] = None,
    user_requested_human: bool = False,
) -> bool:
    """Fail-safe guard detecting clearly non-IT/out-of-scope queries without blocking IT issues.

    Genuine undocumented enterprise IT issues (e.g., unfamiliar internal app errors or auth
    failures) match IT domain indicators or IT/service-request intents and remain eligible
    for KB-ESCALATION-006 escalation.
    """
    if user_requested_human:
        return False

    cleaned_query = (query or "").strip()
    if not cleaned_query:
        return False

    intent = (classification_intent or "").strip().lower()
    if intent in ("technical_issue", "service_request"):
        return False

    # Fail safe in favor of IT support whenever enterprise IT/tech terms are present.
    if _IT_DOMAIN_HINT_RE.search(cleaned_query):
        return False

    if _CONVERSATIONAL_GREETING_RE.match(cleaned_query) or _NON_IT_OUT_OF_SCOPE_RE.search(cleaned_query):
        return True

    if classification_reason and _CLASSIFICATION_NON_IT_REASON_RE.search(classification_reason):
        return True

    return intent == "other"


def build_out_of_scope_response(query: str) -> str:
    """Return a polite greeting or out-of-scope IT Help Desk message."""
    if _CONVERSATIONAL_GREETING_RE.match(query or ""):
        return GREETING_RESPONSE_TEXT
    return OUT_OF_SCOPE_RESPONSE_TEXT


def extract_json_object(raw_content: str) -> dict[str, Any]:
    """Strip optional reasoning tags/fences and decode a JSON object safely."""
    cleaned = _THINK_BLOCK_RE.sub("", raw_content).strip()
    fence_match = _CODE_FENCE_RE.search(cleaned)
    if fence_match:
        cleaned = fence_match.group(1).strip()

    start_idx = cleaned.find("{")
    if start_idx == -1:
        raise ValueError("No JSON object found in LLM output.")

    decoder = json.JSONDecoder()
    parsed_obj, _ = decoder.raw_decode(cleaned[start_idx:])
    if not isinstance(parsed_obj, dict):
        raise ValueError("Decoded JSON payload is not an object.")
    return parsed_obj


def dedupe_clean_strings(items: list[str]) -> list[str]:
    """Normalize whitespace and deduplicate string items while preserving order."""
    seen: set[str] = set()
    cleaned: list[str] = []
    for item in items:
        if not isinstance(item, str):
            continue
        normalized = " ".join(item.split()).strip()
        if not normalized:
            continue
        key = normalized.lower()
        if key in seen:
            continue
        seen.add(key)
        cleaned.append(normalized)
    return cleaned


def normalize_numbered_steps(raw_steps: list[str]) -> list[str]:
    """Deduplicate step strings and normalize sequential 1., 2., ... numbering."""
    stripped_items = [
        _LEADING_NUMBER_RE.sub("", item)
        for item in raw_steps
        if isinstance(item, str)
    ]
    unique_steps = dedupe_clean_strings(stripped_items)
    return [f"{idx}. {step}" for idx, step in enumerate(unique_steps, start=1)]


def build_source_citations(sources: list[RetrievedSource]) -> list[str]:
    """Build ordered unique PDF filename and page citations."""
    seen: set[str] = set()
    citations: list[str] = []
    for src in sources:
        citation = f"{src.source_filename} (Page {src.page_number})"
        if citation not in seen:
            seen.add(citation)
            citations.append(citation)
    return citations


_INSTALL_ACTION_RE = re.compile(
    r"\b(?:install|reinstall|re-?install|download|set\s*up|setup|configure|add)\b",
    re.IGNORECASE,
)
_AMBIGUOUS_ACCOUNT_TARGET_RE = re.compile(
    r"\b(?:[a-z0-9._+-]+\s+)?account\b",
    re.IGNORECASE,
)
_CONCRETE_SOFTWARE_CONTEXT_RE = re.compile(
    r"\b(?:software|application|applications|app|apps|program|tool|client|desktop|ide|browser|package|utility|suite)\b",
    re.IGNORECASE,
)
_AMBIGUOUS_TROUBLE_EXCLUDE_RE = re.compile(
    r"\b(?:error|errors?|fail(?:ed|s|ing)?|crash(?:ing)?|freez(?:e|ing)|locked|cannot|can't|unable|"
    r"broken|not\s+working|not\s+syncing|password|mfa|2fa|otp|reset|unlock|permission|access\s+denied)\b",
    re.IGNORECASE,
)

SOFTWARE_MALFUNCTION_INTENT_RE = re.compile(
    r"\b(?:"
    r"crash|crashes|crashed|crashing|freeze|freezes|froze|frozen|freezing|"
    r"malfunction|malfunctioning|error\s+code|errors?|error\s+message|"
    r"not\s+working|doesn't\s+work|does\s+not\s+work|stopped\s+working|"
    r"won't\s+run|will\s+not\s+run|not\s+syncing|not\s+opening|won't\s+open|"
    r"will\s+not\s+open|not\s+launching|won't\s+launch|"
    r"cannot\s+install|can't\s+install|unable\s+to\s+install|"
    r"fail(?:ed|s|ing)?\s+to\s+install|failed\s+installation|installation\s+fail(?:ed|s|ing|ure)?|"
    r"install(?:er)?\s+fail(?:ed|s|ing|ure)?|install(?:ation)?\s+error|"
    r"reinstall(?:ation)?\s+fail(?:ed|s|ing|ure)?|"
    r"activation\s+fail(?:ed|s|ing|ure)?|activation\s+error|license\s+error|"
    r"login\s+(?:error|issue|problem|fail(?:ed|s|ing|ure)?)|"
    r"cannot\s+(?:log\s*in|sign\s*in)|can't\s+(?:log\s*in|sign\s*in)|unable\s+to\s+(?:log\s*in|sign\s*in)|"
    r"broken|corrupt|corrupted|unresponsive|hang|hanging|bug"
    r")\b",
    re.IGNORECASE,
)

SOFTWARE_INSTALL_INTENT_RE = re.compile(
    r"\b(?:"
    r"(?:software|application|app|program|tool)\s+(?:installation|install|license|purchase|procurement|request)|"
    r"(?:new|another)\s+(?:software|application|app|program|tool|license)|"
    r"(?:need|want|would\s+like|require|request(?:ing)?)\s+(?:a\s+|an\s+|new\s+|to\s+install\s+|to\s+reinstall\s+|to\s+re-install\s+)?"
    r"(?:software|application|app|program|tool|license)|"
    r"(?:install|reinstall|re-?install)\s+(?!my\s+(?:laptop|printer|monitor|hardware|device)\b)[a-z0-9._+-]+|"
    r"(?:need|want|would\s+like|require|request(?:ing)?|get|have)\s+"
    r"(?!already[- ]approved\b|pre[- ]approved\b)(?!my\s+(?:laptop|printer|monitor|hardware|device)\b)"
    r"[a-z0-9][a-z0-9.+-]*(?:\s+[a-z0-9.+-]+){0,4}\s+(?:installed|reinstalled|re-?installed)|"
    r"not\s+(?:currently\s+|yet\s+)?installed|"
    r"(?:purchase|buy|procure)\s+(?:a\s+|an\s+|new\s+)?(?:software|application|app|program|tool|license)"
    r")\b",
    re.IGNORECASE,
)

_ALREADY_APPROVED_EXCLUSION_RE = re.compile(
    r"\b(?:already[- ]approved|pre[- ]approved|catalog[- ]approved|already\s+authorized|"
    r"already\s+has\s+(?:manager|license[- ]owner|catalog)\s+approval)\b",
    re.IGNORECASE,
)


def is_ambiguous_software_account_query(query: str) -> bool:
    """Detect ambiguous requests mixing installation verbs with identity/account nouns."""
    cleaned = (query or "").strip()
    if not cleaned:
        return False
    if _AMBIGUOUS_TROUBLE_EXCLUDE_RE.search(cleaned) or _CONCRETE_SOFTWARE_CONTEXT_RE.search(cleaned):
        return False
    return bool(
        _INSTALL_ACTION_RE.search(cleaned) and _AMBIGUOUS_ACCOUNT_TARGET_RE.search(cleaned)
    )


def build_ambiguous_software_account_clarification(query: str) -> str:
    """Ask a clarifying question distinguishing account access setup from software installation."""
    match = _AMBIGUOUS_ACCOUNT_TARGET_RE.search(query or "")
    target_phrase = match.group(0).strip() if match else "this account request"
    return (
        f'Your request regarding "{target_phrase}" could refer to either **account access/setup** '
        "or **installing a software application**, since an account is an identity/sign-in credential rather than standalone software.\n\n"
        "Could you clarify which one you need?\n"
        "1. **Account Access / Setup**: Confirm whether you need sign-in, account linking, permissions, or MFA/access configuration.\n"
        "2. **Software Application Installation**: Specify the **software/application name**, your **target device**, and your **business purpose** (manager approval is required before IT installation).\n\n"
        "No support ticket or approval email has been created yet—once you clarify, I will route your request to the right workflow."
    )


_SOFTWARE_NAME_PATTERNS = (
    re.compile(
        r"\b(?:need|want|would\s+like|require|request(?:ing)?|get|have)\s+"
        r"(?:already[- ]approved\s+|pre[- ]approved\s+)?"
        r"(?!(?:a\s+|an\s+|new\s+)?(?:hardware|laptop|vpn|printer|shared\s+folder)\b)"
        r"([A-Za-z0-9][A-Za-z0-9.+_-]*(?:\s+[A-Za-z0-9.+_-]+){0,3}?)\s+(?:installed|reinstalled|re-?installed)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:install|reinstall|re-?install)\s+(?:already[- ]approved\s+|pre[- ]approved\s+|new\s+)?"
        r"([A-Za-z0-9][A-Za-z0-9.+_-]*(?:\s+[A-Za-z0-9.+_-]+){0,3}?)"
        r"(?=\s+(?:on|onto|for|to|in|because)\b|[.,;!?]|$)",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:software\s+installation|application\s+installation|new\s+software\s+installation|"
        r"software\s+license|license\s+purchase|software\s+purchase|"
        r"purchase\s+(?:a\s+|an\s+|new\s+)?(?:software|application|app|license))\s+(?:for|of)\s+"
        r"([A-Za-z0-9][A-Za-z0-9.+_-]*(?:\s+[A-Za-z0-9.+_-]+){0,3}?)"
        r"(?=\s+(?:on|onto|for|to|in|because)\b|[.,;!?]|$)",
        re.IGNORECASE,
    ),
)
_LEADING_SW_MODIFIER_RE = re.compile(
    r"^(?:(?:this|that|the|a|an|my|our|some|new|another|any|installed|reinstalled)\s+)+",
    re.IGNORECASE,
)
_GENERIC_SOFTWARE_WORDS = frozenset(
    {
        "software",
        "application",
        "applications",
        "app",
        "apps",
        "program",
        "programs",
        "tool",
        "tools",
        "package",
        "packages",
        "utility",
        "utilities",
        "license",
        "licenses",
        "it",
        "this",
        "that",
        "something",
        "one",
        "account",
        "work",
        "project",
        "laptop",
        "computer",
        "desktop",
        "pc",
        "device",
        "workstation",
        "printer",
        "monitor",
        "hardware",
        "keyboard",
        "mouse",
        "charger",
        "dock",
        "router",
    }
)


def extract_requested_software_name(text: str) -> Optional[str]:
    """Extract an explicitly named software product using general phrasing (no app-name lists)."""
    cleaned = " ".join((text or "").split()).strip()
    if not cleaned:
        return None
    for pattern in _SOFTWARE_NAME_PATTERNS:
        match = pattern.search(cleaned)
        if not match:
            continue
        raw = match.group(1).strip()
        candidate = _LEADING_SW_MODIFIER_RE.sub("", raw).rstrip(".,;:!?\"'").strip()
        # Strip leading generic noun like "software AcmeTool" -> "AcmeTool" only when more words follow
        candidate = re.sub(
            r"^(?:software|application|app|program|tool)\s+(?=[A-Za-z0-9])",
            "",
            candidate,
            flags=re.IGNORECASE,
        ).rstrip(".,;:!?\"'").strip()
        lower = candidate.lower()
        if not candidate or lower in _GENERIC_SOFTWARE_WORDS or lower.endswith(" account"):
            continue
        return candidate
    return None


def is_incomplete_software_install_query(query: str) -> bool:
    """Return True when a software installation/reinstall request omits the specific software name."""
    cleaned = (query or "").strip()
    if not cleaned:
        return False
    if is_ambiguous_software_account_query(cleaned):
        return False
    if SOFTWARE_MALFUNCTION_INTENT_RE.search(cleaned):
        return False
    if _ALREADY_APPROVED_EXCLUSION_RE.search(cleaned):
        return False
    if not SOFTWARE_INSTALL_INTENT_RE.search(cleaned):
        return False
    return extract_requested_software_name(cleaned) is None


def build_missing_software_details_clarification(query: str) -> str:
    """Ask for missing software name and required details while preserving manager-approval rules."""
    action = "reinstall" if re.search(r"\bre-?install\b", query or "", re.IGNORECASE) else "install"
    return (
        f"I can help with your software {action} request, which requires **manager approval** before IT fulfillment.\n\n"
        "Before I create the request or send it for manager approval, please specify:\n"
        "1. **Which software or application** you need\n"
        "2. **Your target device** (laptop, desktop, or device ID)\n"
        "3. **Your business purpose** for using this software\n\n"
        "No support ticket or approval email has been created yet—please reply with those details and I will submit it for manager approval."
    )
