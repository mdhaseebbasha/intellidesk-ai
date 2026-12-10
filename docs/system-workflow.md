# System Workflow

This document details the runtime execution flow of **IntelliDesk AI** across LangGraph orchestration, escalation policy evaluation, IT notifications, and manager email approvals.

## 1. LangGraph Orchestration (`HelpDeskOrchestrator`)

Implemented in [`backend/app/orchestration/helpdesk_graph.py`](../backend/app/orchestration/helpdesk_graph.py) using `StateGraph(HelpDeskState)` (`backend/app/orchestration/state.py`):

```mermaid
stateDiagram-v2
    [*] --> resolve_context
    resolve_context --> [*] : error
    resolve_context --> feedback : feedback_input present
    resolve_context --> escalate : user_requested_human OR is_critical_p1_incident
    resolve_context --> classify : standard query

    classify --> [*] : error
    classify --> retrieve

    retrieve --> [*] : error
    retrieve --> persist_turn : out_of_scope OR clarification_needed
    retrieve --> escalate : insufficient knowledge
    retrieve --> troubleshoot : intent == technical_issue
    retrieve --> service_request : intent == service_request
    retrieve --> persist_turn : intent == other AND sufficient KB

    troubleshoot --> [*] : error
    troubleshoot --> escalate : escalation_recommended
    troubleshoot --> persist_turn : no escalation

    service_request --> [*] : error
    service_request --> escalate : escalation_recommended
    service_request --> persist_turn : no escalation

    feedback --> [*] : error
    feedback --> escalate : escalation_needed OR user_requested_human
    feedback --> persist_turn : resolved

    escalate --> [*] : error
    escalate --> persist_turn
    persist_turn --> [*]
```

### Node-by-Node Behavior

1. **`resolve_context_node`**:
   - Validates `conversation_id` and `employee_id` against SQLite if provided.
   - Auto-creates a `Conversation` when `employee_id` is supplied without `conversation_id`.
   - Resolves `effective_issue` from `query`, or falls back to the latest `employee` `Message` in the conversation (for feedback/escalation follow-ups).
   - **Critical P1 Fast-Path:** `route_after_context` checks `user_requested_human` or `is_critical_p1_incident(effective_issue)` (physical safety hazards, security incidents such as phishing/malware/lost laptops, or critical widespread outages) and routes directly to `escalate`, skipping self-service retry loops.
2. **`classify_node`**:
   - Calls `ClassificationAgent.classify()` to produce `intent`, `category`, `priority`, `next_agent`, and `reason`.
3. **`retrieve_node`**:
   - Calls `RetrievalAgent.retrieve()`. Only synthesizes an LLM answer directly (`generate_answer=True`) when `intent == "other"`.
   - Checks three fail-safe guards before downstream routing:
     - **Ambiguous software/account query** (`is_ambiguous_software_account_query`): asks the employee to clarify account access vs. software installation without creating a ticket.
     - **Incomplete software install query** (`is_incomplete_software_install_query`): asks for the missing software name, target device, and business purpose before creating a ticket.
     - **Out-of-scope non-IT guard** (`is_out_of_scope_non_it_query`): returns a polite greeting or out-of-scope response when knowledge is insufficient and no IT indicators apply.
4. **`troubleshoot_node`**:
   - Calls `TroubleshootingAgent.generate_troubleshooting_guide()`, formatting summary, safety warnings, numbered steps, verification, and escalation guidance.
5. **`service_request_node`**:
   - Calls `ServiceRequestAgent.process_service_request()` and applies `_align_software_service_request()` so new software installation/purchase requests consistently specify manager-approval requirements while already-approved software requests route directly to IT support.
6. **`feedback_node`**:
   - Calls `FeedbackAgent.submit_feedback(..., commit=False)` to stage the `Feedback` record. Flags escalation when `resolution_status == "unresolved"` or (`resolution_status == "partially_resolved"` and `rating <= 2`).
