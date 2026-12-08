import { useCallback, useEffect, useRef, useState } from "react";

const OPEN_FALLBACK_MS = 540;
const CLOSE_FALLBACK_MS = 460;
const REDUCED_MOTION_MS = 160;

function prefersReducedMotion() {
  if (typeof window === "undefined" || typeof window.matchMedia !== "function") {
    return false;
  }
  return window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}

function LiquidGlassModal({ isOpen, onClose, returnFocusRef, children }) {
  const [phase, setPhase] = useState(isOpen ? "open" : "closed");

  const shellRef = useRef(null);
  const timerRef = useRef(null);
  const wasOpenRef = useRef(isOpen);
  const onCloseRef = useRef(onClose);

  useEffect(() => {
    onCloseRef.current = onClose;
  }, [onClose]);

  const clearPhaseTimer = useCallback(() => {
    if (timerRef.current) {
      clearTimeout(timerRef.current);
      timerRef.current = null;
    }
  }, []);

  const finishOpen = useCallback(() => {
    clearPhaseTimer();
    setPhase((current) => (current === "opening" ? "open" : current));
  }, [clearPhaseTimer]);

  const finishClose = useCallback(() => {
    clearPhaseTimer();
    setPhase("closed");
    requestAnimationFrame(() => {
      returnFocusRef?.current?.focus?.({ preventScroll: true });
    });
  }, [clearPhaseTimer, returnFocusRef]);

  useEffect(() => {
    clearPhaseTimer();
    const reduced = prefersReducedMotion();

    if (isOpen && !wasOpenRef.current) {
      wasOpenRef.current = true;
      setPhase("opening");
      timerRef.current = setTimeout(
        finishOpen,
        reduced ? REDUCED_MOTION_MS : OPEN_FALLBACK_MS
      );
    } else if (!isOpen && wasOpenRef.current) {
      wasOpenRef.current = false;
      setPhase("closing");
      timerRef.current = setTimeout(
        finishClose,
        reduced ? REDUCED_MOTION_MS : CLOSE_FALLBACK_MS
      );
    }

    return clearPhaseTimer;
  }, [isOpen, clearPhaseTimer, finishOpen, finishClose]);

  const isVisible = phase !== "closed";

  useEffect(() => {
    if (typeof document === "undefined" || !isVisible) {
      return undefined;
    }

    const previousBodyOverflow = document.body.style.overflow;
    const previousHtmlOverflow = document.documentElement.style.overflow;
    document.body.style.overflow = "hidden";
    document.documentElement.style.overflow = "hidden";

    const handleKeyDown = (event) => {
      if (event.key === "Escape") {
        onCloseRef.current?.();
      }
    };

    window.addEventListener("keydown", handleKeyDown);
    return () => {
      document.body.style.overflow = previousBodyOverflow;
      document.documentElement.style.overflow = previousHtmlOverflow;
      window.removeEventListener("keydown", handleKeyDown);
    };
  }, [isVisible]);

  const handleShellAnimationEnd = (event) => {
    if (event.target !== shellRef.current) {
      return;
    }
    if (phase === "opening") {
      finishOpen();
    } else if (phase === "closing") {
      finishClose();
    }
  };

  if (!isVisible) {
    return null;
  }

  const isAnimating = phase === "opening" || phase === "closing";

  return (
    <div
      className={`liquid-overlay liquid-overlay--${phase}${
        isAnimating ? " liquid-overlay--animating" : ""
      }`}
      role="presentation"
    >
      <div
        className="liquid-backdrop"
        onClick={() => onCloseRef.current?.()}
        aria-hidden="true"
      />

      <div className="liquid-caustic-veil" aria-hidden="true" />

      <div className="liquid-waves" aria-hidden="true">
        <span className="liquid-wave liquid-wave--1" />
        <span className="liquid-wave liquid-wave--2" />
      </div>

      <div className="liquid-dialog-stage">
        <section
          ref={shellRef}
          className="liquid-dialog-shell"
          role="dialog"
          aria-modal="true"
          aria-label="IntelliDesk AI IT Help Assistant"
          onAnimationEnd={handleShellAnimationEnd}
        >
          <div className="liquid-dialog-shell__refraction" aria-hidden="true" />
          <div className="liquid-dialog-shell__content">{children}</div>
        </section>
      </div>
    </div>
  );
}

export default LiquidGlassModal;
