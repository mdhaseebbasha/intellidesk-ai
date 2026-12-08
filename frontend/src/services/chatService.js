import { API_BASE_URL } from "../config/env";

const DEFAULT_TIMEOUT_MS = 35000;
const ASSISTANT_TIMEOUT_MS = 90000;
const REQUIRED_FIELDS = ["intent", "category", "priority", "next_agent", "reason"];
const EMAIL_REGEX = /^[^@\s]+@[^@\s]+\.[^@\s]+$/;

export class ChatServiceError extends Error {
  constructor(message, status = null) {
    super(message);
    this.name = "ChatServiceError";
    this.status = status;
  }
}

export const CHAT_API_CONFIG = {
  baseUrl: API_BASE_URL,
  classifyEndpoint: `${API_BASE_URL}/api/classify`,
  assistantEndpoint: `${API_BASE_URL}/api/assistant`,
  managersEndpoint: `${API_BASE_URL}/api/approvals/managers`,
  requestApprovalEndpoint: (ticketReference) =>
    `${API_BASE_URL}/api/tickets/${encodeURIComponent(ticketReference)}/request-approval`,
  ticketStatusEndpoint: (ticketReference) =>
    `${API_BASE_URL}/api/tickets/${encodeURIComponent(ticketReference)}`,
  isConnected: true,
};

function extractErrorMessage(payload, statusCode, fallbackLabel = "Request") {
  if (payload && typeof payload === "object") {
    if (payload.error && typeof payload.error.message === "string") {
      const details = Array.isArray(payload.error.details)
        ? payload.error.details
            .map((item) => item?.msg)
            .filter(Boolean)
            .join("; ")
        : "";
      return details ? `${payload.error.message}: ${details}` : payload.error.message;
    }

    if (typeof payload.detail === "string") {
      return payload.detail;
    }
  }

  return `${fallbackLabel} failed (HTTP ${statusCode}).`;
}

function validateClassificationResponse(payload) {
  if (!payload || typeof payload !== "object" || Array.isArray(payload)) {
    throw new ChatServiceError(
      "Received an unexpected response format from the classification service.",
      502
    );
  }

  for (const field of REQUIRED_FIELDS) {
    if (typeof payload[field] !== "string" || !payload[field].trim()) {
      throw new ChatServiceError(
        `Classification response is missing a valid "${field}" field.`,
        502
      );
    }
  }

  return {
    intent: payload.intent.trim(),
    category: payload.category.trim(),
    priority: payload.priority.trim(),
    next_agent: payload.next_agent.trim(),
    reason: payload.reason.trim(),
  };
}

function validateAssistantResponse(payload) {
  if (!payload || typeof payload !== "object" || Array.isArray(payload)) {
    throw new ChatServiceError(
      "Received an unexpected response format from the IntelliDesk assistant service.",
      502
    );
  }

  if (typeof payload.active_agent !== "string" || !payload.active_agent.trim()) {
    throw new ChatServiceError(
      'Assistant response is missing a valid "active_agent" field.',
      502
    );
  }

  if (typeof payload.answer !== "string") {
    throw new ChatServiceError(
      'Assistant response is missing a valid "answer" field.',
      502
    );
  }

  return {
    active_agent: payload.active_agent.trim(),
    answer: payload.answer,
    conversation_id:
      typeof payload.conversation_id === "number" ? payload.conversation_id : null,
    employee_id:
      typeof payload.employee_id === "number" ? payload.employee_id : null,
    persisted_message_ids: Array.isArray(payload.persisted_message_ids)
      ? payload.persisted_message_ids
      : [],
    citations: Array.isArray(payload.citations)
      ? payload.citations.filter((c) => typeof c === "string" && c.trim())
      : [],
    escalation_recommended: Boolean(payload.escalation_recommended),
    needs_feedback: Boolean(payload.needs_feedback),
    classification:
      payload.classification && typeof payload.classification === "object"
        ? payload.classification
        : null,
    retrieval:
      payload.retrieval && typeof payload.retrieval === "object"
        ? payload.retrieval
        : null,
    troubleshooting:
      payload.troubleshooting && typeof payload.troubleshooting === "object"
        ? payload.troubleshooting
        : null,
    service_request:
      payload.service_request && typeof payload.service_request === "object"
        ? payload.service_request
        : null,
    feedback:
      payload.feedback && typeof payload.feedback === "object"
        ? payload.feedback
        : null,
    escalation:
      payload.escalation && typeof payload.escalation === "object"
        ? payload.escalation
        : null,
  };
}

