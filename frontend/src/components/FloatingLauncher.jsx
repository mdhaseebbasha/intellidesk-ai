import { Bot, Sparkles } from "lucide-react";

function FloatingLauncher({ isOpen, onOpen, launcherRef }) {
  return (
    <div
      className={`floating-launcher-wrap ${
        isOpen ? "floating-launcher-wrap--hidden" : ""
      }`}
    >
      <button
        ref={launcherRef}
        type="button"
        className="floating-launcher"
        onClick={onOpen}
        aria-label="Open IT Help Assistant"
        aria-expanded={isOpen}
        aria-haspopup="dialog"
        aria-describedby="launcher-tooltip"
      >
        <span className="floating-launcher__aura" aria-hidden="true" />
        <span className="floating-launcher__rim" aria-hidden="true" />
        <span className="floating-launcher__sheen" aria-hidden="true" />
        <span className="floating-launcher__core" aria-hidden="true">
          <Bot size={25} strokeWidth={2.1} className="floating-launcher__bot" />
          <Sparkles size={12} strokeWidth={2.3} className="floating-launcher__sparkle" />
        </span>
        <span className="floating-launcher__status" aria-hidden="true" />
      </button>

      <div id="launcher-tooltip" role="tooltip" className="floating-launcher__tooltip">
        <span>IT Help Assistant</span>
        <span className="floating-launcher__tooltip-sub">IntelliDesk AI</span>
      </div>
    </div>
  );
}

export default FloatingLauncher;
