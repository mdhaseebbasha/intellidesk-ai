import { useCallback, useEffect, useRef, useState } from "react";
import { Menu, ShieldCheck, X } from "lucide-react";
import { Analytics } from "@vercel/analytics/react";
import ChatInput from "./components/ChatInput";
import CompanyPortal from "./components/CompanyPortal";
import FloatingLauncher from "./components/FloatingLauncher";
import LiquidGlassModal from "./components/LiquidGlassModal";
import MessageList from "./components/MessageList";
import Sidebar from "./components/Sidebar";
import WelcomeScreen from "./components/WelcomeScreen";
import { RECENT_CONVERSATIONS, SUGGESTED_QUERIES } from "./constants/chatData";
import {
  getAvailableManagers,
  getTicketStatus,
  requestTicketApproval,
  sendAssistantRequest,
} from "./services/chatService";
import "./App.css";
import "./styles/portalGlass.css";

function formatCurrentTime() {
  return new Date().toLocaleTimeString([], {
    hour: "2-digit",
    minute: "2-digit",
  });
}

function createMessageId(prefix) {
  return `${prefix}-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
}

function extractAttemptedSteps(assistantData) {
  if (!assistantData) {
    return [];
  }
  if (Array.isArray(assistantData.troubleshooting?.steps)) {
    return assistantData.troubleshooting.steps;
  }
  return [];
}

function extractFollowUpContext(assistantData) {
  if (!assistantData) {
    return {
      classification_intent: null,
      service_request_category: null,
      approval_requirements: [],
    };
  }
  const sr = assistantData.service_request;
  return {
    classification_intent: assistantData.classification?.intent || null,
    service_request_category: sr?.request_category || null,
    approval_requirements: Array.isArray(sr?.approval_requirements)
      ? sr.approval_requirements
      : [],
  };
}

function requiresManagerApprovalContext(assistantData) {
  const sr = assistantData?.service_request;
  if (!sr) {
    return false;
  }
  const reqs = Array.isArray(sr.approval_requirements)
    ? sr.approval_requirements.filter((item) => typeof item === "string" && item.trim())
    : [];
  const reqsJoined = reqs.join(" ");
  const queryText = (sr.query || "").trim();
  const combined = `${reqsJoined} ${queryText} ${sr.summary || ""}`.trim();
  const categoryNorm = (sr.request_category || "").trim().toLowerCase();

  if (
    /\b(?:crash|crashes|crashed|crashing|freeze|freezes|froze|frozen|freezing|malfunction|malfunctioning|error\s+code|errors?|error\s+message|not\s+working|doesn't\s+work|does\s+not\s+work|stopped\s+working|won't\s+run|will\s+not\s+run|not\s+syncing|not\s+opening|won't\s+open|will\s+not\s+open|not\s+launching|won't\s+launch|cannot\s+install|can't\s+install|unable\s+to\s+install|fail(?:ed|s|ing)?\s+to\s+install|failed\s+installation|installation\s+fail(?:ed|s|ing|ure)?|install(?:er)?\s+fail(?:ed|s|ing|ure)?|install(?:ation)?\s+error|reinstall(?:ation)?\s+fail(?:ed|s|ing|ure)?|activation\s+fail(?:ed|s|ing|ure)?|activation\s+error|license\s+error|login\s+(?:error|issue|problem|fail(?:ed|s|ing|ure)?)|cannot\s+(?:log\s*in|sign\s*in)|can't\s+(?:log\s*in|sign\s*in)|unable\s+to\s+(?:log\s*in|sign\s*in)|unresponsive|corrupt|corrupted)\b/i.test(
      queryText
    )
  ) {
    return false;
  }

  if (
    /\b(?:no\s+manager\s+approval(?:\s+(?:is\s+)?(?:needed|required))?|without\s+manager\s+approval|does\s+not\s+require\s+manager\s+approval|manager\s+approval\s+(?:is\s+)?not\s+required)\b/i.test(
      combined
    ) ||
    /\b(?:already[- ]approved|pre[- ]approved|catalog[- ]approved|already\s+authorized|already\s+has\s+(?:manager|license[- ]owner|catalog)\s+approval)\b/i.test(
      combined
    )
  ) {
    return false;
  }
  if (
    reqs.some((item) =>
      /\b(?:line\s+)?manager(?:'s)?\s+approval\b|\bapproval\s+(?:from|by)\s+(?:your\s+|the\s+)?manager\b|\bmanager\b.*\bapprov|\b(?:business|management|budget)\s+authorization\b/i.test(
        item
      )
    )
  ) {
    return true;
  }
  const isSoftwareInstallOrPurchase =
    categoryNorm === "software_installation" ||
    categoryNorm === "software_license" ||
    /\b(?:(?:software|application|app|program|tool)\s+(?:installation|install|license|purchase|procurement|request)|(?:new|another)\s+(?:software|application|app|program|tool|license)|(?:need|want|would\s+like|require|request(?:ing)?)\s+(?:a\s+|an\s+|new\s+|to\s+install\s+|to\s+reinstall\s+|to\s+re-install\s+)?(?:software|application|app|program|tool|license)|(?:install|reinstall|re-?install)\s+(?!my\s+(?:laptop|printer|monitor|hardware|device)\b)[a-z0-9._+-]+|(?:need|want|would\s+like|require|request(?:ing)?|get|have)\s+(?!already[- ]approved\b|pre[- ]approved\b)(?!my\s+(?:laptop|printer|monitor|hardware|device)\b)[a-z0-9][a-z0-9.+-]*(?:\s+[a-z0-9.+-]+){0,4}\s+(?:installed|reinstalled|re-?installed)|not\s+(?:currently\s+|yet\s+)?installed|(?:purchase|buy|procure)\s+(?:a\s+|an\s+|new\s+)?(?:software|application|app|program|tool|license))\b/i.test(
      combined
    );
  if (isSoftwareInstallOrPurchase) {
    return true;
  }
  if (
    /\b(?:catalog(?:\s+or\s+license)?\s+approval|in\s+(?:the\s+)?approved\s+catalog|approved\s+software\s+catalog|license[- ]owner\s+approval|approval\s+(?:from|by)\s+(?:the\s+)?license\s+owner|license\s+owner|local\s+team\s+approval|location\s+verification|folder\s+owner\s+approval)\b/i.test(
      reqsJoined
    )
  ) {
    return false;
  }
  if (!sr.sufficient_knowledge_found) {
    return /\b(?:line\s+)?manager(?:'s)?\s+approval\b|\bapproval\s+(?:from|by)\s+(?:your\s+|the\s+)?manager\b|\bmanager\b.*\bapprov|\b(?:business|management|budget)\s+authorization\b|\b(?:new laptop|laptop request|hardware request|vpn access request|request vpn access|vpn access)\b/i.test(
      combined
    );
  }
  return false;
}

function App() {
  const [messages, setMessages] = useState([]);
  const [draftInput, setDraftInput] = useState("");
  const [activeConversationId, setActiveConversationId] = useState(null);
  const [backendConversationId, setBackendConversationId] = useState(null);
  const [isSidebarOpen, setIsSidebarOpen] = useState(false);
  const [isAssistantOpen, setIsAssistantOpen] = useState(false);
  const [isLoading, setIsLoading] = useState(false);
  const [isInputDisabled] = useState(false);
  const [availableManagers, setAvailableManagers] = useState([]);

  const inputRef = useRef(null);
  const launcherButtonRef = useRef(null);
  const chatScrollAreaRef = useRef(null);
  const messagesEndRef = useRef(null);
  const isSubmittingRef = useRef(false);
  const abortControllerRef = useRef(null);
  const followUpAbortControllersRef = useRef(new Set());
  const activeFollowUpIdsRef = useRef(new Set());
  const activeApprovalIdsRef = useRef(new Set());
  const activeRefreshIdsRef = useRef(new Set());

  useEffect(() => {
    const scrollArea = chatScrollAreaRef.current;
    if (!scrollArea) {
      return;
    }
    scrollArea.scrollTo({
      top: scrollArea.scrollHeight,
      behavior: "smooth",
    });
  }, [messages, isLoading]);

  useEffect(() => {
    const controller = new AbortController();
    getAvailableManagers({ signal: controller.signal })
      .then((managers) => {
        if (!controller.signal.aborted) {
          setAvailableManagers(managers);
        }
      })
      .catch(() => {
        // Non-fatal: fallback to ticket status available_managers if needed.
      });
    return () => {
      controller.abort();
      abortControllerRef.current?.abort();
      followUpAbortControllersRef.current.forEach((ctrl) => ctrl.abort());
      followUpAbortControllersRef.current.clear();
    };
  }, []);

  const cancelInFlightRequest = () => {
    if (abortControllerRef.current) {
      abortControllerRef.current.abort();
      abortControllerRef.current = null;
    }
    followUpAbortControllersRef.current.forEach((ctrl) => ctrl.abort());
    followUpAbortControllersRef.current.clear();
    activeFollowUpIdsRef.current.clear();
    activeApprovalIdsRef.current.clear();
    activeRefreshIdsRef.current.clear();
    isSubmittingRef.current = false;
    setIsLoading(false);
  };

  const handleOpenAssistant = useCallback(() => {
    setIsAssistantOpen(true);
    setTimeout(() => {
      inputRef.current?.focus?.({ preventScroll: true });
    }, 240);
  }, []);

  const handleCloseAssistant = useCallback(() => {
    setIsSidebarOpen(false);
    setIsAssistantOpen(false);
  }, []);

  const handleNewChat = () => {
    cancelInFlightRequest();
    setActiveConversationId(null);
    setBackendConversationId(null);
    setMessages([]);
    setDraftInput("");
    setIsSidebarOpen(false);
    requestAnimationFrame(() => inputRef.current?.focus?.({ preventScroll: true }));
  };

  const handleSelectConversation = (conversationId) => {
    cancelInFlightRequest();
    const selected = RECENT_CONVERSATIONS.find((item) => item.id === conversationId);
    setActiveConversationId(conversationId);
    setBackendConversationId(null);
    setIsSidebarOpen(false);
    if (selected) {
      setMessages([
        {
          id: createMessageId(`notice-${conversationId}`),
          role: "notice",
          content: `Selected "${selected.title}" (UI preview only — saved conversation history will load in a future stage).`,
        },
      ]);
    }
  };

  const handleSelectSuggestedQuery = (query) => {
    setDraftInput(query);
    requestAnimationFrame(() => inputRef.current?.focus?.({ preventScroll: true }));
  };

  const handleSendMessage = async () => {
    const trimmed = draftInput.trim();
    if (!trimmed || isSubmittingRef.current || isLoading || isInputDisabled) {
      return;
    }

    isSubmittingRef.current = true;
    const controller = new AbortController();
    abortControllerRef.current = controller;

    const userMessage = {
      id: createMessageId("user"),
      role: "user",
      content: trimmed,
      timestamp: formatCurrentTime(),
    };

    setMessages((prev) => [...prev, userMessage]);
    setDraftInput("");
    setIsLoading(true);

    try {
      const assistantData = await sendAssistantRequest(
        {
          query: trimmed,
          conversation_id: backendConversationId,
          create_ticket: true,
        },
        {
          signal: controller.signal,
        }
      );

      if (controller.signal.aborted) {
        return;
      }

      if (assistantData.conversation_id !== null) {
        setBackendConversationId(assistantData.conversation_id);
      }

      let initialApprovalState = {
        status: "idle",
        ticketStatus: assistantData.escalation?.ticket?.status || "open",
        latestNotification:
          assistantData.escalation?.ticket?.latest_notification ||
          assistantData.escalation?.latest_notification ||
          null,
      };

      const createdTicketId =
        assistantData.escalation?.ticket?.ticket_status === "created"
          ? assistantData.escalation?.ticket?.ticket_id
          : null;
      if (
        createdTicketId &&
        (requiresManagerApprovalContext(assistantData) ||
          assistantData.classification?.intent === "service_request" ||
          Boolean(assistantData.service_request))
      ) {
        try {
          const syncedStatus = await getTicketStatus(createdTicketId, {
            signal: controller.signal,
          });
          if (!controller.signal.aborted) {
            if (Array.isArray(syncedStatus.available_managers) && syncedStatus.available_managers.length > 0) {
              setAvailableManagers(syncedStatus.available_managers);
            }
            initialApprovalState = {
              status: syncedStatus.status !== "open" ? "synced" : "idle",
              ticketStatus: syncedStatus.status || initialApprovalState.ticketStatus,
              latestApproval: syncedStatus.latest_approval || null,
              latestNotification: syncedStatus.latest_notification || null,
              availableManagers: syncedStatus.available_managers || [],
            };
          }
        } catch {
          // Keep pre-sync ticket state cleanly if status lookup fails.
        }
      }

      const assistantMessage = {
        id: createMessageId("assistant"),
        role: "assistant",
        timestamp: formatCurrentTime(),
        originalQuery: trimmed,
        assistantData,
        feedbackState: { status: "idle" },
        escalationState: { status: "idle" },
        approvalState: initialApprovalState,
      };

      setMessages((prev) => [...prev, assistantMessage]);
    } catch (error) {
      if (error?.name === "AbortError") {
        return;
      }

      const errorMessage = {
        id: createMessageId("error"),
        role: "error",
        title: "Unable to process request",
        content:
          error?.message ||
          "Unable to reach the IntelliDesk AI assistant right now. Please try again.",
      };

      setMessages((prev) => [...prev, errorMessage]);
    } finally {
      if (abortControllerRef.current === controller) {
        abortControllerRef.current = null;
        isSubmittingRef.current = false;
        setIsLoading(false);
        requestAnimationFrame(() => inputRef.current?.focus?.({ preventScroll: true }));
      }
    }
  };

  const updateMessageById = (messageId, updater) => {
    setMessages((prev) =>
      prev.map((msg) => (msg.id === messageId ? updater(msg) : msg))
    );
  };

  const syncTicketApprovalAfterFollowUp = async (
    messageId,
    followUpResponse,
    baseAssistantData,
    signal
  ) => {
    const ticket = followUpResponse?.escalation?.ticket;
    const effectiveContextData = followUpResponse?.service_request
      ? followUpResponse
      : baseAssistantData;
    if (
      ticket?.ticket_status !== "created" ||
      !ticket?.ticket_id ||
      (!requiresManagerApprovalContext(effectiveContextData) &&
        effectiveContextData?.classification?.intent !== "service_request" &&
        !effectiveContextData?.service_request)
    ) {
      return;
    }
    try {
      const syncedStatus = await getTicketStatus(ticket.ticket_id, { signal });
      if (signal?.aborted) {
        return;
      }
      if (
        Array.isArray(syncedStatus.available_managers) &&
        syncedStatus.available_managers.length > 0
      ) {
        setAvailableManagers(syncedStatus.available_managers);
      }
      updateMessageById(messageId, (msg) => ({
        ...msg,
        approvalState: {
          ...(msg.approvalState || {}),
          status: syncedStatus.status !== "open" ? "synced" : "idle",
          ticketStatus: syncedStatus.status || msg.approvalState?.ticketStatus || "open",
          latestApproval: syncedStatus.latest_approval || null,
          latestNotification:
            syncedStatus.latest_notification ||
            msg.approvalState?.latestNotification ||
            null,
          availableManagers:
            syncedStatus.available_managers?.length > 0
              ? syncedStatus.available_managers
              : msg.approvalState?.availableManagers || [],
        },
      }));
    } catch {
      // Non-fatal: keep ticket UI usable if post-commit status refresh fails.
    }
  };

  const handleSubmitFeedback = async (messageId, feedbackPayload) => {
    if (activeFollowUpIdsRef.current.has(messageId)) {
      return;
    }

    const targetMessage = messages.find((msg) => msg.id === messageId);
    if (
      !targetMessage ||
      targetMessage.role !== "assistant" ||
      targetMessage.feedbackState?.status === "submitted" ||
      targetMessage.escalationState?.response?.escalation
    ) {
      return;
    }

    activeFollowUpIdsRef.current.add(messageId);
    const controller = new AbortController();
    followUpAbortControllersRef.current.add(controller);

    updateMessageById(messageId, (msg) => ({
      ...msg,
      feedbackState: { status: "submitting" },
    }));

    try {
      const followUpContext = extractFollowUpContext(targetMessage.assistantData);
      const response = await sendAssistantRequest(
        {
          query: targetMessage.originalQuery || null,
          conversation_id:
            targetMessage.assistantData?.conversation_id ?? backendConversationId,
          feedback: feedbackPayload,
          attempted_steps: extractAttemptedSteps(targetMessage.assistantData),
          create_ticket: true,
          ...followUpContext,
        },
        { signal: controller.signal }
      );

      if (controller.signal.aborted) {
        return;
      }

      if (response.conversation_id !== null) {
        setBackendConversationId(response.conversation_id);
      }

      updateMessageById(messageId, (msg) => ({
        ...msg,
        feedbackState: {
          status: "submitted",
          response,
        },
      }));

      await syncTicketApprovalAfterFollowUp(
        messageId,
        response,
        targetMessage.assistantData,
        controller.signal
      );
    } catch (error) {
      if (error?.name === "AbortError") {
        return;
      }

      updateMessageById(messageId, (msg) => ({
        ...msg,
        feedbackState: {
          status: "error",
          errorMessage:
            error?.message || "Unable to submit feedback right now. Please try again.",
        },
      }));
    } finally {
      followUpAbortControllersRef.current.delete(controller);
      activeFollowUpIdsRef.current.delete(messageId);
    }
  };

  const handleRequestEscalation = async (messageId) => {
    if (activeFollowUpIdsRef.current.has(messageId)) {
      return;
    }

    const targetMessage = messages.find((msg) => msg.id === messageId);
    if (
      !targetMessage ||
      targetMessage.role !== "assistant" ||
      targetMessage.assistantData?.escalation ||
      targetMessage.feedbackState?.response?.escalation ||
      targetMessage.escalationState?.status === "submitted"
    ) {
      return;
    }

    activeFollowUpIdsRef.current.add(messageId);
    const controller = new AbortController();
    followUpAbortControllersRef.current.add(controller);

    updateMessageById(messageId, (msg) => ({
      ...msg,
      escalationState: { status: "submitting" },
    }));

    try {
      const followUpContext = extractFollowUpContext(targetMessage.assistantData);
      const response = await sendAssistantRequest(
        {
          query: targetMessage.originalQuery || null,
          conversation_id:
            targetMessage.assistantData?.conversation_id ?? backendConversationId,
          user_requested_human: true,
          attempted_steps: extractAttemptedSteps(targetMessage.assistantData),
          create_ticket: true,
          ...followUpContext,
        },
        { signal: controller.signal }
      );

      if (controller.signal.aborted) {
        return;
      }

      if (response.conversation_id !== null) {
        setBackendConversationId(response.conversation_id);
      }

      updateMessageById(messageId, (msg) => ({
        ...msg,
        escalationState: {
          status: "submitted",
          response,
        },
      }));

      await syncTicketApprovalAfterFollowUp(
        messageId,
        response,
        targetMessage.assistantData,
        controller.signal
      );
    } catch (error) {
      if (error?.name === "AbortError") {
        return;
      }

      updateMessageById(messageId, (msg) => ({
        ...msg,
        escalationState: {
          status: "error",
          errorMessage:
            error?.message ||
            "Unable to request human escalation right now. Please try again.",
        },
      }));
    } finally {
      followUpAbortControllersRef.current.delete(controller);
      activeFollowUpIdsRef.current.delete(messageId);
    }
  };

  const handleRequestTicketApproval = async (
    messageId,
    ticketReference,
    managerEmail
  ) => {
    const trimmedEmail =
      typeof managerEmail === "string" ? managerEmail.trim() : "";

    if (!ticketReference) {
      updateMessageById(messageId, (msg) => ({
        ...msg,
        approvalState: {
          ...(msg.approvalState || {}),
          status: "error",
          ticketStatus: msg.approvalState?.ticketStatus || "open",
          errorMessage: "Ticket reference is missing.",
        },
      }));
      return;
    }

    if (!trimmedEmail) {
      updateMessageById(messageId, (msg) => ({
        ...msg,
        approvalState: {
          ...(msg.approvalState || {}),
          status: "error",
          ticketStatus: msg.approvalState?.ticketStatus || "open",
          errorMessage: "Please select a manager before sending for approval.",
        },
      }));
      return;
    }

    if (
      trimmedEmail.includes(",") ||
      trimmedEmail.includes(";") ||
      !/^[^\s@]+@[^\s@]+\.[^@\s]+$/.test(trimmedEmail)
    ) {
      updateMessageById(messageId, (msg) => ({
        ...msg,
        approvalState: {
          ...(msg.approvalState || {}),
          status: "error",
          ticketStatus: msg.approvalState?.ticketStatus || "open",
          errorMessage: "Please select a valid manager email address.",
        },
      }));
      return;
    }

    if (activeApprovalIdsRef.current.has(messageId)) {
      return;
    }

    const targetMessage = messages.find((msg) => msg.id === messageId);
    if (!targetMessage) {
      return;
    }

    const currentTicketStatus = targetMessage.approvalState?.ticketStatus || "open";
    if (
      targetMessage.approvalState?.status === "submitting" ||
      currentTicketStatus === "pending_approval" ||
      currentTicketStatus === "approved" ||
      currentTicketStatus === "rejected"
    ) {
      return;
    }

    activeApprovalIdsRef.current.add(messageId);
    const controller = new AbortController();
    followUpAbortControllersRef.current.add(controller);

    updateMessageById(messageId, (msg) => ({
      ...msg,
      approvalState: {
        ...(msg.approvalState || {}),
        status: "submitting",
        ticketStatus: msg.approvalState?.ticketStatus || "open",
        errorMessage: null,
        refreshErrorMessage: null,
      },
    }));

    try {
      const response = await requestTicketApproval(
        ticketReference,
        trimmedEmail || null,
        {
          signal: controller.signal,
        }
      );

      if (controller.signal.aborted) {
        return;
      }

      updateMessageById(messageId, (msg) => ({
        ...msg,
        approvalState: {
          ...(msg.approvalState || {}),
          status: "sent",
          ticketStatus: response.ticket_status || "pending_approval",
          latestApproval: response.approval || null,
          message:
            response.message ||
            (trimmedEmail
              ? `Approval request sent to ${trimmedEmail}.`
              : "Approval request sent to configured managers."),
          errorMessage: null,
          refreshErrorMessage: null,
        },
      }));
    } catch (error) {
      if (error?.name === "AbortError") {
        return;
      }

      updateMessageById(messageId, (msg) => ({
        ...msg,
        approvalState: {
          ...(msg.approvalState || {}),
          status: "error",
          ticketStatus: msg.approvalState?.ticketStatus || "open",
          errorMessage:
            error?.message ||
            "Unable to send manager approval email. Please check the email address and try again.",
        },
      }));
    } finally {
      followUpAbortControllersRef.current.delete(controller);
      activeApprovalIdsRef.current.delete(messageId);
    }
  };

  const handleRefreshTicketStatus = async (messageId, ticketReference) => {
    if (!ticketReference || activeRefreshIdsRef.current.has(messageId)) {
      return;
    }

    const targetMessage = messages.find((msg) => msg.id === messageId);
    if (!targetMessage) {
      return;
    }

    activeRefreshIdsRef.current.add(messageId);
    const controller = new AbortController();
    followUpAbortControllersRef.current.add(controller);

    updateMessageById(messageId, (msg) => ({
      ...msg,
      approvalState: {
        ...(msg.approvalState || {}),
        isRefreshing: true,
        refreshErrorMessage: null,
      },
    }));

    try {
      const response = await getTicketStatus(ticketReference, {
        signal: controller.signal,
      });

      if (controller.signal.aborted) {
        return;
      }

      updateMessageById(messageId, (msg) => ({
        ...msg,
        approvalState: {
          ...(msg.approvalState || {}),
          status:
            response.status === "open"
              ? msg.approvalState?.status || "idle"
              : "synced",
          ticketStatus: response.status || msg.approvalState?.ticketStatus || "open",
          latestApproval: response.latest_approval || null,
          latestNotification:
            response.latest_notification ||
            msg.approvalState?.latestNotification ||
            null,
          isRefreshing: false,
          refreshErrorMessage: null,
          errorMessage:
            response.status === "open"
              ? msg.approvalState?.errorMessage || null
              : null,
        },
      }));
    } catch (error) {
      if (error?.name === "AbortError") {
        return;
      }

      updateMessageById(messageId, (msg) => ({
        ...msg,
        approvalState: {
          ...(msg.approvalState || {}),
          isRefreshing: false,
          refreshErrorMessage:
            error?.message ||
            "Unable to refresh ticket status right now. Please try again.",
        },
      }));
    } finally {
      followUpAbortControllersRef.current.delete(controller);
      activeRefreshIdsRef.current.delete(messageId);
    }
  };

  const activeConversation = RECENT_CONVERSATIONS.find(
    (item) => item.id === activeConversationId
  );

  return (
    <div className="portal-experience">
      <CompanyPortal
        onOpenAssistant={handleOpenAssistant}
        isAssistantOpen={isAssistantOpen}
      />

      <FloatingLauncher
        isOpen={isAssistantOpen}
        onOpen={handleOpenAssistant}
        launcherRef={launcherButtonRef}
      />

      <LiquidGlassModal
        isOpen={isAssistantOpen}
        onClose={handleCloseAssistant}
        returnFocusRef={launcherButtonRef}
      >
        <div className="app-layout app-layout--glass">
          <Sidebar
            conversations={RECENT_CONVERSATIONS}
            activeConversationId={activeConversationId}
            onNewChat={handleNewChat}
            onSelectConversation={handleSelectConversation}
            isOpen={isSidebarOpen}
            onClose={() => setIsSidebarOpen(false)}
          />

          <div className="main-panel">
            <header className="top-bar">
              <div className="top-bar__left">
                <button
                  type="button"
                  className="menu-toggle-btn"
                  onClick={() => setIsSidebarOpen(true)}
                  aria-label="Open navigation menu"
                >
                  <Menu size={20} />
                </button>
                <div className="top-bar__title-group">
                  <span className="top-bar__title">
                    {activeConversation ? activeConversation.title : "New Support Chat"}
                  </span>
                  <span className="top-bar__subtitle">IntelliDesk AI Assistant</span>
                </div>
              </div>

              <div className="top-bar__right">
                <div
                  className="status-pill"
                  title="IntelliDesk AI IT Support"
                >
                  <ShieldCheck size={14} aria-hidden="true" />
                  <span>IT Support Online</span>
                </div>

                <button
                  type="button"
                  className="assistant-close-btn"
                  onClick={handleCloseAssistant}
                  aria-label="Close IT Help Assistant"
                  title="Close assistant (Esc)"
                >
                  <X size={18} />
                </button>
              </div>
            </header>

            <main className="chat-workspace">
              <div ref={chatScrollAreaRef} className="chat-scroll-area">
                {messages.length === 0 ? (
                  <WelcomeScreen
                    suggestedQueries={SUGGESTED_QUERIES}
                    onSelectQuery={handleSelectSuggestedQuery}
                  />
                ) : (
                  <MessageList
                    messages={messages}
                    isLoading={isLoading}
                    endRef={messagesEndRef}
                    availableManagers={availableManagers}
                    onSubmitFeedback={handleSubmitFeedback}
                    onRequestEscalation={handleRequestEscalation}
                    onRequestTicketApproval={handleRequestTicketApproval}
                    onRefreshTicketStatus={handleRefreshTicketStatus}
                  />
                )}
              </div>

              <div className="chat-composer-shell">
                <ChatInput
                  value={draftInput}
                  onChange={setDraftInput}
                  onSubmit={handleSendMessage}
                  inputRef={inputRef}
                  isLoading={isLoading}
                  disabled={isInputDisabled}
                />
              </div>
            </main>
          </div>
        </div>
      </LiquidGlassModal>
      <Analytics />
    </div>
  );
}

export default App;