7. **`escalate_node`**:
   - Calls `EscalationAgent.evaluate_and_escalate(..., commit=False)` to assign policy-based priority, build `EscalationSupportPackage`, and stage an `EscalationTicket` (`ESC-000001`, etc.) if `escalation_recommended and create_ticket`.
8. **`persist_turn_node`**:
   - Persists `employee` and `assistant` `Message` rows when a conversation exists and commits the transaction atomically (or rolls back on error).

---

## 2. Deterministic Escalation Priority Rules

Evaluated in `EscalationAgent` (`_evaluate_escalation_policy`) grounded in `backend/data/knowledge_base/11_escalation_policies.pdf`:

| Priority | Policy Reference | Trigger Condition |
|---|---|---|
| **P1** | `KB-ESCALATION-008` | Physical safety hazards (smoke, fire, sparks, burning smell, electrical hazard, swollen/bulging battery). |
| **P1** | `KB-ESCALATION-001` | Security incidents (phishing, malware, ransomware, breach, data disclosure, lost/stolen laptop, unexpected MFA/unauthorized access). |
| **P1** | `KB-ESCALATION-002` | Widespread scope affecting multiple users/teams **and** critical outage (`critical`, `outage`, `completely down`, `system down`, `service down`). |
| **P2** | `KB-ESCALATION-002` | Non-critical widespread issue affecting multiple users/teams. |
| **P2** | `KB-ESCALATION-003` | Single-user issue blocking essential work with no workaround (e.g., BitLocker lockout, blue screen, won't boot). |
| **P4** | `KB-ESCALATION-005` | Routine IT service requests (software installation/license, new laptop/hardware request, VPN/shared folder/printer access, onboarding/offboarding). |
| **P3** | `KB-ESCALATION-004` | Routine technical issues remaining unresolved after troubleshooting attempts (`failed_attempts >= 3`, `>= 3` attempted steps + unresolved/feedback, or `troubleshooting_agent` unresolved). |
| **None** | `KB-ESCALATION-007` | Explicit user request for human technician when no P1–P4 rule matched above. |
| **None** | `KB-ESCALATION-006` | Insufficient KB documentation for an in-scope IT issue. |

---

## 3. Post-Commit Notifications & Manager Approval Lifecycle

```mermaid
sequenceDiagram
    participant Emp as Employee UI
    participant API as FastAPI (/api/assistant, /api/tickets, /api/approvals)
    participant DB as SQLite
    participant SMTP as SMTP Server
    participant Mgr as Manager
    participant IT as IT Support Team

    Emp->>API: POST /api/assistant
    API->>DB: Commit Conversation & EscalationTicket (status="open")
    alt P1/P2/P3 Technical or Already-Approved Software
        API->>SMTP: Send IT Alert (TicketNotification: it_escalation)
        SMTP-->>IT: Technical / Urgent Incident Email
    else Service Request Requiring Manager Approval
        API-->>Emp: Ticket created (status="open") + available_managers
        Emp->>API: POST /api/tickets/{ref}/request-approval {manager_email}
        API->>DB: Create TicketApproval (token, decision="pending")
        API->>SMTP: Send HMAC-signed Approve/Reject links
        API->>DB: Update ticket.status = "pending_approval"
        SMTP-->>Mgr: Approval Request Email
        Mgr->>API: GET /api/approvals/{token}?choice=...&m=...&sig=...
        API-->>Mgr: HTML Confirmation Form (no state change on GET)
        Mgr->>API: POST /api/approvals/{token}/decision
        API->>DB: Atomic update (decision="approved"/"rejected", ticket.status=decision)
        opt decision == "approved"
            API->>SMTP: Send IT Fulfillment Email (it_fulfillment)
            SMTP-->>IT: Approved – Awaiting IT Action Email
        end
        Emp->>API: GET /api/tickets/{ref} (Refresh Ticket Status)
        API-->>Emp: Updated status + manager decision & comment
    end
```
