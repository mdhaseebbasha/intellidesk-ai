import { ArrowUpRight, Bot, Download, KeyRound, Wifi } from "lucide-react";

const QUERY_ICONS = {
  wifi: Wifi,
  download: Download,
  key: KeyRound,
};

function WelcomeScreen({ suggestedQueries, onSelectQuery }) {
  return (
    <section className="welcome-screen" aria-labelledby="welcome-heading">
      <div className="welcome-screen__emblem" aria-hidden="true">
        <Bot size={28} strokeWidth={2} />
      </div>

      <h1 id="welcome-heading" className="welcome-screen__title">
        How can we help you today?
      </h1>

      <p className="welcome-screen__subtitle">
        Ask about technical issues, software requests, or account access. Select a common
        topic below or type your IT question to get started.
      </p>

      <div className="suggested-grid" role="list" aria-label="Suggested IT queries">
        {suggestedQueries.map((item) => {
          const IconComponent = QUERY_ICONS[item.icon] || ArrowUpRight;
          return (
            <button
              key={item.id}
              type="button"
              role="listitem"
              className="suggested-card"
              onClick={() => onSelectQuery(item.query)}
            >
              <div className="suggested-card__top">
                <span className="suggested-card__icon" aria-hidden="true">
                  <IconComponent size={18} />
                </span>
                <span className="suggested-card__label">{item.label}</span>
              </div>
              <p className="suggested-card__query">{item.query}</p>
              <span className="suggested-card__cta">
                Use prompt <ArrowUpRight size={14} aria-hidden="true" />
              </span>
            </button>
          );
        })}
      </div>
    </section>
  );
}

export default WelcomeScreen;
