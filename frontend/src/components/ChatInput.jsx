import { Loader2, Send } from "lucide-react";

function ChatInput({
  value,
  onChange,
  onSubmit,
  inputRef,
  isLoading = false,
  disabled = false,
  placeholder = "Describe your IT issue or request...",
}) {
  const isFormDisabled = disabled || isLoading;
  const canSubmit = !isFormDisabled && value.trim().length > 0;

  const handleKeyDown = (event) => {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      if (canSubmit) {
        onSubmit();
      }
    }
  };

  const handleFormSubmit = (event) => {
    event.preventDefault();
    if (canSubmit) {
      onSubmit();
    }
  };

  return (
    <form className="chat-input-area" onSubmit={handleFormSubmit} aria-busy={isLoading}>
      <div
        className={`chat-input-box ${
          isFormDisabled ? "chat-input-box--disabled" : ""
        } ${isLoading ? "chat-input-box--loading" : ""}`}
      >
        <label htmlFor="chat-message-input" className="sr-only">
          IT help desk message
        </label>
        <textarea
          ref={inputRef}
          id="chat-message-input"
          className="chat-input-box__textarea"
          rows={1}
          value={value}
          onChange={(event) => onChange(event.target.value)}
          onKeyDown={handleKeyDown}
          placeholder={disabled ? "Chat input is currently disabled" : placeholder}
          disabled={isFormDisabled}
        />

        <button
          type="submit"
          className={`send-btn ${isLoading ? "send-btn--loading" : ""}`}
          disabled={!canSubmit}
          aria-label={isLoading ? "Sending message" : "Send message"}
        >
          {isLoading ? (
            <>
              <Loader2 size={16} className="spin-icon" aria-hidden="true" />
              <span>Sending</span>
            </>
          ) : (
            <>
              <span>Send</span>
              <Send size={15} aria-hidden="true" />
            </>
          )}
        </button>
      </div>

      <div className="chat-input-footer">
        <span>Press Enter to send, Shift + Enter for a new line</span>
        <span>IntelliDesk AI • Enterprise IT Support</span>
      </div>
    </form>
  );
}

export default ChatInput;
