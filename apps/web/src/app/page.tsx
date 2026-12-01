const SAMPLE_ITEMS = [
  {
    id: "sample-1",
    time: "10:00",
    category: "Sample fixture",
    title: "Breakfast at Mercado do Bolhao",
    details: "1 hr 15 min · Estimate unavailable in preview",
  },
  {
    id: "sample-2",
    time: "12:00",
    category: "Sample fixture",
    title: "Walk along Ribeira",
    details: "1 hr 30 min · Free",
  },
];

const SIDEBAR_SECTIONS = [
  { label: "Itinerary", status: "Preview", active: true },
  { label: "Ideas", status: "Unavailable", active: false },
  { label: "Places & Map", status: "Unavailable", active: false },
  { label: "Budget", status: "Unavailable", active: false },
  { label: "Discussion", status: "Unavailable", active: false },
  { label: "AI co-planner", status: "Unavailable", active: false },
];

export default function HomePage() {
  return (
    <>
      <div className="fixture-banner" data-testid="fixture-shell-banner" role="status">
        <span className="fixture-badge">Trip club · Fixture-only shell</span>
        <span>
          Bootstrap preview only: no working navigation, saving, authentication, maps, or AI calls.
        </span>
      </div>

      <div className="shell-frame">
        <header className="topbar">
          <div className="brand">
            <span className="brand-mark" aria-hidden="true">
              <svg
                width="24"
                height="24"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="2"
              >
                <path d="M4 20h4a4 4 0 0 0 0-8h8a4 4 0 0 0 0-8h-1" />
                <circle cx="4" cy="20" r="2" />
                <path d="m15 1-3 3 3 3" />
              </svg>
            </span>
            <span>detour</span>
          </div>

          <div className="preview-nav" aria-label="Workspace areas (preview only)">
            <span className="preview-nav-item" data-active="true">
              Workspace preview
            </span>
            <span className="preview-nav-item">Discover (unavailable)</span>
            <span className="preview-nav-item">My trips (unavailable)</span>
          </div>

          <span className="status-pill">Fixture mode · No backend session</span>
        </header>

        <div className="workspace">
          <aside className="sidebar" aria-label="Workspace sections preview">
            <div>
              <p className="sidebar-label">This trip (preview)</p>
              <ul className="sidebar-list">
                {SIDEBAR_SECTIONS.map((section) => (
                  <li
                    key={section.label}
                    className="sidebar-item"
                    data-active={section.active ? "true" : "false"}
                  >
                    <span>{section.label}</span>
                    <span className="sidebar-tag">{section.status}</span>
                  </li>
                ))}
              </ul>
            </div>

            <div className="sidebar-note">
              <strong>Static bootstrap shell</strong>
              <div>Interactive editing and persistence are not active yet.</div>
            </div>
          </aside>

          <main className="content">
            <p className="eyebrow">Porto, Portugal · Sample fixture</p>
            <h1 className="trip-title">A little time in Porto.</h1>
            <div className="trip-meta">
              <span>3 numbered days</span>
              <span>Dates to be decided</span>
              <span>Static preview data</span>
            </div>

            <div className="board">
              <section className="itinerary-column" aria-labelledby="day-1-heading">
                <h2 className="day-heading" id="day-1-heading">
                  Day 1 — A slow start in the old town.
                </h2>
                <p className="day-subtitle">
                  Fixture sample layout matching Trip club typography and column structure.
                </p>

                <div className="activity-stack">
                  {SAMPLE_ITEMS.map((item) => (
                    <article key={item.id} className="activity-card">
                      <div className="activity-header">
                        <span className="activity-time">{item.time}</span>
                        <span className="activity-pill">{item.category}</span>
                      </div>
                      <h3 className="activity-title">{item.title}</h3>
                      <p className="activity-details">{item.details}</p>
                    </article>
                  ))}

                  <div className="open-slot">
                    <strong>Not every minute needs a plan.</strong>
                    <span>Planning actions are disabled in this fixture-only preview.</span>
                  </div>
                </div>
              </section>

              <aside className="context-column" aria-label="Context rail">
                <section className="panel-card note-card">
                  <h2 className="panel-title">Trip club note (sample)</h2>
                  <p className="panel-copy">
                    “Good food. Long walks. No early alarms.” — Sample fixture copy.
                  </p>
                </section>

                <section className="panel-card">
                  <h2 className="panel-title">Places &amp; map</h2>
                  <p className="panel-copy">
                    Map and route previews are unavailable until places and maps integration is
                    enabled.
                  </p>
                </section>

                <section className="panel-card">
                  <h2 className="panel-title">Private AI co-planner</h2>
                  <p className="panel-copy">
                    AI brainstorming is unavailable in this preview. Manual planning remains
                    independent.
                  </p>
                </section>
              </aside>
            </div>
          </main>
        </div>
      </div>
    </>
  );
}