function sanitizeNotificationSummary(rawNotification) {
  if (!rawNotification || typeof rawNotification !== "object") {
    return null;
  }
  const emailStatus =
    typeof rawNotification.email_status === "string"
      ? rawNotification.email_status.trim().toLowerCase()
      : "";
  if (!emailStatus) {
    return null;
  }
  return {
    email_status: emailStatus,
    email_error:
      typeof rawNotification.email_error === "string"
        ? rawNotification.email_error
        : null,
    sent_at:
      typeof rawNotification.sent_at === "string"
        ? rawNotification.sent_at
        : null,
  };
}

function sanitizeApprovalSummary(rawApproval) {
  if (!rawApproval || typeof rawApproval !== "object") {
    return null;
  }
  return {
    id: typeof rawApproval.id === "number" ? rawApproval.id : null,
    manager_email:
      typeof rawApproval.manager_email === "string"
        ? rawApproval.manager_email
        : "",
    decision:
      typeof rawApproval.decision === "string" ? rawApproval.decision : "pending",
    manager_comment:
      typeof rawApproval.manager_comment === "string"
        ? rawApproval.manager_comment
        : null,
    email_status:
      typeof rawApproval.email_status === "string"
        ? rawApproval.email_status
        : "pending",
    email_error:
      typeof rawApproval.email_error === "string" ? rawApproval.email_error : null,
    decided_by_email:
      typeof rawApproval.decided_by_email === "string" &&
      rawApproval.decided_by_email.trim()
        ? rawApproval.decided_by_email.trim()
        : null,
    sent_at:
      typeof rawApproval.sent_at === "string" ? rawApproval.sent_at : null,
    decided_at:
      typeof rawApproval.decided_at === "string" ? rawApproval.decided_at : null,
    created_at:
      typeof rawApproval.created_at === "string" ? rawApproval.created_at : null,
  };
}

function validateApprovalRequestResponse(payload) {
  if (!payload || typeof payload !== "object" || Array.isArray(payload)) {
    throw new ChatServiceError(
      "Received an unexpected response format from the approval service.",
      502
    );
  }
  if (
    typeof payload.ticket_reference !== "string" ||
    !payload.ticket_reference.trim() ||
    typeof payload.ticket_status !== "string" ||
    !payload.ticket_status.trim()
  ) {
    throw new ChatServiceError(
      "Approval response is missing required ticket details.",
      502
    );
  }

  return {
    ticket_reference: payload.ticket_reference.trim(),
    ticket_status: payload.ticket_status.trim(),
    approval: sanitizeApprovalSummary(payload.approval),
    message: typeof payload.message === "string" ? payload.message : "",
  };
}

function validateTicketStatusResponse(payload) {
  if (!payload || typeof payload !== "object" || Array.isArray(payload)) {
    throw new ChatServiceError(
      "Received an unexpected response format while checking ticket status.",
      502
    );
  }
  if (
    typeof payload.ticket_reference !== "string" ||
    !payload.ticket_reference.trim() ||
    typeof payload.status !== "string" ||
    !payload.status.trim()
  ) {
    throw new ChatServiceError(
      "Ticket status response is missing required ticket fields.",
      502
    );
  }

  return {
    ticket_reference: payload.ticket_reference.trim(),
    status: payload.status.trim(),
    priority: typeof payload.priority === "string" ? payload.priority : null,
    escalation_reason:
      typeof payload.escalation_reason === "string"
        ? payload.escalation_reason
        : "",
    structured_summary:
      typeof payload.structured_summary === "string"
        ? payload.structured_summary
        : "",
    created_at:
      typeof payload.created_at === "string" ? payload.created_at : null,
    latest_approval: sanitizeApprovalSummary(payload.latest_approval),
    latest_notification: sanitizeNotificationSummary(payload.latest_notification),
    available_managers: Array.isArray(payload.available_managers)
      ? payload.available_managers.filter(
          (item) => typeof item === "string" && item.trim()
        )
      : [],
  };
}

