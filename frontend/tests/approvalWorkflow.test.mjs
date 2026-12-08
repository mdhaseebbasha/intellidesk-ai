import test, { after, before } from "node:test";
import assert from "node:assert/strict";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { createServer } from "vite";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const frontendRoot = path.resolve(__dirname, "..");

let viteServer;
let chatService;
let EscalationCard;
let deriveTicketWorkflow;

function createServiceRequestApprovalAssistantData(overrides = {}) {
  return {
    active_agent: "escalation_agent",
    classification: {
      intent: "service_request",
      category: "hardware",
      priority: "medium",
      next_agent: "service_request_agent",
      reason: "New laptop request",
    },
    service_request: {
      request_category: "hardware_request",
      summary: "New corporate laptop request requires manager approval.",
      required_information: ["Business justification"],
      approval_requirements: ["Manager approval required"],
      next_steps: ["Submit hardware request for approval."],
      sufficient_knowledge_found: true,
      escalation_recommended: true,
    },
    troubleshooting: null,
    ...overrides,
  };
}

function createServiceRequestEscalation(overrides = {}) {
  return {
    escalation_recommended: true,
    escalation_reason: "Routine IT service request requiring details collection and approval.",
    priority: "P4",
    policy_reference: "KB-ESCALATION-005 (11_escalation_policies.pdf, Pages 1-2)",
    structured_summary: "Provision replacement corporate laptop for employee",
    missing_information: ["Employee asset tag"],
    support_package: {
      original_issue: "New laptop request for engineering role",
      source_agent: "service_request_agent",
      citations: [],
    },
    ticket: {
      ticket_status: "created",
      ticket_id: "ESC-000042",
      status: "open",
    },
    ...overrides,
  };
}

function createTechnicalEscalation(overrides = {}) {
  return {
    escalation_recommended: true,
    escalation_reason:
      "Routine technical issue remains unresolved after documented troubleshooting attempts.",
    priority: "P3",
    policy_reference: "KB-ESCALATION-004 (11_escalation_policies.pdf, Page 1)",
    structured_summary: "Corporate Wi-Fi continues dropping after adapter reset.",
    missing_information: ["Device OS version"],
    support_package: {
      original_issue: "Corporate Wi-Fi keeps disconnecting after troubleshooting",
      source_agent: "troubleshooting_agent",
      citations: ["02_network_troubleshooting.pdf (Page 1)"],
    },
    ticket: {
      ticket_status: "created",
      ticket_id: "ESC-000088",
      status: "open",
    },
    ...overrides,
  };
}

function renderCard(props) {
  return renderToStaticMarkup(React.createElement(EscalationCard, props));
}

function assertNoInternalLeaks(html) {
  for (const forbidden of [
    "troubleshooting_agent",
    "service_request_agent",
    "escalation_agent",
    "classification_agent",
    "retrieval_agent",
    ".pdf",
  ]) {
    assert.equal(
      html.includes(forbidden),
      false,
      `Rendered HTML must not expose internal identifier: ${forbidden}`
    );
  }
}

before(async () => {
  viteServer = await createServer({
    root: frontendRoot,
    logLevel: "silent",
    optimizeDeps: { noDiscovery: true },
    server: {
      middlewareMode: true,
      hmr: false,
    },
    appType: "custom",
  });

  chatService = await viteServer.ssrLoadModule("/src/services/chatService.js");
  const messageListMod = await viteServer.ssrLoadModule(
    "/src/components/MessageList.jsx"
  );
  EscalationCard = messageListMod.EscalationCard;
  deriveTicketWorkflow = messageListMod.deriveTicketWorkflow;
});

after(async () => {
  await viteServer?.close();
});

