import { useState } from "react";
import { CheckCircle2, Loader2, Star } from "lucide-react";

const RESOLUTION_OPTIONS = [
  { value: "resolved", label: "Resolved" },
  { value: "partially_resolved", label: "Partially Resolved" },
  { value: "unresolved", label: "Unresolved" },
];

const RATING_VALUES = [1, 2, 3, 4, 5];

function formatResolutionLabel(status) {
  const match = RESOLUTION_OPTIONS.find((item) => item.value === status);
  return match ? match.label : status;
}

function FeedbackForm({
  messageId,
  feedbackState = { status: "idle" },
  isEscalated = false,
  isBusy = false,
  onSubmitFeedback,
}) {
  const [resolutionStatus, setResolutionStatus] = useState("");
  const [rating, setRating] = useState(0);
  const [comment, setComment] = useState("");

  if (feedbackState.status === "submitted" && feedbackState.response) {
    const fbPayload = feedbackState.response.feedback;
    const summary = fbPayload?.feedback;
    const confirmationText =
      fbPayload?.confirmation_message ||
      feedbackState.response.answer ||
      "Thank you for your feedback. Your response has been recorded.";

    return (
      <div className="feedback-box feedback-box--submitted" role="status">
        <div className="feedback-box__submitted-header">
          <CheckCircle2 size={16} aria-hidden="true" />
          <span>Feedback Recorded</span>
          {summary && (
            <span className="feedback-box__submitted-meta">
              {formatResolutionLabel(summary.resolution_status)} • Rating{" "}
              {summary.rating}/5
            </span>
          )}
        </div>
        <p className="feedback-box__confirmation">{confirmationText}</p>
        {summary?.comment && (
          <p className="feedback-box__comment-preview">
            Comment: “{summary.comment}”
          </p>
        )}
      </div>
    );
  }

  const isSubmitting = feedbackState.status === "submitting";
  const controlsDisabled = isSubmitting || isBusy || isEscalated;
  const canSubmit = !controlsDisabled && Boolean(resolutionStatus) && rating >= 1 && rating <= 5;

  const handleSubmit = (event) => {
    event.preventDefault();
    if (!canSubmit) {
      return;
    }
    onSubmitFeedback(messageId, {
      resolution_status: resolutionStatus,
      rating,
      comment: comment.trim() || null,
    });
  };

  return (
    <form className="feedback-box" onSubmit={handleSubmit}>
      <div className="feedback-box__header">
        <span className="feedback-box__title">Was this helpful?</span>
        <span className="feedback-box__hint">
          {isEscalated
            ? "Escalation already submitted for this response."
            : "Share outcome & rating (1–5)"}
        </span>
      </div>

      <div className="feedback-box__group">
        <span className="feedback-box__label">Resolution Status</span>
        <div className="feedback-status-group" role="group" aria-label="Resolution status">
          {RESOLUTION_OPTIONS.map((option) => {
            const isSelected = resolutionStatus === option.value;
            return (
              <button
                key={option.value}
                type="button"
                className={`feedback-pill ${
                  isSelected ? "feedback-pill--active" : ""
                }`}
                aria-pressed={isSelected}
                disabled={controlsDisabled}
                onClick={() => setResolutionStatus(option.value)}
              >
                {option.label}
              </button>
            );
          })}
        </div>
      </div>

      <div className="feedback-box__group">
        <span className="feedback-box__label">Satisfaction Rating</span>
        <div className="feedback-rating-group" role="group" aria-label="Satisfaction rating from 1 to 5">
          {RATING_VALUES.map((val) => {
            const isSelected = rating === val;
            return (
              <button
                key={val}
                type="button"
                className={`rating-btn ${isSelected ? "rating-btn--active" : ""}`}
                aria-pressed={isSelected}
                aria-label={`Rate ${val} out of 5`}
                disabled={controlsDisabled}
                onClick={() => setRating(val)}
              >
                <Star size={13} aria-hidden="true" />
                <span>{val}</span>
              </button>
            );
          })}
        </div>
      </div>

      <div className="feedback-box__group">
        <label htmlFor={`feedback-comment-${messageId}`} className="feedback-box__label">
          Additional Comments (optional)
        </label>
        <textarea
          id={`feedback-comment-${messageId}`}
          className="feedback-box__textarea"
          rows={2}
          maxLength={2000}
          placeholder="Add details if your issue is still unresolved or needs follow-up..."
          value={comment}
          onChange={(event) => setComment(event.target.value)}
          disabled={controlsDisabled}
        />
      </div>

      {feedbackState.status === "error" && feedbackState.errorMessage && (
        <p className="feedback-box__error" role="alert">
          {feedbackState.errorMessage}
        </p>
      )}

      <div className="feedback-box__actions">
        <button
          type="submit"
          className="feedback-submit-btn"
          disabled={!canSubmit}
        >
          {isSubmitting ? (
            <>
              <Loader2 size={14} className="spin-icon" aria-hidden="true" />
              <span>Submitting...</span>
            </>
          ) : (
            <span>Submit Feedback</span>
          )}
        </button>
      </div>
    </form>
  );
}

export default FeedbackForm;