async function fetchJsonWithTimeout(
  endpoint,
  {
    method = "GET",
    bodyPayload = null,
    signal,
    timeoutMs,
    serviceLabel,
    timeoutMessage,
  }
) {
  const timeoutController = new AbortController();
  const timeoutId = setTimeout(() => timeoutController.abort(), timeoutMs);

  const forwardAbort = () => timeoutController.abort();
  if (signal) {
    if (signal.aborted) {
      clearTimeout(timeoutId);
      throw new DOMException("Request aborted", "AbortError");
    }
    signal.addEventListener("abort", forwardAbort, { once: true });
  }

  try {
    const fetchOptions = {
      method,
      headers: {},
      signal: timeoutController.signal,
    };
    if (bodyPayload !== null) {
      fetchOptions.headers["Content-Type"] = "application/json";
      fetchOptions.body = JSON.stringify(bodyPayload);
    }

    const response = await fetch(endpoint, fetchOptions);

    let payload = null;
    try {
      payload = await response.json();
    } catch {
      payload = null;
    }

    if (!response.ok) {
      throw new ChatServiceError(
        extractErrorMessage(payload, response.status, serviceLabel),
        response.status
      );
    }

    return payload;
  } catch (error) {
    if (error instanceof ChatServiceError) {
      throw error;
    }

    if (error?.name === "AbortError") {
      if (signal?.aborted) {
        throw error;
      }
      throw new ChatServiceError(timeoutMessage, 504);
    }

    if (error instanceof TypeError) {
      const target = API_BASE_URL || `the API server (${endpoint})`;
      throw new ChatServiceError(
        `Unable to reach ${target}. Verify the FastAPI backend is running on http://127.0.0.1:8000.`,
        0
      );
    }

    throw new ChatServiceError(
      `An unexpected error occurred while contacting ${serviceLabel.toLowerCase()}.`
    );
  } finally {
    clearTimeout(timeoutId);
    if (signal) {
      signal.removeEventListener("abort", forwardAbort);
    }
  }
}

/**
 * Send an employee query to the FastAPI Classification Agent endpoint.
 */
export async function classifyQuery(query, { signal } = {}) {
  const trimmedQuery = typeof query === "string" ? query.trim() : "";
  if (!trimmedQuery) {
    throw new ChatServiceError("Please enter a non-empty message before sending.", 400);
  }

  const payload = await fetchJsonWithTimeout(
    CHAT_API_CONFIG.classifyEndpoint,
    {
      method: "POST",
      bodyPayload: { query: trimmedQuery },
      signal,
      timeoutMs: DEFAULT_TIMEOUT_MS,
      serviceLabel: "Classification request",
      timeoutMessage: "The classification request timed out. Please try again.",
    }
  );
  return validateClassificationResponse(payload);
}

/**
 * Send a query, feedback submission, or escalation request to POST /api/assistant.
 */
