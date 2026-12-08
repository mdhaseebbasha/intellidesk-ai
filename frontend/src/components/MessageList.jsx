import { useState } from "react";
import {
  AlertCircle,
  AlertTriangle,
  Bot,
  CheckCircle2,
  ClipboardList,
  Clock,
  Headphones,
  Info,
  Loader2,
  Mail,
  RefreshCw,
  ShieldAlert,
  Ticket,
  User,
  Wrench,
  XCircle,
} from "lucide-react";
import FeedbackForm from "./FeedbackForm";

const UPPERCASE_HEADING_TOKENS = new Set([
  "IT",
  "VPN",
  "MFA",
  "DNS",
  "USB",
  "OS",
  "API",
  "SSO",
  "ID",
]);

const GENERIC_SOURCE_CATEGORIES = new Set([
  "general",
  "company_it_policies",
  "escalation_policies",
  "historical_support_tickets",
]);

const POLICY_RULE_LABELS = {
  "KB-ESCALATION-001": "Security Incident Response",
  "KB-ESCALATION-002": "Service Outage Handling",
  "KB-ESCALATION-003": "Work-Blocking Issue",
  "KB-ESCALATION-004": "Persistent Technical Issue",
  "KB-ESCALATION-005": "Service Request & Approvals",
  "KB-ESCALATION-006": "Specialist Review",
  "KB-ESCALATION-007": "Employee Support Request",
  "KB-ESCALATION-008": "Physical Safety Hazard",
};

function formatDynamicPhrase(rawSlug) {
  if (typeof rawSlug !== "string" || !rawSlug.trim()) {
    return "";
  }
  return rawSlug
    .trim()
    .split(/[_\s-]+/)
    .filter(Boolean)
    .map((token) => {
      const upper = token.toUpperCase();
      if (upper === "AND") return "&";
      if (upper === "WIFI") return "Wi-Fi";
      if (UPPERCASE_HEADING_TOKENS.has(upper)) return upper;
      return token.charAt(0).toUpperCase() + token.slice(1).toLowerCase();
    })
    .join(" ");
}

function stripLeadingStepNumber(stepText) {
  if (typeof stepText !== "string") {
    return "";
  }
  return stepText.replace(/^\s*\d+[.)]\s*/, "").trim();
}

/**
 * Strip internal PDF filenames, page numbers, and KB/HIST identifiers for display only.
 * Original response fields in assistantData remain untouched internally.
 */
function formatDisplayText(text) {
  if (typeof text !== "string") {
    return "";
  }
  return text
    .replace(/\s*\((?:Sources?:\s*)?[^)]*\.pdf[^)]*\)/gi, "")
    .replace(/\s*\((?:Sources?:\s*)?(?:KB-[A-Z]+-\d+|HIST-\d+)[^)]*\)/gi, "")
    .replace(
      /,?\s*\b(?:based on|from|per|see|in)\s+[a-z0-9_-]+\.pdf(?:\s*,?\s*pages?\s*\d+(?:\s*[-–]\s*\d+)?)?/gi,
      ""
    )
    .replace(
      /\b[a-z0-9_-]+\.pdf(?:\s*,?\s*(?:\(?\s*pages?\s*\d+(?:\s*[-–]\s*\d+)?\s*\)?))?/gi,
      ""
    )
    .replace(/\bpolicy\s+(?:KB-[A-Z]+-\d+|HIST-\d+)\b/gi, "company escalation policy")
    .replace(/\b(?:KB-[A-Z]+-\d+|HIST-\d+)\b\s*[—:-]?\s*/gi, "")
    .replace(/\(\s*\)/g, "")
    .replace(/\s+([.,;:])/g, "$1")
    .replace(/,\s*\./g, ".")
    .replace(/\s{2,}/g, " ")
    .trim();
}

function formatPolicyRuleLabel(policyRef) {
  if (typeof policyRef !== "string" || !policyRef.trim()) {
    return "";
  }
  const kbMatch = policyRef.match(/\b(KB-ESCALATION-\d+)\b/i);
  if (kbMatch) {
    const label = POLICY_RULE_LABELS[kbMatch[1].toUpperCase()];
    if (label) {
      return label;
    }
  }
  return "Standard IT Escalation Guidelines";
}

function formatCategoryHeading(categorySlug) {
  if (typeof categorySlug !== "string" || !categorySlug.trim()) {
    return "";
  }
  const normalized = categorySlug.trim().toLowerCase();
  if (GENERIC_SOURCE_CATEGORIES.has(normalized) || normalized === "other") {
    return "";
  }
  if (normalized.endsWith("_troubleshooting")) {
    const topic = formatDynamicPhrase(normalized.slice(0, -"_troubleshooting".length));
    return topic ? `${topic} Support` : "";
  }
  if (normalized.endsWith("_management")) {
    const topic = formatDynamicPhrase(normalized.slice(0, -"_management".length));
    return topic ? `${topic} Assistance` : "";
  }
  if (normalized.endsWith("_policies")) {
    const topic = formatDynamicPhrase(normalized.slice(0, -"_policies".length));
    return topic ? `${topic} Guidance` : "";
  }
  if (normalized.endsWith("_procedures")) {
    const topic = formatDynamicPhrase(normalized.slice(0, -"_procedures".length));
    return topic ? `${topic} Guidance` : "";
  }
  const topic = formatDynamicPhrase(normalized);
  return topic ? `${topic} Support` : "";
}

function deriveServiceRequestHeading(serviceRequest) {
  if (
    !serviceRequest?.sufficient_knowledge_found ||
    serviceRequest.request_category === "unsupported_request"
  ) {
    return "IT Service Desk Assistance";
  }
  const phrase = formatDynamicPhrase(serviceRequest.request_category);
  if (!phrase) {
    return "IT Service Request";
  }
  if (/\b(?:Request|Assistance|Support)$/i.test(phrase)) {
    return phrase;
  }
  return `${phrase} Request`;
}

