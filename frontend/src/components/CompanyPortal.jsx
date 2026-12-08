import { useState } from "react";
import {
  ArrowRight,
  ChevronDown,
  Laptop,
  Layers,
  Search,
  Users,
  X,
} from "lucide-react";
import officeInteriorImg from "../assets/meridian-office.jpg";

const NAV_ITEMS = [
  { id: "home", label: "Home" },
  { id: "services", label: "Services" },
  { id: "resources", label: "Resources" },
];

const SERVICE_CARDS = [
  {
    id: "it-support",
    title: "IT Support",
    description: "Get help with device, access, and software issues.",
    icon: Laptop,
    opensAssistant: true,
    highlighted: true,
  },
  {
    id: "employee-services",
    title: "Employee Services",
    description: "Access common HR and workplace services.",
    icon: Users,
    opensAssistant: false,
    highlighted: false,
  },
  {
    id: "company-resources",
    title: "Company Resources",
    description: "Find policies, guides, and useful links.",
    icon: Layers,
    opensAssistant: false,
    highlighted: false,
  },
];

function MeridianCubeMark() {
  return (
    <svg
      width="30"
      height="30"
      viewBox="0 0 32 32"
      fill="none"
      xmlns="http://www.w3.org/2000/svg"
      aria-hidden="true"
    >
      <polygon
        points="16,2.5 27.5,9.2 27.5,22.8 16,29.5 4.5,22.8 4.5,9.2"
        stroke="#D5A253"
        strokeWidth="1.5"
      />
      <line x1="16" y1="2.5" x2="16" y2="29.5" stroke="#D5A253" strokeWidth="1.2" />
      <line x1="4.5" y1="9.2" x2="27.5" y2="22.8" stroke="#D5A253" strokeWidth="1.2" />
      <line x1="27.5" y1="9.2" x2="4.5" y2="22.8" stroke="#D5A253" strokeWidth="1.2" />
    </svg>
  );
}