export async function sendAssistantRequest(
  {
    query = null,
    conversation_id = null,
    employee_id = null,
    feedback = null,
    user_requested_human = false,
    failed_attempts = 0,
    attempted_steps = [],
    unresolved_symptoms = null,
    create_ticket = true,
  } = {},
  { signal } = {}
) {
  const trimmedQuery = typeof query === "string" ? query.trim() : "";
  if (!trimmedQuery && !feedback) {
    throw new ChatServiceError(
      "Please enter a non-empty message or submit feedback before sending.",
      400
    );
  }

  const requestBody = {
    user_requested_human: Boolean(user_requested_human),
    failed_attempts: Number.isInteger(failed_attempts) ? failed_attempts : 0,
    attempted_steps: Array.isArray(attempted_steps)
      ? attempted_steps.filter((step) => typeof step === "string" && step.trim())
      : [],
    create_ticket: Boolean(create_ticket),
  };

  if (trimmedQuery) {
    requestBody.query = trimmedQuery;
  }
  if (typeof conversation_id === "number" && conversation_id > 0) {
    requestBody.conversation_id = conversation_id;
  }
  if (typeof employee_id === "number" && employee_id > 0) {
    requestBody.employee_id = employee_id;
  }
  if (typeof unresolved_symptoms === "string" && unresolved_symptoms.trim()) {
    requestBody.unresolved_symptoms = unresolved_symptoms.trim();
  }
  if (feedback && typeof feedback === "object") {
    requestBody.feedback = {
      resolution_status: feedback.resolution_status,
      rating: Number(feedback.rating),
      ...(typeof feedback.comment === "string" && feedback.comment.trim()
        ? { comment: feedback.comment }
        : {}),
    };
  }

  const payload = await fetchJsonWithTimeout(
    CHAT_API_CONFIG.assistantEndpoint,
    {
      method: "POST",
      bodyPayload: requestBody,
      signal,
      timeoutMs: ASSISTANT_TIMEOUT_MS,
      serviceLabel: "Assistant request",
      timeoutMessage:
        "The assistant request timed out after 90 seconds. Please try again.",
    }
  );
  return validateAssistantResponse(payload);
}

/**
 * Send a manager approval request email for a created escalation ticket.
 */
export async function requestTicketApproval(
  ticketReference,
  managerEmail = null,
  { signal } = {}
) {
  const cleanedRef =
    typeof ticketReference === "string" ? ticketReference.trim().toUpperCase() : "";
  if (!cleanedRef) {
    throw new ChatServiceError("A valid ticket reference is required.", 400);
  }

  const trimmedEmail =
    typeof managerEmail === "string" ? managerEmail.trim() : "";
  if (!trimmedEmail) {
    throw new ChatServiceError("Please select a manager before sending for approval.", 400);
  }
  if (
    trimmedEmail.includes("\r") ||
    trimmedEmail.includes("\n") ||
    trimmedEmail.includes(",") ||
    trimmedEmail.includes(";") ||
    !EMAIL_REGEX.test(trimmedEmail)
  ) {
    throw new ChatServiceError("Please select one valid manager email address.", 400);
  }

  const payload = await fetchJsonWithTimeout(
    CHAT_API_CONFIG.requestApprovalEndpoint(cleanedRef),
    {
      method: "POST",
      bodyPayload: { manager_email: trimmedEmail },
      signal,
      timeoutMs: DEFAULT_TIMEOUT_MS,
      serviceLabel: "Approval request",
      timeoutMessage: "The approval email request timed out. Please try again.",
    }
  );
  return validateApprovalRequestResponse(payload);
}

/**
 * Retrieve the latest status and manager decision for an escalation ticket.
 */
export async function getTicketStatus(ticketReference, { signal } = {}) {
  const cleanedRef =
    typeof ticketReference === "string" ? ticketReference.trim().toUpperCase() : "";
  if (!cleanedRef) {
    throw new ChatServiceError("A valid ticket reference is required.", 400);
  }

  const payload = await fetchJsonWithTimeout(
    CHAT_API_CONFIG.ticketStatusEndpoint(cleanedRef),
    {
      method: "GET",
      signal,
      timeoutMs: DEFAULT_TIMEOUT_MS,
      serviceLabel: "Ticket status check",
      timeoutMessage: "Checking ticket status timed out. Please try again.",
    }
  );
  return validateTicketStatusResponse(payload);
}

/**
 * Retrieve the configured list of allowed managers from MANAGER_EMAILS.
 */
export async function getAvailableManagers({ signal } = {}) {
  const payload = await fetchJsonWithTimeout(CHAT_API_CONFIG.managersEndpoint, {
    method: "GET",
    signal,
    timeoutMs: DEFAULT_TIMEOUT_MS,
    serviceLabel: "Configured managers lookup",
    timeoutMessage: "Loading configured managers timed out. Please try again.",
  });
  if (!payload || typeof payload !== "object" || !Array.isArray(payload.managers)) {
    throw new ChatServiceError(
      "Received an unexpected response format from the managers endpoint.",
      502
    );
  }
  return payload.managers.filter((item) => typeof item === "string" && item.trim());
}