function deriveGuidanceHeading(assistantData) {
  const {
    classification,
    retrieval,
    troubleshooting,
    service_request: serviceRequest,
    feedback,
    escalation,
  } = assistantData;

  if (serviceRequest) {
    return deriveServiceRequestHeading(serviceRequest);
  }

  if (!troubleshooting && escalation) {
    if (retrieval && !retrieval.sufficient_knowledge_found) {
      return "IT Service Desk Assistance";
    }
    if (feedback) {
      return "Support Follow-Up";
    }
    return "IT Support Escalation";
  }

  if (!troubleshooting && feedback) {
    return "Support Follow-Up";
  }

  const sources = Array.isArray(retrieval?.sources) ? retrieval.sources : [];
  for (const src of sources) {
    const heading = formatCategoryHeading(src?.category);
    if (heading) {
      return heading;
    }
  }

  if (classification?.category && classification.category !== "other") {
    const clsTopic = formatDynamicPhrase(classification.category);
    if (clsTopic) {
      return `${clsTopic} Assistance`;
    }
  }

  return troubleshooting ? "Troubleshooting Guidance" : "IT Support Guidance";
}

function getEscalationPriorityModifier(priority) {
  const normalized = (priority || "").toLowerCase();
  if (normalized === "p1") {
    return "priority-badge--high";
  }
  if (normalized === "p2" || normalized === "p3") {
    return "priority-badge--medium";
  }
  return "priority-badge--low";
}

const NO_MANAGER_APPROVAL_RE =
  /\b(?:no\s+manager\s+approval(?:\s+(?:is\s+)?(?:needed|required))?|without\s+manager\s+approval|does\s+not\s+require\s+manager\s+approval|manager\s+approval\s+(?:is\s+)?not\s+required)\b/i;
const ALREADY_APPROVED_SOFTWARE_RE =
  /\b(?:already[- ]approved|pre[- ]approved|catalog[- ]approved|already\s+authorized|already\s+has\s+(?:manager|license[- ]owner|catalog)\s+approval)\b/i;
const CATALOG_OR_OWNER_APPROVAL_RE =
  /\b(?:catalog(?:\s+or\s+license)?\s+approval|in\s+(?:the\s+)?approved\s+catalog|approved\s+software\s+catalog|license[- ]owner\s+approval|approval\s+(?:from|by)\s+(?:the\s+)?license\s+owner|license\s+owner|local\s+team\s+approval|location\s+verification|folder\s+owner\s+approval)\b/i;
const LICENSE_OWNER_ONLY_RE =
  /\b(?:license[- ]owner\s+approval|approval\s+(?:from|by)\s+(?:the\s+)?license\s+owner)\b/i;
const SOFTWARE_MALFUNCTION_RE =
  /\b(?:crash|crashes|crashed|crashing|freeze|freezes|froze|frozen|freezing|malfunction|malfunctioning|error\s+code|errors?|error\s+message|not\s+working|doesn't\s+work|does\s+not\s+work|stopped\s+working|won't\s+run|will\s+not\s+run|not\s+syncing|not\s+opening|won't\s+open|will\s+not\s+open|not\s+launching|won't\s+launch|cannot\s+install|can't\s+install|unable\s+to\s+install|fail(?:ed|s|ing)?\s+to\s+install|failed\s+installation|installation\s+fail(?:ed|s|ing|ure)?|install(?:er)?\s+fail(?:ed|s|ing|ure)?|install(?:ation)?\s+error|reinstall(?:ation)?\s+fail(?:ed|s|ing|ure)?|activation\s+fail(?:ed|s|ing|ure)?|activation\s+error|license\s+error|login\s+(?:error|issue|problem|fail(?:ed|s|ing|ure)?)|cannot\s+(?:log\s*in|sign\s*in)|can't\s+(?:log\s*in|sign\s*in)|unable\s+to\s+(?:log\s*in|sign\s*in)|broken|corrupt|corrupted|unresponsive|hang|hanging|bug)\b/i;
