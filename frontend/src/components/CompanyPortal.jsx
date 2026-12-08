import { useMemo, useState } from "react";
import {
  Activity,
  Bell,
  BookOpen,
  Building2,
  CalendarDays,
  CheckCircle2,
  ChevronRight,
  Compass,
  FileText,
  Globe,
  Headphones,
  Laptop,
  Lock,
  Megaphone,
  Search,
  Sparkles,
  Users,
  Wallet,
} from "lucide-react";

const NAV_TABS = [
  { id: "overview", label: "Home" },
  { id: "it", label: "IT Services" },
  { id: "hr", label: "People & HR" },
  { id: "resources", label: "Resources" },
  { id: "news", label: "Announcements" },
];

const QUICK_ACCESS_CARDS = [
  {
    id: "it-desk",
    category: "it",
    title: "IT Service Desk",
    description: "Troubleshoot Wi-Fi, VPN, Outlook, or request new software installation.",
    badge: "24/7 AI + Live Team",
    icon: Laptop,
    tone: "blue",
    opensAssistant: true,
    cta: "Launch IT Help Assistant",
  },
  {
    id: "hr-portal",
    category: "hr",
    title: "People & HR Hub",
    description: "Manage benefits enrollment, compensation statements, and career milestones.",
    badge: "Open Enrollment",
    icon: Users,
    tone: "teal",
    cta: "Open HR Workspace",
  },
  {
    id: "security-center",
    category: "it",
    title: "Identity & Security",
    description: "Review MFA hardware keys, SSO sessions, and corporate device compliance.",
    badge: "All Checks Passed",
    icon: Lock,
    tone: "cyan",
    opensAssistant: true,
    cta: "Get Access Support",
  },
  {
    id: "expense-payroll",
    category: "hr",
    title: "Payroll & Expenses",
    description: "Submit travel reimbursements, corporate card receipts, and tax forms.",
    badge: "Cycle Closes Fri",
    icon: Wallet,
    tone: "indigo",
    cta: "View Statements",
  },
  {
    id: "handbook-docs",
    category: "resources",
    title: "Policy & Knowledge Base",
    description: "Browse remote work guidelines, procurement policies, and onboarding guides.",
    badge: "Updated Dec 2026",
    icon: BookOpen,
    tone: "sky",
    cta: "Browse Policies",
  },
  {
    id: "workplace-hub",
    category: "resources",
    title: "Workplace & Facilities",
    description: "Reserve hot desks, register building visitors, and check campus services.",
    badge: "Bldg A & B Open",
    icon: Building2,
    tone: "slate",
    cta: "Book Workspace",
  },
];

const ANNOUNCEMENTS = [
  {
    id: "ann-1",
    tag: "IT & Security",
    date: "Dec 8, 2026",
    title: "Passwordless SSO Rollout Completed Across Global Offices",
    summary:
      "Hardware passkeys and biometrics are now active for all core engineering and finance portals. Contact IntelliDesk AI if you need a backup key registered.",
    readTime: "2 min read",
  },
  {
    id: "ann-2",
    tag: "People & Culture",
    date: "Dec 5, 2026",
    title: "2027 Hybrid Collaboration & Equipment Stipend Guidelines",
    summary:
      "Updated ergonomic equipment eligibility and team anchor-day schedules are available in the People & HR Hub ahead of Q1 planning.",
    readTime: "4 min read",
  },
  {
    id: "ann-3",
    tag: "IT Operations",
    date: "Dec 2, 2026",
    title: "Streamlined Software Installation Approvals via IntelliDesk AI",
    summary:
      "Employees can now request new workstation applications and route manager approval directly inside the IT Help Assistant.",
    readTime: "3 min read",
  },
];

const RESOURCE_LINKS = [
  { id: "res-1", label: "Employee Handbook 2026", meta: "PDF • HR Policy", icon: FileText },
  { id: "res-2", label: "Global Office Directory", meta: "14 Locations", icon: Globe },
  { id: "res-3", label: "Q4 All-Hands Deck", meta: "Leadership Briefing", icon: Compass },
  { id: "res-4", label: "IT Onboarding Checklist", meta: "New Hire Guide", icon: CheckCircle2 },
];

const UPCOMING_EVENTS = [
  { id: "evt-1", date: "DEC 10", title: "Engineering Architecture Guild", time: "10:30 AM • Room 4B / Meet" },
  { id: "evt-2", date: "DEC 12", title: "Q4 Company Town Hall", time: "2:00 PM • Main Auditorium" },
  { id: "evt-3", date: "DEC 16", title: "Scheduled VPN Maintenance Window", time: "11:00 PM UTC • 20 min" },
];

