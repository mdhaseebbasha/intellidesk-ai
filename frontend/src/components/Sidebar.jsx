import {
  Bot,
  Clock,
  Headphones,
  MessageSquare,
  PhoneCall,
  Plus,
  X,
} from "lucide-react";
import { EMPLOYEE_SUPPORT_INFO } from "../constants/chatData";

function Sidebar({
  conversations,
  activeConversationId,
  onNewChat,
  onSelectConversation,
  isOpen,
  onClose,
}) {
  return (
    <>
      {isOpen && (
        <div
          className="sidebar-backdrop"
          onClick={onClose}
          aria-hidden="true"
        />
      )}

      <aside
        className={`sidebar ${isOpen ? "sidebar--open" : ""}`}
        aria-label="Help desk navigation"
      >
        <div className="sidebar__header">
          <div className="brand">
            <div className="brand__logo" aria-hidden="true">
              <Bot size={20} strokeWidth={2.2} />
            </div>
            <div className="brand__text">
              <span className="brand__title">IntelliDesk AI</span>
              <span className="brand__subtitle">IT Help Desk</span>
            </div>
          </div>

          <button
            type="button"
            className="sidebar__close-btn"
            onClick={onClose}
            aria-label="Close navigation menu"
          >
            <X size={18} />
          </button>
        </div>

        <div className="sidebar__actions">
          <button
            type="button"
            className="new-chat-btn"
            onClick={onNewChat}
          >
            <Plus size={18} strokeWidth={2.2} />
            <span>New Chat</span>
          </button>
        </div>

        <div className="sidebar__section">
          <div className="sidebar__section-header">
            <span>Recent Conversations</span>
            <span className="ui-tag">Preview</span>
          </div>

          <ul className="conversation-list">
            {conversations.map((conversation) => {
              const isActive = conversation.id === activeConversationId;
              return (
                <li key={conversation.id}>
                  <button
                    type="button"
                    className={`conversation-item ${
                      isActive ? "conversation-item--active" : ""
                    }`}
                    onClick={() => onSelectConversation(conversation.id)}
                  >
                    <MessageSquare
                      size={16}
                      className="conversation-item__icon"
                      aria-hidden="true"
                    />
                    <span className="conversation-item__content">
                      <span className="conversation-item__title">
                        {conversation.title}
                      </span>
                      <span className="conversation-item__time">
                        {conversation.timestamp}
                      </span>
                    </span>
                  </button>
                </li>
              );
            })}
          </ul>
        </div>

        <div className="sidebar__footer">
          <div className="support-card">
            <div className="support-card__header">
              <Headphones size={16} aria-hidden="true" />
              <span>Employee Support</span>
            </div>
            <p className="support-card__team">{EMPLOYEE_SUPPORT_INFO.teamName}</p>
            <ul className="support-card__details">
              <li>
                <Clock size={14} aria-hidden="true" />
                <span>{EMPLOYEE_SUPPORT_INFO.hours}</span>
              </li>
              <li>
                <PhoneCall size={14} aria-hidden="true" />
                <span>{EMPLOYEE_SUPPORT_INFO.urgentLine}</span>
              </li>
            </ul>
          </div>
        </div>
      </aside>
    </>
  );
}

export default Sidebar;