function CompanyPortal({ onOpenAssistant, isAssistantOpen = false }) {
  const [activeNav, setActiveNav] = useState("home");
  const [isSearchOpen, setIsSearchOpen] = useState(false);
  const [searchQuery, setSearchQuery] = useState("");
  const [portalNotice, setPortalNotice] = useState(null);

  const scrollToServices = () => {
    setActiveNav("services");
    setPortalNotice(null);
    if (typeof document !== "undefined") {
      document
        .getElementById("portal-services")
        ?.scrollIntoView({ behavior: "smooth", block: "nearest" });
    }
  };

  const handleNavClick = (navId) => {
    setActiveNav(navId);
    setPortalNotice(null);
    if (navId === "services" && typeof document !== "undefined") {
      document
        .getElementById("portal-services")
        ?.scrollIntoView({ behavior: "smooth", block: "nearest" });
    }
  };

  const handleCardClick = (card) => {
    if (card.opensAssistant) {
      onOpenAssistant?.();
      return;
    }
    setPortalNotice(
      `${card.title} is part of the Meridian Workspace intranet preview. For live IT support, open the assistant in the bottom-right corner.`
    );
  };

  const normalizedQuery = searchQuery.trim().toLowerCase();
  const visibleCards = normalizedQuery
    ? SERVICE_CARDS.filter(
        (card) =>
          card.title.toLowerCase().includes(normalizedQuery) ||
          card.description.toLowerCase().includes(normalizedQuery)
      )
    : SERVICE_CARDS;

  return (
    <div
      className={`portal-shell ${isAssistantOpen ? "portal-shell--dimmed" : ""}`}
      aria-hidden={isAssistantOpen ? "true" : undefined}
    >
      <div className="portal-bg-lines" aria-hidden="true" />

      <header className="portal-header">
        <div className="portal-header__inner">
          <div className="portal-brand-group">
            <div className="portal-brand">
              <span className="portal-brand__mark">
                <MeridianCubeMark />
              </span>
              <div className="portal-brand__text">
                <span className="portal-brand__name">Meridian Workspace</span>
                <span className="portal-brand__tag">Employee Intranet</span>
              </div>
            </div>
            <span className="portal-header__divider" aria-hidden="true" />
          </div>

          <nav className="portal-nav" aria-label="Company intranet navigation">
            {NAV_ITEMS.map((item) => (
              <button
                key={item.id}
                type="button"
                className={`portal-nav__link ${
                  activeNav === item.id ? "portal-nav__link--active" : ""
                }`}
                onClick={() => handleNavClick(item.id)}
              >
                {item.label}
              </button>
            ))}
          </nav>

          <div className="portal-header__actions">
            {isSearchOpen ? (
              <div className="portal-search-box">
                <Search size={15} className="portal-search-box__icon" aria-hidden="true" />
                <input
                  type="search"
                  value={searchQuery}
                  onChange={(event) => setSearchQuery(event.target.value)}
                  placeholder="Search services..."
                  className="portal-search-box__input"
                  aria-label="Search Meridian Workspace"
                  autoFocus
                />
                <button
                  type="button"
                  className="portal-search-box__close"
                  onClick={() => {
                    setIsSearchOpen(false);
                    setSearchQuery("");
                  }}
                  aria-label="Close search"
                >
                  <X size={14} />
                </button>
              </div>
            ) : (
              <button
                type="button"
                className="portal-icon-btn"
                onClick={() => setIsSearchOpen(true)}
                aria-label="Search intranet"
                title="Search"
              >
                <Search size={17} />
              </button>
            )}

            <span className="portal-header__divider" aria-hidden="true" />

            <div className="portal-profile" title="Sarah Jenkins">
              <span className="portal-profile__avatar" aria-hidden="true">
                SJ
              </span>
              <span className="portal-profile__name">Sarah Jenkins</span>
              <ChevronDown size={14} className="portal-profile__caret" aria-hidden="true" />
            </div>
          </div>
        </div>
      </header>

      <main className="portal-main">
        {portalNotice && (
          <div className="portal-notice" role="status">
            <span>{portalNotice}</span>
            <button
              type="button"
              className="portal-notice__dismiss"
              onClick={() => setPortalNotice(null)}
            >
              Dismiss
            </button>
          </div>
        )}

        <section className="portal-hero-band" aria-labelledby="portal-welcome-heading">
          <div className="portal-hero">
            <div className="portal-hero__content">
              <span className="portal-hero__kicker">Welcome to</span>
              <h1 id="portal-welcome-heading" className="portal-hero__title">
                <span>Meridian</span>
                <span className="portal-hero__title-row">
                  <span className="portal-hero__title-gold">Workspace</span>
                  <span>.</span>
                </span>
              </h1>
              <p className="portal-hero__eyebrow">Your Employee Intranet</p>
              <p className="portal-hero__subtitle">
                Your single place for IT support, employee services, and company resources.
              </p>
              <div className="portal-hero__cta-row">
                <button
                  type="button"
                  className="portal-primary-btn"
                  onClick={() => onOpenAssistant?.()}
                >
                  <span>Get IT Help</span>
                  <ArrowRight size={16} className="portal-btn__arrow" aria-hidden="true" />
                </button>
                <button
                  type="button"
                  className="portal-secondary-btn"
                  onClick={scrollToServices}
                >
                  <span>View Services</span>
                  <ArrowRight size={16} className="portal-btn__arrow" aria-hidden="true" />
                </button>
              </div>
            </div>

            <div className="portal-hero__media">
              <img
                src={officeInteriorImg}
                alt="Meridian corporate office headquarters interior"
                className="portal-hero__image"
              />
            </div>
          </div>
        </section>

        <section
          id="portal-services"
          className="portal-services-band"
          aria-label="Workplace Services"
        >
          <div className="portal-services-inner">
            <div className="portal-cards-grid">
              {visibleCards.map((card) => {
                const Icon = card.icon;
                return (
                  <button
                    key={card.id}
                    type="button"
                    className={`portal-service-card ${
                      card.highlighted ? "portal-service-card--featured" : ""
                    }`}
                    onClick={() => handleCardClick(card)}
                  >
                    <span className="portal-service-card__icon" aria-hidden="true">
                      <Icon size={28} strokeWidth={1.65} />
                    </span>
                    <div className="portal-service-card__body">
                      <h2 className="portal-service-card__title">{card.title}</h2>
                      <p className="portal-service-card__desc">{card.description}</p>
                    </div>
                    <ArrowRight
                      size={17}
                      className="portal-service-card__arrow"
                      aria-hidden="true"
                    />
                  </button>
                );
              })}
            </div>
          </div>
        </section>
      </main>
    </div>
  );
}

export default CompanyPortal;