const MANAGER_APPROVAL_RE =
  /\b(?:line\s+)?manager(?:'s)?\s+approval\b|\bapproval\s+(?:from|by)\s+(?:your\s+|the\s+)?manager\b|\bmanager\b.*\bapprov|\b(?:business|management|budget)\s+authorization\b/i;
const SOFTWARE_MANAGER_APPROVAL_RE =
  /\b(?:(?:software|application|app|program|tool)\s+(?:installation|install|license|purchase|procurement|request)|(?:new|another)\s+(?:software|application|app|program|tool|license)|(?:need|want|would\s+like|require|request(?:ing)?)\s+(?:a\s+|an\s+|new\s+|to\s+install\s+|to\s+reinstall\s+|to\s+re-install\s+)?(?:software|application|app|program|tool|license)|(?:install|reinstall|re-?install)\s+(?!my\s+(?:laptop|printer|monitor|hardware|device)\b)[a-z0-9._+-]+|(?:need|want|would\s+like|require|request(?:ing)?|get|have)\s+(?!already[- ]approved\b|pre[- ]approved\b)(?!my\s+(?:laptop|printer|monitor|hardware|device)\b)[a-z0-9][a-z0-9.+-]*(?:\s+[a-z0-9.+-]+){0,4}\s+(?:installed|reinstalled|re-?installed)|not\s+(?:currently\s+|yet\s+)?installed|(?:purchase|buy|procure)\s+(?:a\s+|an\s+|new\s+)?(?:software|application|app|program|tool|license)|(?:business|management|budget)\s+authorization)\b/i;
const MANAGER_APPROVAL_FALLBACK_RE =
  /\b(new laptop|laptop request|hardware request|vpn access request|request vpn access|vpn access|new software installation|install new software|new software request|software purchase|license purchase|software procurement|new software license|new license)\b/i;
const NON_MANAGER_SR_FALLBACK_RE =
  /\b(printer access|printer mapping|equipment return|return equipment|shared folder)\b/i;

function normalizeTicketLifecycleStatus(status) {
  const normalized = typeof status === "string" ? status.trim().toLowerCase() : "";
  if (
    normalized === "pending_approval" ||
    normalized === "approved" ||
    normalized === "rejected"
  ) {
    return normalized;
  }
  return "open";
}

function deriveTicketWorkflow({ escalation, assistantData = null, approvalState = null }) {
  const latestApproval = approvalState?.latestApproval || null;
  const lifecycleStatus = normalizeTicketLifecycleStatus(
    approvalState?.ticketStatus || escalation?.ticket?.status
  );
  const hasExistingApprovalRecord =
    Boolean(latestApproval) ||
    lifecycleStatus === "pending_approval" ||
    lifecycleStatus === "approved" ||
    lifecycleStatus === "rejected";

  const priorityUpper = (escalation?.priority || "").trim().toUpperCase();
  const policyRefUpper = (escalation?.policy_reference || "").trim().toUpperCase();
  const sourceAgent = (escalation?.support_package?.source_agent || "")
    .trim()
    .toLowerCase();
  const intent = (assistantData?.classification?.intent || "").trim().toLowerCase();
  const hasTroubleshooting = Boolean(assistantData?.troubleshooting);
  const serviceRequest = assistantData?.service_request || null;

  // 1. Critical security incidents, safety hazards, and P1/P2 outages always route to IT/security.
  const isCriticalIncident =
    priorityUpper === "P1" ||
    priorityUpper === "P2" ||
    /\bKB-ESCALATION-00(?:1|2|3|8)\b/.test(policyRefUpper);
  if (isCriticalIncident) {
    return "technical_escalation";
  }

  // 2. Existing TicketApproval records or explicit troubleshooting runs stay unambiguous.
  if (hasExistingApprovalRecord) {
    return "manager_approval_service_request";
  }

  if (
    hasTroubleshooting ||
    sourceAgent === "troubleshooting_agent" ||
    intent === "technical_issue"
  ) {
    return "technical_escalation";
  }

  // 3. Evaluate known service-request context before falling back to P3 / KB-ESCALATION-004,
  //    so service requests escalated through follow-up feedback keep their service-request workflow.
  if (serviceRequest) {
    const reqs = Array.isArray(serviceRequest.approval_requirements)
      ? serviceRequest.approval_requirements.filter((item) => typeof item === "string" && item.trim())
      : [];
    const reqsJoined = reqs.join(" ");
    const primaryQueryText = (
      escalation?.support_package?.original_issue ||
      serviceRequest.query ||
      ""
    ).trim();
    const srCombined = [
      reqsJoined,
      serviceRequest.query || "",
      serviceRequest.summary || "",
      escalation?.support_package?.original_issue || "",
      escalation?.structured_summary || "",
      escalation?.escalation_reason || "",
    ]
      .join(" ")
      .trim();

    if (SOFTWARE_MALFUNCTION_RE.test(primaryQueryText)) {
      return "technical_escalation";
    }
    if (
      /\b(?:install|reinstall|re-?install|download|set\s*up|setup)\b/i.test(primaryQueryText) &&
      /\b(?:[a-z0-9._+-]+\s+)?account\b/i.test(primaryQueryText) &&
      !/\b(?:software|application|applications|app|apps|program|tool|client|desktop|ide|browser|package|utility|suite)\b/i.test(
        primaryQueryText
      )
    ) {
      return "standard_service_request";
    }
    if (
      NO_MANAGER_APPROVAL_RE.test(srCombined) ||
      ALREADY_APPROVED_SOFTWARE_RE.test(srCombined)
    ) {
      return "standard_service_request";
    }
    if (reqs.some((item) => MANAGER_APPROVAL_RE.test(item))) {
      return "manager_approval_service_request";
    }
    const categoryNorm = (serviceRequest.request_category || "").trim().toLowerCase();
    const isSoftwareInstallOrPurchase =
      categoryNorm === "software_installation" ||
      categoryNorm === "software_license" ||
      SOFTWARE_MANAGER_APPROVAL_RE.test(srCombined);
    if (isSoftwareInstallOrPurchase) {
      return "manager_approval_service_request";
    }
    if (CATALOG_OR_OWNER_APPROVAL_RE.test(reqsJoined)) {
      return "standard_service_request";
    }
    if (!serviceRequest.sufficient_knowledge_found) {
      return MANAGER_APPROVAL_RE.test(srCombined) ||
        MANAGER_APPROVAL_FALLBACK_RE.test(srCombined)
        ? "manager_approval_service_request"
        : "standard_service_request";
    }
    return "standard_service_request";
  }

  const isServiceRequestTicket =
    priorityUpper === "P4" ||
    /\bKB-ESCALATION-005\b/.test(policyRefUpper) ||
    sourceAgent === "service_request_agent" ||
    intent === "service_request";

  if (isServiceRequestTicket) {
    const originalIssueText = (escalation?.support_package?.original_issue || "").trim();
    const combinedText = [
      originalIssueText,
      escalation?.structured_summary || "",
      escalation?.escalation_reason || "",
    ]
      .join(" ")
      .trim();

    if (SOFTWARE_MALFUNCTION_RE.test(originalIssueText)) {
      return "technical_escalation";
    }
    if (
      NO_MANAGER_APPROVAL_RE.test(combinedText) ||
      ALREADY_APPROVED_SOFTWARE_RE.test(combinedText)
    ) {
      return "standard_service_request";
    }
    if (MANAGER_APPROVAL_RE.test(combinedText)) {
      return "manager_approval_service_request";
    }
    if (SOFTWARE_MANAGER_APPROVAL_RE.test(combinedText)) {
      return "manager_approval_service_request";
    }
    if (NON_MANAGER_SR_FALLBACK_RE.test(combinedText)) {
      return "standard_service_request";
    }
    if (MANAGER_APPROVAL_FALLBACK_RE.test(combinedText)) {
      return "manager_approval_service_request";
    }
    return "standard_service_request";
  }

  // 4. Genuine technical P3 and non-service-request follow-ups route to IT support.
  if (
    priorityUpper === "P3" ||
    /\bKB-ESCALATION-00(?:4|6|7)\b/.test(policyRefUpper) ||
    sourceAgent === "feedback_agent" ||
    sourceAgent === "orchestrator"
  ) {
    return "technical_escalation";
  }

  return "technical_escalation";
}

function getTicketStatusMeta({
  lifecycleStatus,
  workflowType,
  notificationStatus = null,
}) {
  if (workflowType === "technical_escalation") {
    if (notificationStatus === "sent") {
      return {
        key: "notified",
        label: "Notification Sent – Awaiting IT Action",
        badgeClass: "ticket-status-badge--info",
      };
    }
    if (notificationStatus === "failed") {
      return {
        key: "notification_failed",
        label: "Notification Failed – Awaiting IT Action",
        badgeClass: "ticket-status-badge--rejected",
      };
    }
    return {
      key: "awaiting_it",
      label: "Awaiting IT Action",
      badgeClass: "ticket-status-badge--open",
    };
  }

  if (workflowType === "standard_service_request") {
    if (notificationStatus === "sent") {
      return {
        key: "notified",
        label: "Notification Sent – Awaiting IT Action",
        badgeClass: "ticket-status-badge--info",
      };
    }
    if (notificationStatus === "failed") {
      return {
        key: "notification_failed",
        label: "Notification Failed – Awaiting IT Action",
        badgeClass: "ticket-status-badge--rejected",
      };
    }
    return {
      key: "awaiting_it",
      label: "Awaiting IT Action",
      badgeClass: "ticket-status-badge--open",
    };
  }

  switch (lifecycleStatus) {
    case "pending_approval":
      return {
        key: "pending_approval",
        label: "Pending Manager Approval",
        badgeClass: "ticket-status-badge--pending",
      };
    case "approved":
      return {
        key: "approved",
        label: "Approved – Awaiting IT Action",
        badgeClass: "ticket-status-badge--approved",
      };
    case "rejected":
      return {
        key: "rejected",
        label: "Rejected",
        badgeClass: "ticket-status-badge--rejected",
      };
    default:
      return {
        key: "open",
        label: "Open",
        badgeClass: "ticket-status-badge--open",
      };
  }
}

function formatDecisionTimestamp(isoString) {
  if (!isoString || typeof isoString !== "string") {
    return null;
  }
  const date = new Date(isoString);
  if (Number.isNaN(date.getTime())) {
    return isoString;
  }
  return date.toLocaleString([], {
    dateStyle: "medium",
    timeStyle: "short",
  });
}

function isValidEmailInput(email) {
  const trimmed = typeof email === "string" ? email.trim() : "";
  return /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(trimmed);
}

function resolveDecisionManagerDisplay(latestApproval) {
  if (!latestApproval || typeof latestApproval !== "object") {
    return { hasIdentity: false, label: "Manager approval recorded" };
  }

  const explicitDecider =
    typeof latestApproval.decided_by_email === "string"
      ? latestApproval.decided_by_email.trim()
      : "";
  if (explicitDecider && !explicitDecider.includes(",")) {
    return { hasIdentity: true, label: explicitDecider };
  }

  const rawRecipients =
    typeof latestApproval.manager_email === "string"
      ? latestApproval.manager_email
      : "";
  const recipients = rawRecipients
    .split(",")
    .map((item) => item.trim())
    .filter(Boolean);

  if (recipients.length === 1) {
    return { hasIdentity: true, label: recipients[0] };
  }

  return { hasIdentity: false, label: "Manager approval recorded" };
}

function EscalationCard({
  messageId,
  escalation,
  assistantData = null,
  approvalState = { status: "idle", ticketStatus: "open" },
  availableManagers = [],
  onRequestTicketApproval,
  onRefreshTicketStatus,
}) {
  if (!escalation) {
    return null;
  }

  const {
    escalation_recommended: recommended,
    escalation_reason: reason,
    priority,
    policy_reference: policyRef,
    structured_summary: summary,
    missing_information: missingInfo = [],
    ticket,
  } = escalation;

  const ticketStatus = ticket?.ticket_status;
  const isCreated = ticketStatus === "created" && Boolean(ticket?.ticket_id);
  const isRecommendedOnly = ticketStatus === "recommended_only";
  const policyRule = formatPolicyRuleLabel(policyRef);

  const latestApproval = approvalState?.latestApproval || null;
  const latestNotification =
    approvalState?.latestNotification ||
    ticket?.latest_notification ||
    escalation?.latest_notification ||
    null;
  const rawNotificationStatus =
    typeof latestNotification?.email_status === "string"
      ? latestNotification.email_status.trim().toLowerCase()
      : null;
  const notificationStatus =
    rawNotificationStatus === "sent" ||
    rawNotificationStatus === "failed" ||
    rawNotificationStatus === "skipped"
      ? rawNotificationStatus
      : null;

  const managerOptions = Array.isArray(approvalState?.availableManagers) &&
    approvalState.availableManagers.length > 0
    ? approvalState.availableManagers
    : Array.isArray(availableManagers)
      ? availableManagers
      : [];
  const rawInitialManager = latestApproval?.manager_email || "";
  const initialManagerEmail =
    rawInitialManager &&
    !rawInitialManager.includes(",") &&
    (managerOptions.length === 0 || managerOptions.includes(rawInitialManager))
      ? rawInitialManager
      : "";
  const [managerEmail, setManagerEmail] = useState(initialManagerEmail);
  const [localError, setLocalError] = useState("");

  const workflowType = deriveTicketWorkflow({
    escalation,
    assistantData,
    approvalState,
  });
  const lifecycleStatus = normalizeTicketLifecycleStatus(
    approvalState?.ticketStatus || ticket?.status
  );
  const lifecycleMeta = getTicketStatusMeta({
    lifecycleStatus,
    workflowType,
    notificationStatus,
  });

  const isCriticalPriority =
    typeof priority === "string" && priority.trim().toUpperCase() === "P1";
  const isSubmittingApproval = approvalState?.status === "submitting";
  const isRefreshingStatus = Boolean(approvalState?.isRefreshing);
  const canSendForApproval =
    isCreated &&
    workflowType === "manager_approval_service_request" &&
    lifecycleStatus === "open" &&
    typeof onRequestTicketApproval === "function";

  const decisionTimestamp = formatDecisionTimestamp(latestApproval?.decided_at);
  const decisionManager = resolveDecisionManagerDisplay(latestApproval);
  const approvalSentTimestamp = formatDecisionTimestamp(latestApproval?.sent_at);
  const notificationSentTimestamp = formatDecisionTimestamp(
    latestNotification?.sent_at
  );
  const approvalError = localError || approvalState?.errorMessage || null;
  const approvalInputId = `manager-email-${messageId || ticket?.ticket_id || "ticket"}`;

  const handleApprovalSubmit = (event) => {
    event.preventDefault();
    if (!canSendForApproval || isSubmittingApproval) {
      return;
    }

    const trimmedEmail = managerEmail.trim();
    if (!trimmedEmail) {
      setLocalError("Please select a manager before sending for approval.");
      return;
    }
    if (!isValidEmailInput(trimmedEmail)) {
      setLocalError("Please select a valid manager email address.");
      return;
    }

    setLocalError("");
    onRequestTicketApproval(messageId, ticket.ticket_id, trimmedEmail);
  };

  return (
    <section
      className={`escalation-card ${
        isCreated
          ? "escalation-card--created"
          : isRecommendedOnly
            ? "escalation-card--recommended"
            : "escalation-card--neutral"
      }`}
      aria-label="Escalation details"
    >
      <div className="escalation-card__header">
        <div className="escalation-card__title-wrap">
          {isCreated ? (
            <Ticket size={16} aria-hidden="true" />
          ) : (
            <ShieldAlert size={16} aria-hidden="true" />
          )}
          <span className="escalation-card__title">
            {isCreated
              ? `Escalation Ticket Created: ${ticket.ticket_id}`
              : recommended
                ? "IT Support Escalation Recommended"
                : "Support Review Summary"}
          </span>
        </div>

        <span className={`priority-badge ${getEscalationPriorityModifier(priority)}`}>
          {priority ? `Priority ${priority}` : "Priority Unassigned"}
        </span>
      </div>

      {summary && (
        <p className="escalation-card__summary">{formatDisplayText(summary)}</p>
      )}

      {reason && (
        <p className="escalation-card__meta-line">
          <strong>Reason:</strong> {formatDisplayText(reason)}
        </p>
      )}

      {policyRule && (
        <p className="escalation-card__meta-line">
          <strong>Support Guideline:</strong> {policyRule}
        </p>
      )}

      {isRecommendedOnly && (
        <p className="escalation-card__ticket-note">
          No support ticket was created automatically. Please request human
          escalation or contact the IT Service Desk if you need a ticket opened.
        </p>
      )}

      {Array.isArray(missingInfo) && missingInfo.length > 0 && (
        <div className="escalation-card__missing">
          <strong>Helpful Details for IT Support:</strong>
          <ul>
            {missingInfo.map((item, idx) => (
              <li key={idx}>{formatDisplayText(item)}</li>
            ))}
          </ul>
        </div>
      )}

      {isCreated && (
        <div
          className="approval-section"
          aria-label={
            workflowType === "manager_approval_service_request"
              ? "Manager approval status"
              : "IT support ticket status"
          }
        >
          <div className="ticket-status-bar">
            <div className="ticket-status-bar__left">
              <span className="ticket-status-bar__label">Ticket Status:</span>
              <span className={`ticket-status-badge ${lifecycleMeta.badgeClass}`}>
                {lifecycleMeta.key === "approved" && (
                  <CheckCircle2 size={13} aria-hidden="true" />
                )}
                {(lifecycleMeta.key === "rejected" ||
                  lifecycleMeta.key === "notification_failed") && (
                  <XCircle size={13} aria-hidden="true" />
                )}
                {lifecycleMeta.key === "pending_approval" && (
                  <Clock size={13} aria-hidden="true" />
                )}
                {(lifecycleMeta.key === "notified" ||
                  lifecycleMeta.key === "awaiting_it") && (
                  <Headphones size={13} aria-hidden="true" />
                )}
                <span>{lifecycleMeta.label}</span>
              </span>
            </div>

            {typeof onRefreshTicketStatus === "function" && (
              <button
                type="button"
                className="refresh-status-btn"
                disabled={isRefreshingStatus || isSubmittingApproval}
                onClick={() => onRefreshTicketStatus(messageId, ticket.ticket_id)}
              >
                <RefreshCw
                  size={13}
                  className={isRefreshingStatus ? "spin-icon" : undefined}
                  aria-hidden="true"
                />
                <span>
                  {isRefreshingStatus ? "Refreshing..." : "Refresh Ticket Status"}
                </span>
              </button>
            )}
          </div>

          {approvalState?.refreshErrorMessage && (
            <p className="approval-error" role="alert">
              {approvalState.refreshErrorMessage}
            </p>
          )}

          {workflowType === "technical_escalation" && (
            <div
              className={`approval-status-note ${
                notificationStatus === "failed"
                  ? "approval-status-note--warning"
                  : isCriticalPriority
                    ? "approval-status-note--urgent"
                    : "approval-status-note--it"
              }`}
              role="status"
            >
              {notificationStatus === "failed" ? (
                <AlertTriangle size={15} aria-hidden="true" />
              ) : (
                <Headphones size={15} aria-hidden="true" />
              )}
              <div className="approval-status-note__content">
                <p className="approval-status-note__title">
                  {isCriticalPriority
                    ? "Critical Incident – Escalated to IT Support Team"
                    : "Escalated to IT Support Team"}
                </p>
                <p className="approval-status-note__text">
                  {notificationStatus === "sent"
                    ? "IT support team notification sent. Your ticket is awaiting IT action."
                    : notificationStatus === "failed"
                      ? "Your ticket is saved and awaiting IT action, but automated IT notification email delivery failed."
                      : notificationStatus === "skipped"
                        ? "Your ticket has been escalated to the IT support team and is awaiting IT action."
                        : "Your ticket has been escalated to the IT support team and is awaiting IT action."}
                </p>
                {notificationStatus === "sent" && notificationSentTimestamp && (
                  <p className="approval-status-note__meta">
                    Notified: {notificationSentTimestamp}
                  </p>
                )}
                {notificationStatus === "failed" &&
                  latestNotification?.email_error && (
                    <p className="approval-status-note__meta">
                      Delivery note: {latestNotification.email_error}
                    </p>
                  )}
              </div>
            </div>
          )}

          {workflowType === "standard_service_request" && (
            <div className="approval-status-note approval-status-note--it" role="status">
              <Headphones size={15} aria-hidden="true" />
              <div className="approval-status-note__content">
                <p className="approval-status-note__title">
                  Submitted to IT Service Desk
                </p>
                <p className="approval-status-note__text">
                  {notificationStatus === "sent"
                    ? "Already approved or catalog-cleared — routed directly to the IT support team for fulfillment."
                    : notificationStatus === "failed"
                      ? "This service request does not require manager approval, though the automated IT team email could not be delivered."
                      : "This service request does not require manager approval and is awaiting IT action."}
                </p>
                {notificationStatus === "sent" && notificationSentTimestamp && (
                  <p className="approval-status-note__meta">
                    Notified: {notificationSentTimestamp}
                  </p>
                )}
              </div>
            </div>
          )}

          {canSendForApproval && (
            <form className="approval-form" onSubmit={handleApprovalSubmit} noValidate>
              <label className="approval-form__label" htmlFor={approvalInputId}>
                Select Manager for Approval
              </label>
              <div className="approval-form__controls">
                <select
                  id={approvalInputId}
                  className="approval-input"
                  value={managerEmail}
                  onChange={(event) => {
                    setManagerEmail(event.target.value);
                    if (localError) {
                      setLocalError("");
                    }
                  }}
                  disabled={isSubmittingApproval || managerOptions.length === 0}
                  aria-label="Select Manager for Approval"
                >
                  <option value="">
                    {managerOptions.length > 0
                      ? "Select a manager..."
                      : "No configured managers available"}
                  </option>
                  {managerOptions.map((email) => (
                    <option key={email} value={email}>
                      {email}
                    </option>
                  ))}
                </select>
                <button
                  type="submit"
                  className="approval-submit-btn"
                  disabled={
                    isSubmittingApproval ||
                    managerOptions.length === 0 ||
                    !managerEmail.trim()
                  }
                >
                  {isSubmittingApproval ? (
                    <>
                      <Loader2 size={14} className="spin-icon" aria-hidden="true" />
                      <span>Sending Approval Request...</span>
                    </>
                  ) : (
                    <>
                      <Mail size={14} aria-hidden="true" />
                      <span>Send for Manager Approval</span>
                    </>
                  )}
                </button>
              </div>
              {approvalError && (
                <p className="approval-error" role="alert">
                  {approvalError}
                </p>
              )}
            </form>
          )}

          {workflowType === "manager_approval_service_request" &&
            lifecycleStatus === "pending_approval" && (
              <div className="approval-status-note approval-status-note--pending" role="status">
                <Clock size={15} aria-hidden="true" />
                <div className="approval-status-note__content">
                  <p className="approval-status-note__title">
                    Pending Manager Approval
                  </p>
                  <p className="approval-status-note__text">
                    {approvalState?.message ||
                      (latestApproval?.manager_email
                        ? `Approval request sent to ${latestApproval.manager_email}.`
                        : "Waiting for manager approval.")}
                  </p>
                  {approvalSentTimestamp && (
                    <p className="approval-status-note__meta">
                      Sent: {approvalSentTimestamp}
                    </p>
                  )}
                </div>
              </div>
            )}

          {workflowType === "manager_approval_service_request" &&
            (lifecycleStatus === "approved" || lifecycleStatus === "rejected") && (
              <div
                className={`approval-decision-box ${
                  lifecycleStatus === "approved"
                    ? "approval-decision-box--approved"
                    : "approval-decision-box--rejected"
                }`}
                role="status"
              >
                <div className="approval-decision-box__header">
                  {lifecycleStatus === "approved" ? (
                    <CheckCircle2 size={16} aria-hidden="true" />
                  ) : (
                    <XCircle size={16} aria-hidden="true" />
                  )}
                  <strong>
                    {lifecycleStatus === "approved"
                      ? "Approved – Awaiting IT Action"
                      : "Rejected by Manager"}
                  </strong>
                </div>

                {lifecycleStatus === "approved" && (
                  <p className="approval-decision-box__meta">
                    {decisionManager.hasIdentity
                      ? "Manager approval has been recorded. This request is now awaiting IT Support fulfillment."
                      : "Your request is now awaiting IT Support fulfillment."}
                  </p>
                )}

                {decisionManager.hasIdentity ? (
                  <p className="approval-decision-box__meta">
                    <strong>Manager:</strong> {decisionManager.label}
                  </p>
                ) : (
                  <p className="approval-decision-box__meta">
                    {decisionManager.label}
                  </p>
                )}

                {decisionTimestamp && (
                  <p className="approval-decision-box__meta">
                    <strong>Decision Time:</strong> {decisionTimestamp}
                  </p>
                )}

                {latestApproval?.manager_comment && (
                  <p className="approval-decision-box__comment">
                    <strong>Manager Comment:</strong>{" "}
                    {latestApproval.manager_comment}
                  </p>
                )}
              </div>
            )}
        </div>
      )}
    </section>
  );
}

function AssistantMessageCard({
  message,
  availableManagers = [],
  onSubmitFeedback,
  onRequestEscalation,
  onRequestTicketApproval,
  onRefreshTicketStatus,
}) {
  const assistantData = message.assistantData;
  const legacyClassification = message.classification;

  if (!assistantData && legacyClassification) {
    return (
      <article className="message-row message-row--assistant">
        <div
          className="message-avatar message-avatar--assistant"
          aria-hidden="true"
        >
          <Bot size={16} />
        </div>

        <div className="message-bubble message-bubble--assistant">
          <div className="message-bubble__meta message-bubble__meta--assistant">
            <span className="message-bubble__sender">IntelliDesk AI</span>
            <time className="message-bubble__time">{message.timestamp}</time>
          </div>
          <p className="guidance-summary">
            Your IT support request has been received.
          </p>
        </div>
      </article>
    );
  }

  const {
    active_agent: activeAgent,
    answer,
    escalation_recommended: escalationRecommended,
    needs_feedback: needsFeedback,
    retrieval,
    troubleshooting,
    service_request: serviceRequest,
    feedback,
    escalation,
  } = assistantData;

  const feedbackState = message.feedbackState || { status: "idle" };
  const escalationState = message.escalationState || { status: "idle" };
  const approvalState = message.approvalState || {
    status: "idle",
    ticketStatus: "open",
  };

  const followUpEscalation =
    escalationState.response?.escalation ||
    feedbackState.response?.escalation ||
    escalation ||
    null;

  const showEscalationButton =
    !followUpEscalation &&
    activeAgent !== "feedback_agent" &&
    typeof onRequestEscalation === "function";

  const isEscalationSubmitting = escalationState.status === "submitting";
  const isFeedbackSubmitting = feedbackState.status === "submitting";
  const dynamicHeading = deriveGuidanceHeading(assistantData);

  return (
    <article className="message-row message-row--assistant">
      <div
        className="message-avatar message-avatar--assistant"
        aria-hidden="true"
      >
        <Bot size={16} />
      </div>

      <div className="message-bubble message-bubble--assistant">
        <div className="message-bubble__meta message-bubble__meta--assistant">
          <span className="message-bubble__sender">IntelliDesk AI</span>
          <time className="message-bubble__time">{message.timestamp}</time>
        </div>

        {troubleshooting && (
          <div className="guidance-section">
            <div className="guidance-heading-row">
              <Wrench size={15} aria-hidden="true" />
              <h2 className="guidance-heading">{dynamicHeading}</h2>
            </div>

            <p className="guidance-summary">
              {formatDisplayText(troubleshooting.summary)}
            </p>

            {Array.isArray(troubleshooting.safety_warnings) &&
              troubleshooting.safety_warnings.length > 0 && (
                <div className="safety-warning-box" role="alert">
                  <AlertTriangle size={16} aria-hidden="true" />
                  <div>
                    <strong>Safety & Security Notice</strong>
                    <ul>
                      {troubleshooting.safety_warnings.map((warning, idx) => (
                        <li key={idx}>{formatDisplayText(warning)}</li>
                      ))}
                    </ul>
                  </div>
                </div>
              )}

            {Array.isArray(troubleshooting.steps) &&
              troubleshooting.steps.length > 0 && (
                <div className="guidance-block">
                  <h3 className="guidance-block__title">Recommended Steps</h3>
                  <ol className="guidance-steps">
                    {troubleshooting.steps.map((step, idx) => (
                      <li key={idx}>
                        {formatDisplayText(stripLeadingStepNumber(step))}
                      </li>
                    ))}
                  </ol>
                </div>
              )}

            {troubleshooting.verification && (
              <div className="verification-box">
                <CheckCircle2 size={15} aria-hidden="true" />
                <span>
                  <strong>Verification:</strong>{" "}
                  {formatDisplayText(troubleshooting.verification)}
                </span>
              </div>
            )}

            {troubleshooting.escalation_guidance && !followUpEscalation && (
              <p className="guidance-escalation-note">
                <strong>Escalation Guidance:</strong>{" "}
                {formatDisplayText(troubleshooting.escalation_guidance)}
              </p>
            )}
          </div>
        )}

        {!troubleshooting && serviceRequest && (
          <div className="guidance-section">
            <div className="guidance-heading-row">
              <ClipboardList size={15} aria-hidden="true" />
              <h2 className="guidance-heading">{dynamicHeading}</h2>
            </div>

            <p className="guidance-summary">
              {formatDisplayText(serviceRequest.summary)}
            </p>

            {Array.isArray(serviceRequest.required_information) &&
              serviceRequest.required_information.length > 0 && (
                <div className="guidance-block">
                  <h3 className="guidance-block__title">Required Information</h3>
                  <ul className="guidance-bullets">
                    {serviceRequest.required_information.map((item, idx) => (
                      <li key={idx}>{formatDisplayText(item)}</li>
                    ))}
                  </ul>
                </div>
              )}

            {Array.isArray(serviceRequest.approval_requirements) &&
              serviceRequest.approval_requirements.length > 0 && (
                <div className="guidance-block">
                  <h3 className="guidance-block__title">
                    Approval Requirements
                  </h3>
                  <ul className="guidance-bullets">
                    {serviceRequest.approval_requirements.map((item, idx) => (
                      <li key={idx}>{formatDisplayText(item)}</li>
                    ))}
                  </ul>
                </div>
              )}

            {Array.isArray(serviceRequest.next_steps) &&
              serviceRequest.next_steps.length > 0 && (
                <div className="guidance-block">
                  <h3 className="guidance-block__title">Next Steps</h3>
                  <ol className="guidance-steps">
                    {serviceRequest.next_steps.map((step, idx) => (
                      <li key={idx}>
                        {formatDisplayText(stripLeadingStepNumber(step))}
                      </li>
                    ))}
                  </ol>
                </div>
              )}

            {serviceRequest.escalation_guidance && !followUpEscalation && (
              <p className="guidance-escalation-note">
                <strong>Escalation Guidance:</strong>{" "}
                {formatDisplayText(serviceRequest.escalation_guidance)}
              </p>
            )}
          </div>
        )}

        {!troubleshooting && !serviceRequest && answer && (
          <div className="guidance-section">
            <div className="guidance-heading-row">
              <Info size={15} aria-hidden="true" />
              <h2 className="guidance-heading">{dynamicHeading}</h2>
            </div>

            {!escalation ? (
              <p className="message-bubble__text">{formatDisplayText(answer)}</p>
            ) : (
              <p className="guidance-summary">
                {feedback?.confirmation_message
                  ? formatDisplayText(feedback.confirmation_message)
                  : retrieval && !retrieval.sufficient_knowledge_found
                    ? formatDisplayText(retrieval.answer)
                    : "Your request has been reviewed for IT Support assistance."}
              </p>
            )}
          </div>
        )}

        {followUpEscalation && (
          <EscalationCard
            messageId={message.id}
            escalation={followUpEscalation}
            assistantData={assistantData}
            approvalState={approvalState}
            availableManagers={availableManagers}
            onRequestTicketApproval={onRequestTicketApproval}
            onRefreshTicketStatus={onRefreshTicketStatus}
          />
        )}

        {!followUpEscalation && escalationRecommended && (
          <div className="escalation-hint-banner">
            <ShieldAlert size={15} aria-hidden="true" />
            <span>
              Escalation to IT Support is recommended if you need further help.
            </span>
          </div>
        )}

        {showEscalationButton && (
          <div className="escalation-action-row">
            <button
              type="button"
              className="escalate-btn"
              disabled={isEscalationSubmitting || isFeedbackSubmitting}
              onClick={() => onRequestEscalation(message.id)}
            >
              {isEscalationSubmitting ? (
                <>
                  <Loader2 size={14} className="spin-icon" aria-hidden="true" />
                  <span>Requesting Human Escalation...</span>
                </>
              ) : (
                <>
                  <Headphones size={14} aria-hidden="true" />
                  <span>Request Human Escalation</span>
                </>
              )}
            </button>

            {escalationState.status === "error" && escalationState.errorMessage && (
              <p className="feedback-box__error" role="alert">
                {escalationState.errorMessage}
              </p>
            )}
          </div>
        )}

        {(needsFeedback || feedbackState.status === "submitted") && (
          <FeedbackForm
            messageId={message.id}
            feedbackState={feedbackState}
            isEscalated={Boolean(escalationState.response?.escalation)}
            isBusy={isEscalationSubmitting}
            onSubmitFeedback={onSubmitFeedback}
          />
        )}
      </div>
    </article>
  );
}

function MessageList({
  messages,
  isLoading = false,
  endRef,
  availableManagers = [],
  onSubmitFeedback,
  onRequestEscalation,
  onRequestTicketApproval,
  onRefreshTicketStatus,
}) {
  return (
    <div
      className="message-list"
      role="log"
      aria-live="polite"
      aria-label="Conversation messages"
    >
      {messages.map((message) => {
        if (message.role === "notice") {
          return (
            <div key={message.id} className="notice-banner" role="status">
              <Info size={16} aria-hidden="true" />
              <span>{message.content}</span>
            </div>
          );
        }

        if (message.role === "error") {
          return (
            <div key={message.id} className="error-banner" role="alert">
              <AlertCircle size={16} aria-hidden="true" />
              <div>
                <strong>{message.title || "Unable to process request"}</strong>
                <p className="error-banner__text">{message.content}</p>
              </div>
            </div>
          );
        }

        if (message.role === "assistant") {
          return (
            <AssistantMessageCard
              key={message.id}
              message={message}
              availableManagers={availableManagers}
              onSubmitFeedback={onSubmitFeedback}
              onRequestEscalation={onRequestEscalation}
              onRequestTicketApproval={onRequestTicketApproval}
              onRefreshTicketStatus={onRefreshTicketStatus}
            />
          );
        }

        return (
          <article key={message.id} className="message-row message-row--user">
            <div className="message-bubble message-bubble--user">
              <div className="message-bubble__meta">
                <span className="message-bubble__sender">You</span>
                <time className="message-bubble__time">{message.timestamp}</time>
              </div>
              <p className="message-bubble__text">{message.content}</p>
            </div>
            <div className="message-avatar message-avatar--user" aria-hidden="true">
              <User size={16} />
            </div>
          </article>
        );
      })}

      {isLoading && (
        <div className="message-row message-row--assistant" role="status" aria-live="polite">
          <div className="message-avatar message-avatar--assistant" aria-hidden="true">
            <Bot size={16} />
          </div>
          <div className="message-bubble message-bubble--assistant message-bubble--loading">
            <Loader2 size={16} className="spin-icon" aria-hidden="true" />
            <span>Finding the best IT support guidance for you...</span>
          </div>
        </div>
      )}

      <div ref={endRef} />
    </div>
  );
}

export { EscalationCard, deriveTicketWorkflow };
export default MessageList;