test("requestTicketApproval sends manager_email to POST /api/tickets/{ref}/request-approval and strips any approval_token", async () => {
  const originalFetch = globalThis.fetch;
  let capturedRequest = null;

  globalThis.fetch = async (url, options) => {
    capturedRequest = { url, options };
    return new Response(
      JSON.stringify({
        ticket_reference: "ESC-000042",
        ticket_status: "pending_approval",
        message: "Approval request sent to manager@company.com.",
        approval: {
          id: 7,
          manager_email: "manager@company.com",
          approval_token: "secret-should-never-surface",
          decision: "pending",
          manager_comment: null,
          email_status: "sent",
          email_error: null,
          sent_at: "2026-12-08T10:15:00Z",
          decided_at: null,
          created_at: "2026-12-08T10:15:00Z",
        },
      }),
      { status: 200, headers: { "Content-Type": "application/json" } }
    );
  };

  try {
    const result = await chatService.requestTicketApproval(
      "ESC-000042",
      "  manager@company.com  "
    );

    assert.equal(
      capturedRequest.url,
      "/api/tickets/ESC-000042/request-approval"
    );
    assert.equal(capturedRequest.options.method, "POST");
    assert.deepEqual(JSON.parse(capturedRequest.options.body), {
      manager_email: "manager@company.com",
    });

    assert.equal(result.ticket_reference, "ESC-000042");
    assert.equal(result.ticket_status, "pending_approval");
    assert.equal(result.approval.manager_email, "manager@company.com");
    assert.equal(result.approval.email_status, "sent");
    assert.equal("approval_token" in result.approval, false);
    assert.equal(JSON.stringify(result).includes("secret-should-never-surface"), false);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("technical escalation hides manager approval controls and handles missing notification metadata truthfully", () => {
  const techAssistantData = {
    active_agent: "escalation_agent",
    classification: { intent: "technical_issue", category: "network", priority: "medium" },
    troubleshooting: { summary: "Reset adapter." },
    service_request: null,
  };

  const missingMetaHtml = renderCard({
    messageId: "msg-tech-1",
    escalation: createTechnicalEscalation(),
    assistantData: techAssistantData,
    approvalState: { status: "idle", ticketStatus: "open" },
    onRequestTicketApproval: () => {},
    onRefreshTicketStatus: () => {},
  });

  assert.match(missingMetaHtml, /Escalation Ticket Created: ESC-000088/);
  assert.match(missingMetaHtml, />Awaiting IT Action</);
  assert.match(missingMetaHtml, /Escalated to IT Support Team/);
  assert.match(
    missingMetaHtml,
    /Your ticket has been escalated to the IT support team and is awaiting IT action\./
  );
  assert.match(missingMetaHtml, /Refresh Ticket Status/);
  assert.equal(missingMetaHtml.includes("Manager Email for Approval"), false);
  assert.equal(missingMetaHtml.includes("Send for Manager Approval"), false);
  // Must NOT invent notification sent/failed status when metadata is absent
  assert.equal(missingMetaHtml.includes("Notification Sent"), false);
  assert.equal(missingMetaHtml.includes("Notification Failed"), false);
  assertNoInternalLeaks(missingMetaHtml);

  // Critical P1 security escalation + notification sent metadata when available
  const p1SentHtml = renderCard({
    messageId: "msg-tech-p1",
    escalation: createTechnicalEscalation({
      priority: "P1",
      policy_reference: "KB-ESCALATION-001 (11_escalation_policies.pdf, Page 1)",
      ticket: { ticket_status: "created", ticket_id: "ESC-000090", status: "open" },
    }),
    assistantData: { active_agent: "escalation_agent", service_request: null },
    approvalState: {
      status: "idle",
      ticketStatus: "open",
      latestNotification: {
        email_status: "sent",
        sent_at: "2026-12-08T12:15:00Z",
      },
    },
    onRequestTicketApproval: () => {},
    onRefreshTicketStatus: () => {},
  });

  assert.match(p1SentHtml, /Notification Sent – Awaiting IT Action/);
  assert.match(p1SentHtml, /Critical Incident – Escalated to IT Support Team/);
  assert.match(p1SentHtml, /IT support team notification sent\./);
  assert.equal(p1SentHtml.includes("Send for Manager Approval"), false);
  assertNoInternalLeaks(p1SentHtml);

  // IT notification failure metadata when available
  const failedNotifHtml = renderCard({
    messageId: "msg-tech-fail",
    escalation: createTechnicalEscalation(),
    assistantData: techAssistantData,
    approvalState: {
      status: "idle",
      ticketStatus: "open",
      latestNotification: {
        email_status: "failed",
        email_error: "SMTP connection timed out.",
      },
    },
    onRequestTicketApproval: () => {},
    onRefreshTicketStatus: () => {},
  });

  assert.match(failedNotifHtml, /Notification Failed – Awaiting IT Action/);
  assert.match(failedNotifHtml, /automated IT notification email delivery failed/);
  assert.match(failedNotifHtml, /SMTP connection timed out\./);
  assert.equal(failedNotifHtml.includes("Send for Manager Approval"), false);
});

test("service request requiring manager approval shows approval controls when open and Pending Manager Approval once sent", () => {
  const openHtml = renderCard({
    messageId: "msg-sr-open",
    escalation: createServiceRequestEscalation(),
    assistantData: createServiceRequestApprovalAssistantData(),
    approvalState: { status: "idle", ticketStatus: "open" },
    availableManagers: ["mgr1@company.com", "mgr2@company.com"],
    onRequestTicketApproval: () => {},
    onRefreshTicketStatus: () => {},
  });

  assert.match(openHtml, /Escalation Ticket Created: ESC-000042/);
  assert.match(openHtml, />Open</);
  assert.match(openHtml, /Select Manager for Approval/);
  assert.match(openHtml, /<select[^>]*class="approval-input"/);
  assert.match(openHtml, /<option value=""[^>]*>Select a manager\.\.\.<\/option>/);
  assert.match(openHtml, /<option value="mgr1@company\.com">mgr1@company\.com<\/option>/);
  assert.match(openHtml, /<option value="mgr2@company\.com">mgr2@company\.com<\/option>/);
  assert.match(openHtml, /Send for Manager Approval/);
  assert.match(openHtml, /<button[^>]*type="submit"[^>]*disabled=""/);
  assert.match(openHtml, /Refresh Ticket Status/);
  assertNoInternalLeaks(openHtml);

  const pendingHtml = renderCard({
    messageId: "msg-sr-pending",
    escalation: createServiceRequestEscalation(),
    assistantData: createServiceRequestApprovalAssistantData(),
    approvalState: {
      status: "sent",
      ticketStatus: "pending_approval",
      message: "Approval request sent to manager@company.com.",
      latestApproval: {
        id: 7,
        manager_email: "manager@company.com",
        decision: "pending",
        email_status: "sent",
        sent_at: "2026-12-08T10:15:00Z",
        approval_token: "leaked-token-must-not-render",
      },
    },
    onRequestTicketApproval: () => {},
    onRefreshTicketStatus: () => {},
  });

  assert.match(pendingHtml, /Pending Manager Approval/);
  assert.match(pendingHtml, /Approval request sent to manager@company\.com\./);
  assert.equal(pendingHtml.includes("Send for Manager Approval"), false);
  assert.equal(pendingHtml.includes("leaked-token-must-not-render"), false);
});

test("normal service request without manager approval requirement hides manager approval controls", () => {
  const standardSrAssistantData = createServiceRequestApprovalAssistantData({
    service_request: {
      request_category: "printer_access",
      summary: "Create request for approved printer mapping.",
      required_information: ["Location and printer name"],
      approval_requirements: [],
      next_steps: ["Submit printer mapping request."],
      sufficient_knowledge_found: true,
      escalation_recommended: true,
    },
  });

  const html = renderCard({
    messageId: "msg-sr-printer",
    escalation: createServiceRequestEscalation({
      structured_summary: "Create request for approved third floor printer mapping.",
      support_package: {
        original_issue: "Printer access request for third floor",
        source_agent: "service_request_agent",
        citations: [],
      },
    }),
    assistantData: standardSrAssistantData,
    approvalState: { status: "idle", ticketStatus: "open" },
    onRequestTicketApproval: () => {},
    onRefreshTicketStatus: () => {},
  });

  assert.match(html, />Awaiting IT Action</);
  assert.match(html, /Submitted to IT Service Desk/);
  assert.match(html, /does not require manager approval and is awaiting IT action/);
  assert.equal(html.includes("Manager Email for Approval"), false);
  assert.equal(html.includes("Send for Manager Approval"), false);
  assertNoInternalLeaks(html);

  assert.equal(
    deriveTicketWorkflow({
      escalation: createServiceRequestEscalation({
        support_package: {
          original_issue: "Shared folder access request for project archive",
          source_agent: "service_request_agent",
        },
      }),
      assistantData: createServiceRequestApprovalAssistantData({
        service_request: {
          request_category: "shared_folder_access",
          summary: "Shared folder access requires folder owner approval.",
          approval_requirements: ["Folder owner approval required"],
          sufficient_knowledge_found: true,
        },
      }),
    }),
    "standard_service_request"
  );

  // Under the universal software rule, even catalog/license-owner wording triggers manager approval
  assert.equal(
    deriveTicketWorkflow({
      escalation: createServiceRequestEscalation(),
      assistantData: createServiceRequestApprovalAssistantData({
        service_request: {
          request_category: "software_installation",
          summary: "Install software after catalog or license approval.",
          approval_requirements: ["Catalog or license approval before IT installs"],
          sufficient_knowledge_found: true,
        },
      }),
    }),
    "manager_approval_service_request"
  );
});

test("getTicketStatus refreshes status and displays Approved – Awaiting IT Action without claiming resolved", async () => {
  const originalFetch = globalThis.fetch;
  let capturedUrl = null;

  globalThis.fetch = async (url, options) => {
    capturedUrl = { url, method: options.method };
    return new Response(
      JSON.stringify({
        ticket_reference: "ESC-000042",
        status: "approved",
        priority: "P4",
        escalation_reason: "Routine IT service request requiring details collection and approval.",
        structured_summary: "Provision replacement corporate laptop for employee",
        created_at: "2026-12-08T10:00:00Z",
        latest_approval: {
          id: 7,
          manager_email: "manager@company.com",
          decision: "approved",
          manager_comment: "Approved for immediate IT fulfillment.",
          email_status: "sent",
          email_error: null,
          sent_at: "2026-12-08T10:15:00Z",
          decided_at: "2026-12-08T10:30:00Z",
          created_at: "2026-12-08T10:15:00Z",
          approval_token: "secret-approval-token",
        },
      }),
      { status: 200, headers: { "Content-Type": "application/json" } }
    );
  };

  try {
    const refreshed = await chatService.getTicketStatus("ESC-000042");

    assert.equal(capturedUrl.url, "/api/tickets/ESC-000042");
    assert.equal(capturedUrl.method, "GET");
    assert.equal(refreshed.status, "approved");
    assert.equal(refreshed.latest_notification, null);
    assert.equal("approval_token" in refreshed.latest_approval, false);

    const html = renderCard({
      messageId: "msg-1",
      escalation: createServiceRequestEscalation(),
      assistantData: createServiceRequestApprovalAssistantData(),
      approvalState: {
        status: "synced",
        ticketStatus: refreshed.status,
        latestApproval: refreshed.latest_approval,
        latestNotification: refreshed.latest_notification,
      },
      onRequestTicketApproval: () => {},
      onRefreshTicketStatus: () => {},
    });

    assert.match(html, /Approved – Awaiting IT Action/);
    assert.match(html, /awaiting IT Support fulfillment/);
    assert.match(html, /manager@company\.com/);
    assert.match(html, /Decision Time:/);
    assert.match(html, /Approved for immediate IT fulfillment\./);
    assert.equal(html.includes("Issue Resolved"), false);
    assert.equal(html.includes("Send for Manager Approval"), false);
    assert.equal(html.includes("secret-approval-token"), false);
    assertNoInternalLeaks(html);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("EscalationCard displays Rejected status, manager comment, and decision timestamp", () => {
  const html = renderCard({
    messageId: "msg-1",
    escalation: createServiceRequestEscalation(),
    assistantData: createServiceRequestApprovalAssistantData(),
    approvalState: {
      status: "synced",
      ticketStatus: "rejected",
      latestApproval: {
        id: 8,
        manager_email: "director@company.com",
        decision: "rejected",
        manager_comment: "Please defer hardware upgrade until Q2 budget cycle.",
        email_status: "sent",
        sent_at: "2026-12-08T10:15:00Z",
        decided_at: "2026-12-08T11:00:00Z",
      },
    },
    onRequestTicketApproval: () => {},
    onRefreshTicketStatus: () => {},
  });

  assert.match(html, />Rejected</);
  assert.match(html, /Rejected by Manager/);
  assert.match(html, /director@company\.com/);
  assert.match(html, /Decision Time:/);
  assert.match(
    html,
    /Please defer hardware upgrade until Q2 budget cycle\./
  );
  assert.equal(html.includes("Send for Manager Approval"), false);
  assertNoInternalLeaks(html);
});

test("handles email delivery failure cleanly and allows safe retry with Open status preserved", async () => {
  const originalFetch = globalThis.fetch;

  globalThis.fetch = async () =>
    new Response(
      JSON.stringify({
        detail: "SMTP delivery failed: connection timed out.",
      }),
      { status: 502, headers: { "Content-Type": "application/json" } }
    );

  try {
    await assert.rejects(
      () => chatService.requestTicketApproval("ESC-000042", "manager@company.com"),
      (err) => {
        assert.equal(err instanceof chatService.ChatServiceError, true);
        assert.equal(err.status, 502);
        assert.match(err.message, /SMTP delivery failed/);
        return true;
      }
    );

    const html = renderCard({
      messageId: "msg-1",
      escalation: createServiceRequestEscalation(),
      assistantData: createServiceRequestApprovalAssistantData(),
      approvalState: {
        status: "error",
        ticketStatus: "open",
        errorMessage: "SMTP delivery failed: connection timed out.",
      },
      onRequestTicketApproval: () => {},
      onRefreshTicketStatus: () => {},
    });

    assert.match(html, />Open</);
    assert.match(html, /SMTP delivery failed: connection timed out\./);
    assert.match(html, /Send for Manager Approval/);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("prevents duplicate requests by disabling actions while submitting or refreshing and hiding send for recommended_only", () => {
  const submittingHtml = renderCard({
    messageId: "msg-1",
    escalation: createServiceRequestEscalation(),
    assistantData: createServiceRequestApprovalAssistantData(),
    approvalState: { status: "submitting", ticketStatus: "open" },
    onRequestTicketApproval: () => {},
    onRefreshTicketStatus: () => {},
  });

  assert.match(submittingHtml, /Sending Approval Request\.\.\./);
  assert.match(submittingHtml, /<button[^>]*type="submit"[^>]*disabled=""/);
  assert.match(submittingHtml, /<button[^>]*class="refresh-status-btn"[^>]*disabled=""/);

  const recommendedOnlyHtml = renderCard({
    messageId: "msg-2",
    escalation: createServiceRequestEscalation({
      ticket: { ticket_status: "recommended_only", ticket_id: null },
    }),
    assistantData: createServiceRequestApprovalAssistantData(),
    approvalState: { status: "idle", ticketStatus: "open" },
    onRequestTicketApproval: () => {},
    onRefreshTicketStatus: () => {},
  });

  assert.equal(recommendedOnlyHtml.includes("Send for Manager Approval"), false);
  assert.equal(recommendedOnlyHtml.includes("Refresh Ticket Status"), false);
});

test("deriveTicketWorkflow keeps manager approval precedence over misclassified P3 follow-ups while protecting P1/P2/Wi-Fi technical routes", () => {
  // Exact ESC-000015 regression scenario: Turn 1 service_request requires manager approval, even if Turn 2 ticket returned P3/KB-ESCALATION-004
  const esc15Escalation = createTechnicalEscalation({
    priority: "P3",
    policy_reference: "KB-ESCALATION-004 (11_escalation_policies.pdf, Page 1)",
    support_package: {
      original_issue:
        "I need a new laptop for my project because my current laptop is not sufficient for my work.",
      source_agent: "feedback_agent",
      citations: [],
    },
    ticket: { ticket_status: "created", ticket_id: "ESC-000015", status: "open" },
  });
  const hardwareAssistantData = createServiceRequestApprovalAssistantData();

  assert.equal(
    deriveTicketWorkflow({
      escalation: esc15Escalation,
      assistantData: hardwareAssistantData,
      approvalState: { status: "idle", ticketStatus: "open" },
    }),
    "manager_approval_service_request"
  );

  const hardwareHtml = renderCard({
    messageId: "msg-esc-15",
    escalation: esc15Escalation,
    assistantData: hardwareAssistantData,
    approvalState: { status: "idle", ticketStatus: "open" },
    availableManagers: ["mgr1@company.com", "mgr2@company.com"],
    onRequestTicketApproval: () => {},
    onRefreshTicketStatus: () => {},
  });
  assert.match(hardwareHtml, /Select Manager for Approval/);
  assert.match(hardwareHtml, /Send for Manager Approval/);
  assert.equal(hardwareHtml.includes("Escalated to IT Support Team"), false);

  // Software installation WITH manager approval -> manager approval controls
  const swApprovalData = createServiceRequestApprovalAssistantData({
    service_request: {
      request_category: "software_installation",
      summary: "Software installation request requires manager approval.",
      approval_requirements: ["Manager approval required"],
      sufficient_knowledge_found: true,
    },
  });
  assert.equal(
    deriveTicketWorkflow({
      escalation: createServiceRequestEscalation(),
      assistantData: swApprovalData,
    }),
    "manager_approval_service_request"
  );

  // Genuine unresolved Wi-Fi issue -> technical_escalation (never manager approval)
  assert.equal(
    deriveTicketWorkflow({
      escalation: createTechnicalEscalation(),
      assistantData: {
        active_agent: "feedback_agent",
        classification: { intent: "technical_issue", category: "network", priority: "medium" },
        troubleshooting: { summary: "Wi-Fi steps." },
        service_request: null,
      },
    }),
    "technical_escalation"
  );

  // Critical P1 phishing incident -> ALWAYS technical_escalation even if service_request existed
  assert.equal(
    deriveTicketWorkflow({
      escalation: createTechnicalEscalation({
        priority: "P1",
        policy_reference: "KB-ESCALATION-001 (11_escalation_policies.pdf, Page 1)",
      }),
      assistantData: hardwareAssistantData,
    }),
    "technical_escalation"
  );
});

test("approved and rejected cards display only the deciding manager or fall back to Manager approval recorded when multiple recipients lack decider identity", () => {
  const srData = createServiceRequestApprovalAssistantData();
  const esc = createServiceRequestEscalation();

  // 1. Multi-recipient approval without decided_by_email: must NOT print all configured MANAGER_EMAILS
  const multiWithoutDeciderHtml = renderCard({
    messageId: "msg-multi-fallback",
    escalation: esc,
    assistantData: srData,
    approvalState: {
      status: "synced",
      ticketStatus: "approved",
      latestApproval: {
        id: 12,
        manager_email: "mgr1@company.com, mgr2@company.com",
        decision: "approved",
        manager_comment: "Looks good to proceed.",
        email_status: "sent",
        decided_at: "2026-12-08T13:40:00Z",
      },
    },
    onRequestTicketApproval: () => {},
    onRefreshTicketStatus: () => {},
  });

  assert.match(multiWithoutDeciderHtml, /Approved – Awaiting IT Action/);
  assert.match(multiWithoutDeciderHtml, /Manager approval recorded/);
  assert.match(multiWithoutDeciderHtml, /Decision Time:/);
  assert.match(multiWithoutDeciderHtml, /Looks good to proceed\./);
  assert.equal(multiWithoutDeciderHtml.includes("mgr1@company.com"), false);
  assert.equal(multiWithoutDeciderHtml.includes("mgr2@company.com"), false);

  // 2. Multi-recipient approval WITH explicit decided_by_email: displays only the deciding manager
  const multiWithDeciderHtml = renderCard({
    messageId: "msg-multi-decider",
    escalation: esc,
    assistantData: srData,
    approvalState: {
      status: "synced",
      ticketStatus: "approved",
      latestApproval: {
        id: 13,
        manager_email: "mgr1@company.com, mgr2@company.com",
        decided_by_email: "mgr2@company.com",
        decision: "approved",
        manager_comment: "Approved by second manager.",
        email_status: "sent",
        decided_at: "2026-12-08T13:41:00Z",
      },
    },
    onRequestTicketApproval: () => {},
    onRefreshTicketStatus: () => {},
  });

  assert.match(multiWithDeciderHtml, /<strong>Manager:<\/strong> mgr2@company\.com/);
  assert.equal(multiWithDeciderHtml.includes("mgr1@company.com"), false);
});

test("software installation, license purchase, already-approved software, and malfunction workflows route accurately", () => {
  // 1. New software installation requiring business authorization -> manager approval controls
  const newSoftwareInstallData = createServiceRequestApprovalAssistantData({
    service_request: {
      query: "I need a new software installation for Tableau Desktop",
      request_category: "software_installation",
      summary: "New software installation request for Tableau Desktop requiring authorization.",
      required_information: ["Business purpose", "Device ID"],
      approval_requirements: ["Catalog or license approval before IT installs"],
      next_steps: ["Obtain authorization before IT installs."],
      sufficient_knowledge_found: true,
    },
  });
  assert.equal(
    deriveTicketWorkflow({
      escalation: createServiceRequestEscalation(),
      assistantData: newSoftwareInstallData,
    }),
    "manager_approval_service_request"
  );

  // 2. New software/license purchase follow-up without service_request payload -> manager approval controls
  const licensePurchaseEscalation = createServiceRequestEscalation({
    structured_summary: "Employee requests to purchase a new software license for Figma Pro.",
    escalation_reason:
      "New software or license request requiring business authorization and manager approval before IT fulfillment.",
    support_package: {
      source_agent: "feedback_agent",
      original_issue: "I want to purchase a new Slack Pro license for my team",
      unresolved_symptoms: null,
    },
  });
  assert.equal(
    deriveTicketWorkflow({
      escalation: licensePurchaseEscalation,
      assistantData: { active_agent: "feedback_agent", service_request: null },
    }),
    "manager_approval_service_request"
  );

  // 3. Universal rule: software installation with catalog/license-owner wording STILL routes to manager approval
  const licenseOwnerData = createServiceRequestApprovalAssistantData({
    service_request: {
      query: "Need standard software installation for Git",
      request_category: "software_installation",
      summary: "Software installation request requiring manager approval before IT installs.",
      required_information: ["Device ID"],
      approval_requirements: ["License-owner approval required before IT installs"],
      next_steps: ["Confirm license availability."],
      sufficient_knowledge_found: true,
    },
  });
  assert.equal(
    deriveTicketWorkflow({
      escalation: createServiceRequestEscalation(),
      assistantData: licenseOwnerData,
    }),
    "manager_approval_service_request"
  );

  // 4. Already-approved software installation -> IT team directly (no manager controls, displays IT notification)
  const alreadyApprovedData = createServiceRequestApprovalAssistantData({
    service_request: {
      query: "Please install already-approved software Zoom Workplace on my laptop",
      request_category: "software_installation",
      summary: "Already-approved software installation routed to IT team directly.",
      required_information: ["Device ID"],
      approval_requirements: ["Already approved in catalog; route directly to IT"],
      next_steps: ["IT installs Zoom Workplace."],
      sufficient_knowledge_found: true,
    },
  });
  assert.equal(
    deriveTicketWorkflow({
      escalation: createServiceRequestEscalation(),
      assistantData: alreadyApprovedData,
    }),
    "standard_service_request"
  );
  const alreadyApprovedHtml = renderCard({
    messageId: "msg-sw-already-approved",
    escalation: createServiceRequestEscalation(),
    assistantData: alreadyApprovedData,
    approvalState: {
      status: "idle",
      ticketStatus: "open",
      latestNotification: {
        email_status: "sent",
        sent_at: "2026-12-08T14:00:00Z",
      },
    },
    onRequestTicketApproval: () => {},
    onRefreshTicketStatus: () => {},
  });
  assert.match(alreadyApprovedHtml, /Notification Sent – Awaiting IT Action/);
  assert.match(alreadyApprovedHtml, /Submitted to IT Service Desk/);
  assert.match(alreadyApprovedHtml, /routed directly to the IT support team for fulfillment/);
  assert.equal(alreadyApprovedHtml.includes("Send for Manager Approval"), false);

  // 5. Software malfunction / crashing -> technical escalation
  assert.equal(
    deriveTicketWorkflow({
      escalation: createTechnicalEscalation({
        structured_summary: "Slack software keeps crashing with error code on startup.",
        support_package: {
          source_agent: "troubleshooting_agent",
          original_issue: "Slack desktop software crashes every time I open it",
          unresolved_symptoms: "Immediate crash on startup",
        },
      }),
      assistantData: {
        active_agent: "escalation_agent",
        classification: { intent: "technical_issue" },
        troubleshooting: { steps: ["Restarted app", "Cleared cache", "Reinstalled"] },
      },
    }),
    "technical_escalation"
  );
});

test("Adobe Photoshop installation request with insufficient KB and natural phrasing renders manager approval controls", () => {
  const adobeQuery =
    "I need Adobe Photoshop installed on my laptop for my project work. It is not currently installed.";

  // 1. Live ESC-000024 scenario: ServiceRequestAgent returned unsupported_request + sufficient_knowledge_found=false + []
  const adobeInsufficientSr = {
    active_agent: "service_request_agent",
    classification: {
      intent: "service_request",
      category: "software",
      priority: "medium",
      next_agent: "service_request_agent",
    },
    service_request: {
      query: adobeQuery,
      request_category: "unsupported_request",
      summary: "Retrieved documentation did not cover software installation.",
      required_information: [],
      approval_requirements: [],
      next_steps: [],
      sufficient_knowledge_found: false,
      escalation_recommended: true,
    },
    troubleshooting: null,
  };
  const adobeEsc = createServiceRequestEscalation({
    ticket: { ticket_status: "created", ticket_id: "ESC-000024", status: "open" },
    escalation_reason: "Routine IT service request requiring details collection and approval.",
    structured_summary:
      "The user requires Adobe Photoshop installed on their laptop for project work, as the software is currently missing.",
    support_package: {
      source_agent: "service_request_agent",
      original_issue: adobeQuery,
      unresolved_symptoms: null,
    },
  });

  assert.equal(
    deriveTicketWorkflow({ escalation: adobeEsc, assistantData: adobeInsufficientSr }),
    "manager_approval_service_request"
  );

  const openHtml = renderCard({
    messageId: "msg-adobe-open",
    escalation: adobeEsc,
    assistantData: adobeInsufficientSr,
    approvalState: { status: "idle", ticketStatus: "open" },
    availableManagers: ["mgr1@company.com", "mgr2@company.com"],
    onRequestTicketApproval: () => {},
    onRefreshTicketStatus: () => {},
  });
  assert.match(openHtml, /Select Manager for Approval/);
  assert.match(openHtml, /<option value="mgr1@company\.com">mgr1@company\.com<\/option>/);
  assert.match(openHtml, /Send for Manager Approval/);
  assert.equal(openHtml.includes("Submitted to IT Service Desk"), false);
  assert.equal(openHtml.includes("does not require manager approval"), false);

  // Aligned Pending Manager Approval state returned right after backend post-commit auto-send
  const autoPendingHtml = renderCard({
    messageId: "msg-adobe-auto-pending",
    escalation: createServiceRequestEscalation({
      ticket: { ticket_status: "created", ticket_id: "ESC-000024", status: "pending_approval" },
    }),
    assistantData: adobeInsufficientSr,
    approvalState: { status: "idle", ticketStatus: "pending_approval" },
    onRequestTicketApproval: () => {},
    onRefreshTicketStatus: () => {},
  });
  assert.match(autoPendingHtml, /Pending Manager Approval/);
  assert.equal(autoPendingHtml.includes("Submitted to IT Service Desk"), false);
  assert.equal(autoPendingHtml.includes("Send for Manager Approval"), false);

  // Ambiguous Microsoft Account query stays clarification-only when escalation is null,
  // and even if metadata carried it as service_request without install details, does not auto-trigger manager controls
  assert.equal(
    deriveTicketWorkflow({
      escalation: createServiceRequestEscalation({
        structured_summary: "Employee asked to install microsoft account.",
        support_package: {
          source_agent: "service_request_agent",
          original_issue: "I want to install microsoft account",
          unresolved_symptoms: null,
        },
      }),
      assistantData: {
        active_agent: "service_request_agent",
        classification: { intent: "service_request" },
        service_request: {
          query: "I want to install microsoft account",
          request_category: "unsupported_request",
          approval_requirements: [],
          sufficient_knowledge_found: false,
        },
      },
    }),
    "standard_service_request"
  );

  // 2. Same Adobe Photoshop query in a follow-up card without service_request object
  assert.equal(
    deriveTicketWorkflow({
      escalation: adobeEsc,
      assistantData: { active_agent: "feedback_agent", service_request: null },
    }),
    "manager_approval_service_request"
  );

  // 3. Natural phrasing "Install Photoshop on my laptop"
  assert.equal(
    deriveTicketWorkflow({
      escalation: createServiceRequestEscalation({
        support_package: {
          source_agent: "service_request_agent",
          original_issue: "Install Photoshop on my laptop",
          unresolved_symptoms: null,
        },
      }),
      assistantData: {
        active_agent: "service_request_agent",
        classification: { intent: "service_request" },
        service_request: {
          query: "Install Photoshop on my laptop",
          request_category: "unsupported_request",
          approval_requirements: [],
          sufficient_knowledge_found: false,
        },
      },
    }),
    "manager_approval_service_request"
  );

  // 4. Genuine installation, activation, and login failures stay technical_escalation
  for (const failureQuery of [
    "Cannot install Adobe Photoshop on my laptop; installation fails with error code 1603",
    "ZyxelFlow Pro shows an activation error after install",
    "KestrelNote login problem: cannot sign in with work account",
  ]) {
    assert.equal(
      deriveTicketWorkflow({
        escalation: createServiceRequestEscalation({
          support_package: {
            source_agent: "service_request_agent",
            original_issue: failureQuery,
            unresolved_symptoms: "Software problem",
          },
        }),
        assistantData: {
          active_agent: "service_request_agent",
          classification: { intent: "service_request" },
          service_request: {
            query: failureQuery,
            request_category: "unsupported_request",
            approval_requirements: [],
            sufficient_knowledge_found: false,
          },
        },
      }),
      "technical_escalation",
      failureQuery
    );
  }

  // 5. Arbitrary/unknown software names and concrete reinstall requests route to manager approval
  for (const installQuery of [
    "I need ZyxelFlow Pro installed on my computer for project modeling",
    "Install ChronoForge 4.2 on my laptop",
    "Please reinstall KestrelNote on my workstation",
  ]) {
    assert.equal(
      deriveTicketWorkflow({
        escalation: createServiceRequestEscalation({
          support_package: {
            source_agent: "service_request_agent",
            original_issue: installQuery,
            unresolved_symptoms: null,
          },
        }),
        assistantData: {
          active_agent: "service_request_agent",
          classification: { intent: "service_request" },
          service_request: {
            query: installQuery,
            request_category: "unsupported_request",
            approval_requirements: [],
            sufficient_knowledge_found: false,
          },
        },
      }),
      "manager_approval_service_request",
      installQuery
    );
  }
});