function CompanyPortal({ onOpenAssistant, isAssistantOpen = false }) {
  const [activeTab, setActiveTab] = useState("overview");
  const [searchQuery, setSearchQuery] = useState("");
  const [portalNotice, setPortalNotice] = useState(null);

  const filteredCards = useMemo(() => {
    const query = searchQuery.trim().toLowerCase();
    return QUICK_ACCESS_CARDS.filter((card) => {
      const matchesTab = activeTab === "overview" || activeTab === "news" || card.category === activeTab;
      if (!matchesTab) {
        return false;
      }
      if (!query) {
        return true;
      }
      return (
        card.title.toLowerCase().includes(query) ||
        card.description.toLowerCase().includes(query) ||
        card.badge.toLowerCase().includes(query)
      );
    });
  }, [activeTab, searchQuery]);

  const filteredAnnouncements = useMemo(() => {
    const query = searchQuery.trim().toLowerCase();
    if (!query) {
      return ANNOUNCEMENTS;
    }
    return ANNOUNCEMENTS.filter(
      (item) =>
        item.title.toLowerCase().includes(query) ||
        item.summary.toLowerCase().includes(query) ||
        item.tag.toLowerCase().includes(query)
    );
  }, [searchQuery]);

  const handleCardAction = (card) => {
    if (card.opensAssistant) {
      onOpenAssistant?.();
      return;
    }
    setPortalNotice(`${card.title} preview is available in this demo intranet. Use the IT Help Assistant in the bottom-right corner for live AI support.`);
  };

  const handleResourceClick = (label) => {
    setPortalNotice(`"${label}" is a sample intranet resource in this enterprise portal environment.`);
  };

  return (
    <div
      className={`portal-shell ${isAssistantOpen ? "portal-shell--dimmed" : ""}`}
      aria-hidden={isAssistantOpen ? "true" : undefined}
    >
      <div className="portal-ambient" aria-hidden="true">
        <div className="portal-ambient__orb portal-ambient__orb--one" />
        <div className="portal-ambient__orb portal-ambient__orb--two" />
        <div className="portal-ambient__grid" />
      </div>

      <header className="portal-header">
        <div className="portal-header__inner">
          <div className="portal-brand">
            <div className="portal-brand__mark" aria-hidden="true">
              <span>M</span>
            </div>
            <div className="portal-brand__text">
              <span className="portal-brand__name">Meridian Workspace</span>
              <span className="portal-brand__tag">Employee Intranet</span>
            </div>
          </div>

          <nav className="portal-nav" aria-label="Company intranet navigation">
            {NAV_TABS.map((tab) => (
              <button
                key={tab.id}
                type="button"
                className={`portal-nav__link ${
                  activeTab === tab.id ? "portal-nav__link--active" : ""
                }`}
                onClick={() => {
                  setActiveTab(tab.id);
                  setPortalNotice(null);
                }}
              >
                {tab.label}
              </button>
            ))}
          </nav>

          <div className="portal-header__actions">
            <label className="portal-search" aria-label="Search company portal">
              <Search size={15} className="portal-search__icon" aria-hidden="true" />
              <input
                type="search"
                value={searchQuery}
                onChange={(event) => setSearchQuery(event.target.value)}
                placeholder="Search services, news..."
                className="portal-search__input"
              />
            </label>

            <button
              type="button"
              className="portal-icon-btn"
              onClick={() =>
                setPortalNotice("You have 2 unread announcements in the company feed.")
              }
              aria-label="View intranet notifications"
              title="Notifications"
            >
              <Bell size={17} />
              <span className="portal-icon-btn__dot" aria-hidden="true" />
            </button>

            <div className="portal-profile" title="Signed in as Sarah Jenkins">
              <span className="portal-profile__avatar" aria-hidden="true">
                SJ
              </span>
              <div className="portal-profile__meta">
                <span className="portal-profile__name">Sarah Jenkins</span>
                <span className="portal-profile__role">Product Engineering</span>
              </div>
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

        <section className="portal-hero" aria-labelledby="portal-welcome-heading">
          <div className="portal-hero__content">
            <div className="portal-hero__eyebrow">
              <Activity size={14} aria-hidden="true" />
              <span>All Core Enterprise Systems Operational • 99.98% Uptime</span>
            </div>
            <h1 id="portal-welcome-heading" className="portal-hero__title">
              Good afternoon, Sarah. Welcome back to Meridian Workspace.
            </h1>
            <p className="portal-hero__subtitle">
              Access HR tools, internal policies, company updates, and instant IT support from
              one unified employee portal. Need software installed, VPN help, or account access?
            </p>
            <div className="portal-hero__cta-row">
              <button
                type="button"
                className="portal-primary-btn"
                onClick={() => onOpenAssistant?.()}
              >
                <Sparkles size={16} aria-hidden="true" />
                <span>Open IT Help Assistant</span>
              </button>
              <button
                type="button"
                className="portal-secondary-btn"
                onClick={() => setActiveTab("it")}
              >
                <Headphones size={16} aria-hidden="true" />
                <span>Browse IT Services</span>
              </button>
            </div>
          </div>

          <aside className="portal-hero__metrics" aria-label="Workspace snapshot">
            <div className="portal-metric-card">
              <span className="portal-metric-card__label">Time Off Balance</span>
              <strong className="portal-metric-card__value">14.5 Days</strong>
              <span className="portal-metric-card__hint">2026 PTO Remaining</span>
            </div>
            <div className="portal-metric-card">
              <span className="portal-metric-card__label">Assigned Workstation</span>
              <strong className="portal-metric-card__value">M4 Pro • Verified</strong>
              <span className="portal-metric-card__hint">Disk Encryption Active</span>
            </div>
            <div className="portal-metric-card">
              <span className="portal-metric-card__label">IT Support SLA</span>
              <strong className="portal-metric-card__value">&lt; 2 mins</strong>
              <span className="portal-metric-card__hint">IntelliDesk AI Live</span>
            </div>
            <div className="portal-metric-card">
              <span className="portal-metric-card__label">Next Company Event</span>
              <strong className="portal-metric-card__value">Dec 12</strong>
              <span className="portal-metric-card__hint">Q4 Town Hall • 2:00 PM</span>
            </div>
          </aside>
        </section>

        <section className="portal-section" aria-labelledby="portal-services-heading">
          <div className="portal-section__header">
            <div>
              <h2 id="portal-services-heading" className="portal-section__title">
                Quick Access Services
              </h2>
              <p className="portal-section__subtitle">
                Everyday tools across IT Support, People &amp; HR, Security, and Workplace Operations
              </p>
            </div>
            <span className="portal-section__count">
              {filteredCards.length} service{filteredCards.length === 1 ? "" : "s"}
            </span>
          </div>

          <div className="portal-cards-grid">
            {filteredCards.map((card) => {
              const Icon = card.icon;
              return (
                <article key={card.id} className="portal-service-card">
                  <div className="portal-service-card__top">
                    <span
                      className={`portal-service-card__icon portal-service-card__icon--${card.tone}`}
                      aria-hidden="true"
                    >
                      <Icon size={20} />
                    </span>
                    <span className="portal-service-card__badge">{card.badge}</span>
                  </div>
                  <h3 className="portal-service-card__title">{card.title}</h3>
                  <p className="portal-service-card__desc">{card.description}</p>
                  <button
                    type="button"
                    className="portal-service-card__btn"
                    onClick={() => handleCardAction(card)}
                  >
                    <span>{card.cta}</span>
                    <ChevronRight size={15} aria-hidden="true" />
                  </button>
                </article>
              );
            })}
          </div>
        </section>

        <div className="portal-two-col">
          <section className="portal-panel" aria-labelledby="portal-announcements-heading">
            <div className="portal-panel__header">
              <div className="portal-panel__title-wrap">
                <Megaphone size={18} className="portal-panel__icon" aria-hidden="true" />
                <h2 id="portal-announcements-heading" className="portal-panel__title">
                  Company Announcements
                </h2>
              </div>
              <span className="portal-panel__pill">Internal Updates</span>
            </div>

            <div className="portal-news-list">
              {filteredAnnouncements.map((item) => (
                <article key={item.id} className="portal-news-item">
                  <div className="portal-news-item__meta">
                    <span className="portal-news-item__tag">{item.tag}</span>
                    <span className="portal-news-item__date">
                      {item.date} • {item.readTime}
                    </span>
                  </div>
                  <h3 className="portal-news-item__title">{item.title}</h3>
                  <p className="portal-news-item__summary">{item.summary}</p>
                </article>
              ))}
            </div>
          </section>

          <aside className="portal-side-column">
            <section className="portal-panel" aria-labelledby="portal-resources-heading">
              <div className="portal-panel__header">
                <div className="portal-panel__title-wrap">
                  <BookOpen size={18} className="portal-panel__icon" aria-hidden="true" />
                  <h2 id="portal-resources-heading" className="portal-panel__title">
                    Key Resources
                  </h2>
                </div>
              </div>
              <ul className="portal-resource-list">
                {RESOURCE_LINKS.map((res) => {
                  const Icon = res.icon;
                  return (
                    <li key={res.id}>
                      <button
                        type="button"
                        className="portal-resource-item"
                        onClick={() => handleResourceClick(res.label)}
                      >
                        <span className="portal-resource-item__icon" aria-hidden="true">
                          <Icon size={16} />
                        </span>
                        <span className="portal-resource-item__text">
                          <span className="portal-resource-item__label">{res.label}</span>
                          <span className="portal-resource-item__meta">{res.meta}</span>
                        </span>
                        <ChevronRight size={15} className="portal-resource-item__arrow" aria-hidden="true" />
                      </button>
                    </li>
                  );
                })}
              </ul>
            </section>

            <section className="portal-panel" aria-labelledby="portal-events-heading">
              <div className="portal-panel__header">
                <div className="portal-panel__title-wrap">
                  <CalendarDays size={18} className="portal-panel__icon" aria-hidden="true" />
                  <h2 id="portal-events-heading" className="portal-panel__title">
                    Upcoming Schedule
                  </h2>
                </div>
              </div>
              <ul className="portal-events-list">
                {UPCOMING_EVENTS.map((evt) => (
                  <li key={evt.id} className="portal-event-item">
                    <span className="portal-event-item__date">{evt.date}</span>
                    <div className="portal-event-item__info">
                      <span className="portal-event-item__title">{evt.title}</span>
                      <span className="portal-event-item__time">{evt.time}</span>
                    </div>
                  </li>
                ))}
              </ul>
            </section>
          </aside>
        </div>
      </main>
    </div>
  );
}

export default CompanyPortal;
