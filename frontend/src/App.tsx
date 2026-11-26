import { FormEvent, ReactNode, useCallback, useEffect, useMemo, useState } from "react";
import {
  Activity, ArrowUpRight, Bot, Building2, CalendarDays, Check, ChevronDown,
  CircleHelp, Clock3, LayoutDashboard, LogOut, Menu, MessageSquareText, Plus, Search,
  MapPin, Moon, Pencil, Settings2, ShieldCheck, Sun, Trash2, Users, X, Database, Paperclip, Download,
} from "lucide-react";
import { api, ApiError, onUnauthorized, post, setToken } from "./api";
import { allowedPages, isAdmin, Page, Role } from "./permissions";
import { AdminEmployeesPage, AllEmployeesPage, OrganizationsPage } from "./RolePages";
import TrackingPage, { Chart, ChartData, MapData, OfficeMap } from "./TrackingPage";

// The signed-in user, as returned by GET /auth/me.
interface UserInfo {
  id: number;
  organization_id: number | null;
  username: string;
  email: string;
  role: Role;
  is_active: boolean;
  full_name?: string | null;
  must_change_password?: boolean;
}
// A generic table row from the API (the field names depend on the resource).
type DataRow = Record<string, unknown>;
// Shape of GET /dashboard/summary. Which fields exist depends on the role (superadmin / admin / employee).
interface DashboardSummary {
  scope: "all" | "organization" | "employee";
  organization?: string;
  organizations?: { organization_id: number; organization: string; employees: number; active_employees: number }[];
  metrics: Record<string, number>;
  attendance_by_status?: { status: string; count: number }[];
  headcount_by_department?: { department: string; count: number }[];
  employee?: { id: number; full_name: string; email: string; status: string } | null;
  recent_attendance?: { date: string; status: string; check_in: string | null; check_out: string | null }[];
}
// One chat bubble on the AI assistant page (text + optional table, chart, map and tool names).
interface AgentMessage {
  role: "user" | "assistant";
  text: string;
  rows?: DataRow[];
  tools?: string[];
  chart?: ChartData | null;
  map?: MapData | null;
  accuracy?: Accuracy | null;
}

// How well an answer is backed by real data (calculated by the server, see backend app/agents/accuracy.py). percent is null when nothing was claimed.
interface Accuracy {
  percent: number | null;
  level: "high" | "medium" | "low" | "n/a";
  reasons: string[];
}

// A file the superadmin attached to the chat: parsed by the server and waiting in its memory, not saved yet.
interface Attachment {
  upload_id: string;
  filename: string;
  rows: number;
  organizations: string[];
}

// Column layout of the attendance/shift sheet (same as backend samples/attendance_import_template.csv). Downloaded in the browser, no server call.
const importTemplate = [
  "organization,employee_email,shift,shift_start,shift_end,date,check_in,check_out,status",
  "Your Organization Name,employee@example.com,Morning Shift,09:00,17:00,2026-11-16,09:05,17:10,",
  "Your Organization Name,other.employee@example.com,,,,2026-11-16,,,absent",
].join("\n");

// Sidebar menu: page key -> label + icon. Only the pages returned by allowedPages(role) are shown.
const navigation: { page: Page; label: string; icon: typeof LayoutDashboard }[] = [
  { page: "dashboard", label: "Overview", icon: LayoutDashboard },
  { page: "manage", label: "Data management", icon: Database },
  { page: "organizations", label: "Organizations", icon: Building2 },
  { page: "employees", label: "Employees", icon: Users },
  { page: "attendance", label: "Attendance", icon: Clock3 },
  { page: "leaves", label: "Leave requests", icon: CalendarDays },
  { page: "departments", label: "Departments", icon: Building2 },
  { page: "assistant", label: "AI assistant", icon: Bot },
  { page: "activity", label: "Agent activity", icon: Activity },
  { page: "tracking", label: "Location tracking", icon: MapPin },
  { page: "audit", label: "Audit log", icon: ShieldCheck },
  { page: "account", label: "Account", icon: Settings2 },
];
// Fallback suggestion buttons for the assistant (the server's /agent/examples are used when they load).
const promptExamples = [
  "Who is present today?",
  "Show pending leave requests",
  "Headcount by department",
  "Who is in the main office right now?",
  "How long did employees spend in each location today?",
];
const superPromptExamples = [
  "Compare headcount across organizations",
  "Who is present today?",
  "Show pending leave requests",
];

// 'not_checked_in' -> 'Not Checked In'.
function humanize(value: string): string {
  return value.replace(/_/g, " ").replace(/\b\w/g, (letter: string) => letter.toUpperCase());
}

// '2026-11-12' -> 'Nov 12, 2026'. Noon is used so timezones cannot shift the day.
function dateLabel(value: unknown): string {
  if (!value) return "—";
  const raw = String(value);
  const date = new Date(/^\d{4}-\d{2}-\d{2}$/.test(raw) ? `${raw}T12:00:00` : raw);
  return Number.isNaN(date.getTime()) ? String(value) : date.toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" });
}

// Times from the API are UTC without a 'Z'; add it so the browser shows the user's local time.
function timeLabel(value: unknown): string {
  if (!value) return "—";
  const raw = String(value);
  const normalized = /(?:Z|[+-]\d{2}:\d{2})$/i.test(raw) ? raw : `${raw.replace(" ", "T")}Z`;
  const date = new Date(normalized);
  return Number.isNaN(date.getTime()) ? raw : date.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

// Empty values show '—', booleans show Yes/No.
function display(value: unknown): string {
  if (value === null || value === undefined || value === "") return "—";
  if (typeof value === "boolean") return value ? "Yes" : "No";
  return String(value);
}

// 'ali.hassan' -> 'AH' (text inside avatars).
function initials(name: string): string {
  return name.split(/[\s@._-]+/).filter(Boolean).slice(0, 2).map((part) => part[0].toUpperCase()).join("");
}

// ROOT COMPONENT: login state, profile loading, theme and the currently selected page.
function App() {
  // The JWT is kept in sessionStorage: it disappears when the browser tab is closed.
  const [token, updateToken] = useState(() => sessionStorage.getItem("oms_token"));
  const [user, setUser] = useState<UserInfo | null>(null);
  const [page, setPage] = useState<Page>("dashboard");
  const [mobileOpen, setMobileOpen] = useState(false);
  const [loading, setLoading] = useState(Boolean(token));
  const [notice, setNotice] = useState("");
  const [fatal, setFatal] = useState("");
  const [theme, setTheme] = useState<"light" | "dark">(() => localStorage.getItem("oms_theme") === "dark" ? "dark" : "light");

  // Apply and remember the light/dark theme (sets data-theme on <html>; styles.css reacts to it).
  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    localStorage.setItem("oms_theme", theme);
  }, [theme]);

  // Forget the token and go back to the login page. Also used automatically when the API answers 401.
  const logout = useCallback(() => {
    sessionStorage.removeItem("oms_token");
    setToken(null);
    updateToken(null);
    setUser(null);
    setPage("dashboard");
    setLoading(false);
  }, []);

  // Whenever the token changes: give it to api.ts and load the profile (GET /auth/me). Superadmins start on 'Organizations'.
  useEffect(() => {
    setToken(token);
    onUnauthorized(logout);
    if (!token) {
      setLoading(false);
      return;
    }
    let active = true;
    api<UserInfo>("/auth/me")
      .then((profile) => {
        if (active) {
          setUser(profile);
          setPage(profile.role === "superadmin" ? "organizations" : "dashboard");
        }
      })
      .catch((error: unknown) => {
        if (active) setFatal(error instanceof Error ? error.message : "Could not load your account.");
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [token, logout]);

  // Login sends a form-encoded body (email + password) like an OAuth2 form, then stores the token.
  const handleLogin = async (email: string, password: string) => {
    const body = new URLSearchParams({ email, password });
    try {
      const result = await api<{ access_token: string }>("/auth/login", { method: "POST", body });
      sessionStorage.setItem("oms_token", result.access_token);
      setToken(result.access_token);
      updateToken(result.access_token);
      setLoading(true);
      setFatal("");
    } catch (error) {
      setLoading(false);
      throw error;
    }
  };

  // Small toast message that hides itself after 3.5 seconds.
  const notify = (message: string) => {
    setNotice(message);
    window.setTimeout(() => setNotice(""), 3500);
  };

  // Which screen is shown: loading -> forced password change -> login page -> the real app.
  if (loading) return <div className="screen-loader"><span className="loader" />Loading your workspace…</div>;
  if (user?.must_change_password) return <PasswordChangePage onComplete={(profile) => setUser(profile)} />;
  if (!user || !token) return <LoginPage onLogin={handleLogin} error={fatal} />;

  // Hide pages the role may not open (the backend still checks permissions on every request).
  const pages = allowedPages(user.role);
  const currentPage = pages.includes(page) ? page : "dashboard";
  const title = navigation.find((item) => item.page === currentPage)?.label ?? "Overview";

  return (
    <div className="app-shell">
      {mobileOpen && <button className="sidebar-scrim" aria-label="Close menu" onClick={() => setMobileOpen(false)} />}
      <aside className={`sidebar ${mobileOpen ? "sidebar-open" : ""}`}>
        <div className="brand">
          <div className="brand-mark"><Building2 size={20} strokeWidth={2.4} /></div>
          <span>orbit<span className="brand-light">.oms</span></span>
          <button className="icon-button sidebar-close" aria-label="Close menu" onClick={() => setMobileOpen(false)}><X size={18} /></button>
        </div>
        <div className="workspace-switcher">
          <div className="workspace-icon">{user.role === "superadmin" ? <ShieldCheck size={17} /> : <Building2 size={17} />}</div>
          <div className="workspace-copy">
            <strong>{user.role === "superadmin" ? "Global workspace" : "Organization"}</strong>
            <span>{user.role === "superadmin" ? "All organizations" : user.username}</span>
          </div>
          <ChevronDown size={15} className="muted-icon" />
        </div>
        <div className="nav-label">WORKSPACE</div>
        <nav className="main-nav" aria-label="Main navigation">
          {navigation.filter((item) => pages.includes(item.page)).map(({ page: target, label, icon: Icon }) => (
            <button key={target} className={`nav-item ${currentPage === target ? "active" : ""}`} onClick={() => { setPage(target); setMobileOpen(false); }}>
              <Icon size={18} strokeWidth={1.9} /><span>{label}</span>
              {target === "assistant" && <span className="nav-new">AI</span>}
            </button>
          ))}
        </nav>
        <div className="sidebar-footer">
          <div className="help-card">
            <div className="help-icon"><CircleHelp size={17} /></div>
            <div><strong>Need a hand?</strong><span>Visit the API guide</span></div>
            <a href="/docs" target="_blank" rel="noreferrer" aria-label="Open API documentation">↗</a>
          </div>
          <button className="profile-row" onClick={() => setPage("account")}>
            <span className="avatar">{initials(user.username)}</span>
            <span className="profile-details"><strong>{user.username}</strong><small>{humanize(user.role)}</small></span>
            <LogOut size={16} className="logout-icon" onClick={(event) => { event.stopPropagation(); logout(); }} />
          </button>
        </div>
      </aside>

      <main className="main-area">
        <header className="topbar">
          <div className="topbar-left">
            <button className="icon-button menu-button" aria-label="Open menu" onClick={() => setMobileOpen(true)}><Menu size={20} /></button>
            <div className="breadcrumbs"><span>Workspace</span><span className="crumb-slash">/</span><strong>{title}</strong></div>
          </div>
          <div className="topbar-right">
            <div className="today-pill"><span className="online-dot" /> All systems operational</div>
            <button className="icon-button topbar-help" aria-label={theme === "dark" ? "Switch to light theme" : "Switch to dark theme"} title="Toggle theme" onClick={() => setTheme((current) => current === "dark" ? "light" : "dark")}>{theme === "dark" ? <Sun size={17} /> : <Moon size={17} />}</button>
            <button className="icon-button topbar-help" title="Open API docs" onClick={() => window.open("/docs", "_blank", "noopener,noreferrer")}><CircleHelp size={18} /></button>
            <button className="avatar top-avatar" title="Account" onClick={() => setPage("account")}>{initials(user.username)}</button>
          </div>
        </header>
        {notice && <div className="toast"><Check size={16} />{notice}<button onClick={() => setNotice("")} aria-label="Dismiss"><X size={14} /></button></div>}
        <div className="page-content">
          {currentPage === "dashboard" && <DashboardPage user={user} />}
          {currentPage === "manage" && <ManagementPage user={user} notify={notify} />}
          {currentPage === "organizations" && <OrganizationsPage notify={notify} />}
          {currentPage === "employees" && (user.role === "superadmin" ? <AllEmployeesPage /> : <AdminEmployeesPage notify={notify} />)}
          {currentPage === "attendance" && <AttendancePage user={user} notify={notify} />}
          {currentPage === "leaves" && <LeavesPage user={user} notify={notify} />}
          {currentPage === "departments" && <DepartmentsPage notify={notify} />}
          {currentPage === "assistant" && <AssistantPage user={user} />}
          {currentPage === "tracking" && <TrackingPage notify={notify} />}
          {currentPage === "activity" && <ActivityPage />}
          {currentPage === "audit" && <AuditLogPage user={user} />}
          {currentPage === "account" && <AccountPage user={user} logout={logout} />}
        </div>
      </main>
    </div>
  );
}

// Login screen: email + password. Errors (wrong password, too many attempts) come from the server.
function LoginPage({ onLogin, error }: { onLogin: (email: string, password: string) => Promise<void>; error: string }) {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setMessage("");
    setBusy(true);
    try {
      await onLogin(email.trim(), password);
    } catch (reason) {
      setMessage(reason instanceof Error ? reason.message : "Sign in failed. Please try again.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="login-layout">
      <section className="login-art">
        <div className="login-brand"><div className="brand-mark"><Building2 size={20} /></div><span>orbit<span className="brand-light">.oms</span></span></div>
        <div className="login-art-content">
          <div className="eyebrow"><span className="online-dot" /> PEOPLE OPERATIONS, IN ONE PLACE</div>
          <h1>Make work<br /><span>work better.</span></h1>
          <p>A clearer view of your people, attendance and organization — built for teams that move forward together.</p>
          <div className="login-preview">
            <div className="preview-top"><span>Team overview</span><span className="preview-period">This month <ChevronDown size={13} /></span></div>
            <div className="preview-metrics"><div><small>TEAM MEMBERS</small><b>248</b><span>↗ 12.8%</span></div><div><small>ATTENDANCE</small><b>96.4%</b><span>↗ 2.4%</span></div></div>
            <div className="preview-chart"><i /><i /><i /><i /><i /><i /><i /><i /><i /><i /><i /><i /><i /><i /></div>
            <div className="preview-chart-labels"><span>01</span><span>08</span><span>15</span><span>22</span><span>30</span></div>
          </div>
        </div>
        <div className="login-art-bottom"><span>© {new Date().getFullYear()} Orbit OMS</span><span>People first. Always.</span></div>
      </section>
      <section className="login-panel">
        <div className="login-form-wrap">
          <div className="mobile-login-brand"><div className="brand-mark"><Building2 size={20} /></div><span>orbit<span className="brand-light">.oms</span></span></div>
          <div className="login-heading"><span className="eyebrow dark-eyebrow">WELCOME BACK</span><h2>Sign in to your workspace</h2><p>Enter the email and password provided by your organization.</p></div>
          <form onSubmit={submit}>
            <label htmlFor="login-email">Email</label>
            <div className="input-wrap"><Users size={17} /><input id="login-email" type="email" autoComplete="email" placeholder="you@company.com" value={email} onChange={(event) => setEmail(event.target.value)} required /></div>
            <label htmlFor="password">Password</label>
            <div className="input-wrap"><ShieldCheck size={17} /><input id="password" type="password" autoComplete="current-password" placeholder="Your password" value={password} onChange={(event) => setPassword(event.target.value)} required /></div>
            {(message || error) && <div className="form-error">{message || error}</div>}
            <button className="primary-button login-submit" type="submit" disabled={busy}>{busy ? <><span className="button-spinner" /> Signing in…</> : <>Sign in <ArrowUpRight size={17} /></>}</button>
          </form>
          <p className="login-note"><ShieldCheck size={15} /> Your account is protected with secure authentication.</p>
        </div>
        <div className="login-footer">© {new Date().getFullYear()} Orbit OMS <span>•</span> Secure organization management</div>
      </section>
    </div>
  );
}

// Shown instead of the app while the account still has a temporary password. Minimum 12 characters, like the backend.
function PasswordChangePage({ onComplete }: { onComplete: (profile: UserInfo) => void }) {
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    const next = String(data.get("new_password") ?? "");
    const confirmation = String(data.get("confirm_password") ?? "");
    if (next.length < 12) {
      setError("Choose a password with at least 12 characters.");
      return;
    }
    if (next !== confirmation) {
      setError("The new passwords do not match.");
      return;
    }
    setSaving(true);
    try {
      const profile = await post<UserInfo>("/auth/change-password", {
        current_password: data.get("current_password"),
        new_password: next,
      });
      onComplete(profile);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Password could not be changed.");
    } finally {
      setSaving(false);
    }
  }
  return <div className="login-layout"><section className="login-panel password-panel"><div className="login-form-wrap"><div className="login-heading"><span className="eyebrow dark-eyebrow">ACCOUNT SECURITY</span><h2>Change your temporary password</h2><p>You must set a new password before opening your workspace.</p></div><form onSubmit={(event) => void submit(event)}><label htmlFor="current-password">Temporary password</label><div className="input-wrap"><ShieldCheck size={17} /><input id="current-password" name="current_password" type="password" required /></div><label htmlFor="new-password">New password</label><div className="input-wrap"><ShieldCheck size={17} /><input id="new-password" name="new_password" type="password" minLength={12} required /></div><label htmlFor="confirm-password">Confirm new password</label><div className="input-wrap"><ShieldCheck size={17} /><input id="confirm-password" name="confirm_password" type="password" minLength={12} required /></div>{error && <div className="form-error">{error}</div>}<button className="primary-button login-submit" disabled={saving}>{saving ? "Saving…" : "Update password"}</button></form></div></section></div>;
}

// Overview page: loads /dashboard/summary and shows metric cards + charts that fit the role.
function DashboardPage({ user }: { user: UserInfo }) {
  const [summary, setSummary] = useState<DashboardSummary | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    api<DashboardSummary>("/dashboard/summary").then(setSummary).catch((reason: unknown) => setError(reason instanceof Error ? reason.message : "Dashboard could not load.")).finally(() => setLoading(false));
  }, []);

  const name = summary?.organization ?? (user.role === "superadmin" ? "all your organizations" : "your organization");
  const metricCards = user.role === "superadmin"
    ? [
        { label: "Organizations", value: summary?.metrics.organizations, icon: Building2, tint: "purple", trend: "Workspace-wide" },
        { label: "Total employees", value: summary?.metrics.employees, icon: Users, tint: "blue", trend: "Across all organizations" },
        { label: "Active employees", value: summary?.metrics.active_employees, icon: Activity, tint: "green", trend: "Currently active" },
      ]
    : user.role === "employee"
      ? [
          { label: "Days present", value: summary?.metrics.days_present, icon: CalendarDays, tint: "purple", trend: "This month" },
          { label: "Late arrivals", value: summary?.metrics.days_late, icon: Clock3, tint: "orange", trend: "This month" },
          { label: "Pending leave", value: summary?.metrics.pending_leaves, icon: CalendarDays, tint: "blue", trend: "Awaiting review" },
        ]
      : [
          { label: "Team members", value: summary?.metrics.employees, icon: Users, tint: "purple", trend: "In your organization" },
          { label: "Present today", value: summary?.metrics.present_today, icon: Check, tint: "green", trend: `${summary?.metrics.active_employees ?? 0} active employees` },
          { label: "Late today", value: summary?.metrics.late_today, icon: Clock3, tint: "orange", trend: "Attendance check-in" },
          { label: "Pending leave", value: summary?.metrics.pending_leaves, icon: CalendarDays, tint: "blue", trend: "Needs your review" },
        ];

  return (
    <div className="page-stack">
      <div className="welcome-row">
        <div><div className="eyebrow dark-eyebrow">{dateLabel(new Date())}</div><h1>Good day, {user.username.split(/[.@_-]/)[0]} <span className="wave">✦</span></h1><p>Here’s what’s happening across {name}.</p></div>
        <div className="welcome-actions">{isAdmin(user.role) && <span className="scope-badge"><span className="online-dot" /> Organization view</span>}{user.role === "superadmin" && <span className="scope-badge"><ShieldCheck size={14} /> Global overview</span>}</div>
      </div>
      {error && <div className="inline-error">{error}</div>}
      {loading && <div className="loading-card"><span className="loader" />Loading dashboard summary…</div>}
      {!loading && summary && (
        <>
          <section className={`metric-grid ${metricCards.length === 3 ? "metric-grid-three" : ""}`}>
            {metricCards.map(({ label, value, icon: Icon, tint, trend }, index) => (
              <article className="metric-card" key={label}>
                <div className={`metric-icon ${tint}`}><Icon size={19} /></div>
                <div className="metric-title">{label}</div>
                <div className="metric-value">{Number(value ?? 0).toLocaleString()}</div>
                <div className="metric-foot"><span className={index === 1 && tint === "green" ? "trend-positive" : "trend-muted"}>{index === 1 && tint === "green" ? <ArrowUpRight size={14} /> : null}{trend}</span></div>
              </article>
            ))}
          </section>
          {user.role === "superadmin" && <OrganizationOverview summary={summary} />}
          {isAdmin(user.role) && <OrganizationDashboard summary={summary} />}
          {user.role === "employee" && <EmployeeDashboard summary={summary} />}
        </>
      )}
      <footer className="page-footnote"><span>Orbit OMS</span><span>People operations, made clearer.</span></footer>
    </div>
  );
}

// Superadmin overview: employees per organization.
function OrganizationOverview({ summary }: { summary: DashboardSummary }) {
  const organizations = summary.organizations ?? [];
  const max = Math.max(1, ...organizations.map((org) => org.employees));
  return (
    <div className="dashboard-grid">
      <section className="panel chart-panel">
        <PanelHeading title="Organization headcount" subtitle="People across your workspaces" action="All organizations" />
        <div className="bar-chart">
          {organizations.map((org) => <div className="bar-row" key={org.organization_id}><span title={org.organization}>{org.organization}</span><div className="bar-track"><div className="bar-fill purple-fill" style={{ width: `${Math.max(3, (org.employees / max) * 100)}%` }} /></div><b>{org.employees}</b></div>)}
          {!organizations.length && <EmptyState text="No organizations found." />}
        </div>
      </section>
      <section className="panel insight-panel">
        <PanelHeading title="Workspaces" subtitle="Organization directory" />
        <div className="org-list">
          {organizations.map((org, index) => <div className="org-list-row" key={org.organization_id}><span className={`org-avatar org-color-${index % 4}`}>{initials(org.organization)}</span><span className="org-list-name"><strong>{org.organization}</strong><small>{org.active_employees} active teammates</small></span><b>{org.employees}</b></div>)}
          {!organizations.length && <EmptyState text="No organizations found." />}
        </div>
      </section>
    </div>
  );
}

// Admin overview: today's attendance (donut drawn with a CSS conic-gradient) and headcount per department.
function OrganizationDashboard({ summary }: { summary: DashboardSummary }) {
  const statuses = summary.attendance_by_status ?? [];
  const total = statuses.reduce((sum, item) => sum + item.count, 0);
  let offset = 0;
  const palette: Record<string, string> = { present: "#36b37e", late: "#f4a340", absent: "#ef6a71", leave: "#6979ed", not_checked_in: "#e8ebf3" };
  const gradient = statuses.map((item) => {
    const start = offset;
    offset += total ? (item.count / total) * 100 : 0;
    return `${palette[item.status] ?? "#ccd2de"} ${start}% ${offset}%`;
  }).join(", ");
  const departments = summary.headcount_by_department ?? [];
  const max = Math.max(1, ...departments.map((item) => item.count));
  return (
    <div className="dashboard-grid">
      <section className="panel chart-panel">
        <PanelHeading title="Attendance today" subtitle="Live check-in overview" action="Today" />
        <div className="attendance-chart-wrap">
          <div className="donut" style={{ background: total ? `conic-gradient(${gradient})` : "#edf0f5" }}><div><strong>{summary.metrics.active_employees ?? 0}</strong><span>active</span></div></div>
          <div className="legend-list">{statuses.map((item) => <div className="legend-row" key={item.status}><span className="legend-label"><i style={{ background: palette[item.status] }} />{humanize(item.status)}</span><strong>{item.count}</strong></div>)}</div>
        </div>
      </section>
      <section className="panel chart-panel">
        <PanelHeading title="Team by department" subtitle="Active people across teams" action={`${departments.length} groups`} />
        <div className="bar-chart department-bars">
          {departments.slice(0, 7).map((item, index) => <div className="bar-row" key={item.department}><span title={item.department}>{item.department}</span><div className="bar-track"><div className={`bar-fill department-fill fill-${index % 4}`} style={{ width: `${Math.max(3, (item.count / max) * 100)}%` }} /></div><b>{item.count}</b></div>)}
          {!departments.length && <EmptyState text="Create a department to see team distribution." />}
        </div>
      </section>
    </div>
  );
}

// Employee overview: recent attendance of the current month.
function EmployeeDashboard({ summary }: { summary: DashboardSummary }) {
  return (
    <section className="panel attendance-history-panel">
      <PanelHeading title="Your attendance" subtitle="Recent check-ins this month" action={new Date().toLocaleString(undefined, { month: "long" })} />
      <div className="history-list">
        {(summary.recent_attendance ?? []).map((item) => <div className="history-row" key={item.date}><span className="history-date">{dateLabel(item.date)}</span><StatusBadge status={item.status} /><span className="history-time">{item.check_in ? timeLabel(item.check_in) : "No check-in"}</span></div>)}
        {!summary.recent_attendance?.length && <EmptyState text="Your attendance records will appear here." />}
      </div>
    </section>
  );
}

// Small reusable panel title with an optional tag on the right.
function PanelHeading({ title, subtitle, action }: { title: string; subtitle: string; action?: string }) {
  return <div className="panel-heading"><div><h2>{title}</h2><p>{subtitle}</p></div>{action && <span className="panel-action">{action}</span>}</div>;
}

// Coloured pill for a status (present, late, pending ...). The colours live in styles.css (.status-*).
function StatusBadge({ status }: { status: string }) {
  return <span className={`status-badge status-${status.toLowerCase().replace(/_/g, "-")}`}><i />{humanize(status)}</span>;
}

// Friendly 'nothing here yet' box.
function EmptyState({ text }: { text: string }) {
  return <div className="empty-state"><span><Search size={18} /></span><p>{text}</p></div>;
}

// DATA MANAGEMENT page: every table is described by a small config object (columns + create/edit form fields),
// so ONE generic page can manage employees, designations, positions, users, attendance and shifts.
type ManagedResource = "employees" | "designations" | "positions" | "users" | "attendance" | "shifts";
type ManagementDataKey = ManagedResource | "departments";
// One input of a form. `source` = fill this dropdown from that API resource; `valueType: number` = send as a number.
interface ManagementField {
  name: string;
  label: string;
  type?: string;
  required?: boolean;
  source?: ManagementDataKey;
  valueType?: "number";
  options?: { value: string; label: string }[];
}
interface ManagementResourceConfig {
  key: ManagedResource;
  title: string;
  singular: string;
  description: string;
  columns: string[];
  createFields: ManagementField[];
  editFields: ManagementField[];
}

// The table definitions used by ManagementPage.
const managementResources: ManagementResourceConfig[] = [
  {
    key: "employees", title: "Employees", singular: "employee", description: "Profiles, assignments, and employment status.",
    columns: ["id", "full_name", "email", "department_name", "position_title", "designation_title", "manager_name", "shift_name", "hire_date", "status"],
    createFields: [
      { name: "full_name", label: "Full name", required: true },
      { name: "email", label: "Email", type: "email", required: true },
      { name: "phone", label: "Phone" },
      { name: "position_id", label: "Position", type: "select", source: "positions", valueType: "number", required: true },
      { name: "department_id", label: "Department", type: "select", source: "departments", valueType: "number" },
      { name: "designation_id", label: "Designation", type: "select", source: "designations", valueType: "number" },
      { name: "shift_id", label: "Shift", type: "select", source: "shifts", valueType: "number" },
      { name: "hire_date", label: "Hire date", type: "date", required: true },
      { name: "salary", label: "Salary", type: "number" },
      { name: "manager_id", label: "Manager", type: "select", source: "employees", valueType: "number" },
      { name: "temporary_password", label: "Temporary password (optional)", type: "password" },
    ],
    editFields: [
      { name: "full_name", label: "Full name" },
      { name: "email", label: "Email", type: "email" },
      { name: "position_id", label: "Position", type: "select", source: "positions", valueType: "number" },
      { name: "department_id", label: "Department", type: "select", source: "departments", valueType: "number" },
      { name: "designation_id", label: "Designation", type: "select", source: "designations", valueType: "number" },
      { name: "shift_id", label: "Shift", type: "select", source: "shifts", valueType: "number" },
      { name: "salary", label: "Salary", type: "number" },
      { name: "phone", label: "Phone" },
      { name: "manager_id", label: "Manager", type: "select", source: "employees", valueType: "number" },
      { name: "status", label: "Status", type: "select", options: ["active", "resigned", "terminated"].map((value) => ({ value, label: humanize(value) })) },
    ],
  },
  {
    key: "designations", title: "Designations", singular: "designation", description: "Job titles and seniority levels.",
    columns: ["id", "title", "department_name", "level"],
    createFields: [
      { name: "title", label: "Designation title", required: true },
      { name: "department_id", label: "Department", type: "select", source: "departments", valueType: "number", required: true },
      { name: "level", label: "Level", type: "select", required: true, options: ["intern", "junior", "senior", "lead", "manager"].map((value) => ({ value, label: humanize(value) })) },
    ],
    editFields: [
      { name: "title", label: "Designation title" },
      { name: "department_id", label: "Department", type: "select", source: "departments", valueType: "number" },
      { name: "level", label: "Level", type: "select", options: ["intern", "junior", "senior", "lead", "manager"].map((value) => ({ value, label: humanize(value) })) },
    ],
  },
  {
    key: "positions", title: "Positions", singular: "position", description: "Organization-chart roles and reporting lines.",
    columns: ["id", "title", "department_name", "reports_to_title", "rank"],
    createFields: [
      { name: "title", label: "Position title", required: true },
      { name: "department_id", label: "Department (blank for org-wide)", type: "select", source: "departments", valueType: "number" },
      { name: "reports_to_id", label: "Reports to position", type: "select", source: "positions", valueType: "number" },
      { name: "rank", label: "Rank (auto if blank)", type: "number" },
      { name: "description", label: "Description" },
    ],
    editFields: [
      { name: "title", label: "Position title" },
      { name: "department_id", label: "Department", type: "select", source: "departments", valueType: "number" },
      { name: "reports_to_id", label: "Reports to position", type: "select", source: "positions", valueType: "number" },
      { name: "rank", label: "Rank", type: "number" },
      { name: "description", label: "Description" },
    ],
  },
  {
    key: "users", title: "Users", singular: "user", description: "Organization login accounts and access roles.",
    columns: ["id", "username", "email", "full_name", "is_active"],
    createFields: [
      { name: "username", label: "Username", required: true },
      { name: "email", label: "Email", type: "email", required: true },
      { name: "password", label: "Temporary password", type: "password", required: true },
    ],
    editFields: [
      { name: "email", label: "Email", type: "email" },
      { name: "is_active", label: "Account active", type: "checkbox" },
    ],
  },
  {
    key: "attendance", title: "Attendance", singular: "attendance record", description: "Daily attendance records, corrections, and status.",
    columns: ["id", "employee_name", "date", "department_name", "position_title", "check_in", "check_out", "status"],
    createFields: [
      { name: "employee_id", label: "Employee", type: "select", source: "employees", valueType: "number", required: true },
      { name: "date", label: "Date", type: "date", required: true },
      { name: "status", label: "Status", type: "select", required: true, options: ["present", "absent", "leave", "late"].map((value) => ({ value, label: humanize(value) })) },
      { name: "check_in", label: "Check-in time", type: "datetime-local" },
      { name: "check_out", label: "Check-out time", type: "datetime-local" },
    ],
    editFields: [
      { name: "status", label: "Status", type: "select", options: ["present", "absent", "leave", "late"].map((value) => ({ value, label: humanize(value) })) },
      { name: "check_in", label: "Check-in time", type: "datetime-local" },
      { name: "check_out", label: "Check-out time", type: "datetime-local" },
    ],
  },
  {
    key: "shifts", title: "Shifts", singular: "shift", description: "Working hours used for attendance and lateness.",
    columns: ["id", "name", "start_time", "end_time"],
    createFields: [
      { name: "name", label: "Shift name", required: true },
      { name: "start_time", label: "Start time", type: "time", required: true },
      { name: "end_time", label: "End time", type: "time", required: true },
    ],
    editFields: [
      { name: "name", label: "Shift name" },
      { name: "start_time", label: "Start time", type: "time" },
      { name: "end_time", label: "End time", type: "time" },
    ],
  },
];

// Generic create / edit / delete page. Admins call /<resource>; the superadmin first picks an organization and then uses
// /superadmin/data/<resource>?organization_id=... (read-only access, see backend routers/superadmin_data.py).
function ManagementPage({ user, notify }: { user: UserInfo; notify: (message: string) => void }) {
  const isSuperadmin = user.role === "superadmin";
  const [organizations, setOrganizations] = useState<DataRow[]>([]);
  const [organizationId, setOrganizationId] = useState(user.organization_id ? String(user.organization_id) : "");
  const [resourceKey, setResourceKey] = useState<ManagedResource>("employees");
  const [rows, setRows] = useState<DataRow[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [editor, setEditor] = useState<DataRow | null>(null);
  const [creating, setCreating] = useState(false);
  const [saving, setSaving] = useState(false);
  const [referenceRows, setReferenceRows] = useState<Partial<Record<ManagementDataKey, DataRow[]>>>({});
  const resource = managementResources.find((item) => item.key === resourceKey) ?? managementResources[0];
  const fields = creating ? resource.createFields : resource.editFields;

  useEffect(() => {
    if (!isSuperadmin) return;
    api<DataRow[]>("/superadmin/data/organizations")
      .then((items) => {
        setOrganizations(items);
        setOrganizationId((current) => current || String(items[0]?.id ?? ""));
      })
      .catch((reason: unknown) => setError(reason instanceof Error ? reason.message : "Organizations could not be loaded."));
  }, [isSuperadmin]);

  // Build the API URL for a resource (and optionally one record id) for the current role.
  const resourcePath = useCallback((key: ManagementDataKey, id?: number) => {
    const base = isSuperadmin
      ? `/superadmin/data/${key}?organization_id=${encodeURIComponent(organizationId)}`
      : `/${key}`;
    return id === undefined ? base : `${base.split("?")[0]}/${id}${base.includes("?") ? `?${base.split("?")[1]}` : ""}`;
  }, [isSuperadmin, organizationId]);

  // Load the rows of the selected table.
  const reload = useCallback(async () => {
    if (isSuperadmin && !organizationId) {
      setRows([]);
      setLoading(false);
      return;
    }
    setLoading(true);
    try {
      setRows(await api<DataRow[]>(resourcePath(resourceKey)));
      setError("");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : `${resource.title} could not be loaded.`);
    } finally {
      setLoading(false);
    }
  }, [isSuperadmin, organizationId, resource.title, resourceKey, resourcePath]);

  useEffect(() => { void reload(); }, [reload]);

  useEffect(() => {
    // When a form opens, load the records its dropdowns need (positions, departments, shifts ...).
    if (!creating && !editor) return;
    const sources = [...new Set(fields.flatMap((field) => field.source ? [field.source] : []))];
    if (!sources.length) return;
    Promise.all(sources.map(async (source) => [source, await api<DataRow[]>(resourcePath(source))] as const))
      .then((results) => setReferenceRows(Object.fromEntries(results)))
      .catch((reason: unknown) => setError(reason instanceof Error ? reason.message : "Reference records could not be loaded."));
  }, [creating, editor, fields, resourcePath]);

  // Turn the form into a JSON payload (empty -> null, numbers converted), then POST (create) or PUT (edit) and reload.
  async function saveRecord(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (isSuperadmin && !organizationId) return;
    const form = new FormData(event.currentTarget);
    const fields = creating ? resource.createFields : resource.editFields;
    const payload: Record<string, unknown> = {};
    fields.forEach((field) => {
      if (field.type === "checkbox") {
        payload[field.name] = form.get(field.name) === "on";
        return;
      }
      const raw = String(form.get(field.name) ?? "");
      payload[field.name] = raw === "" ? null : field.type === "number" || field.valueType === "number" ? Number(raw) : raw;
    });
    setSaving(true);
    setError("");
    try {
      if (creating) {
        await post(resourcePath(resourceKey), payload);
        notify(`${resource.singular} created.`);
      } else if (editor) {
        await api(resourcePath(resourceKey, Number(editor.id)), { method: "PUT", body: JSON.stringify(payload) });
        notify(`${resource.singular} updated.`);
      }
      setCreating(false);
      setEditor(null);
      await reload();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "The record could not be saved.");
    } finally {
      setSaving(false);
    }
  }

  // Ask for confirmation, then DELETE the record.
  async function deleteRecord(row: DataRow) {
    if (!window.confirm(`Delete this ${resource.singular}? This cannot be undone.`)) return;
    try {
      await api(resourcePath(resourceKey, Number(row.id)), { method: "DELETE" });
      notify(`${resource.singular} deleted.`);
      await reload();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "The record could not be deleted.");
    }
  }

  // Convert a stored value into what the HTML input expects (datetime-local and time inputs need special formats).
  function fieldValue(field: ManagementField, row: DataRow | null): string | boolean {
    if (field.type === "checkbox") return Boolean(row?.[field.name]);
    const raw = row?.[field.name];
    if (raw === undefined || raw === null) return "";
    const value = String(raw);
    if (field.type === "datetime-local") return value.replace(" ", "T").slice(0, 16);
    if (field.type === "time") return value.slice(0, 5);
    return value;
  }

  // Dropdown options: a fixed list, or the loaded records shown as 'name (#id)'.
  function optionsFor(field: ManagementField) {
    if (field.options) return field.options;
    return (field.source ? referenceRows[field.source] ?? [] : []).map((row) => {
      const label = row.full_name ?? row.title ?? row.name ?? row.username ?? row.email ?? `Record ${row.id}`;
      return { value: String(row.id), label: `${String(label)} (#${row.id})` };
    });
  }
  return (
    <div className="page-stack">
      <PageTitle eyebrow="WORKSPACE ADMINISTRATION" title="Data management" subtitle={isSuperadmin ? "Choose an organization, then manage its operational records." : "Create, update, and remove records for your organization."} />
      {isSuperadmin && <section className="panel management-scope"><div><span className="eyebrow">ORGANIZATION SCOPE</span><h2>Select an organization</h2><p>All changes are restricted to the organization selected here.</p></div><select aria-label="Management organization" value={organizationId} onChange={(event) => setOrganizationId(event.target.value)}><option value="">Choose an organization</option>{organizations.map((org) => <option key={String(org.id)} value={String(org.id)}>{String(org.name)}</option>)}</select></section>}
      <section className="management-intro"><div className="management-intro-icon"><Database size={20} /></div><div><strong>Direct record management</strong><span>Use these tools instead of the assistant for structured create, edit, and delete operations.</span></div><span className="management-scope-pill"><ShieldCheck size={14} />{isSuperadmin ? "Selected organization only" : "Your organization only"}</span></section>
      <div className="management-layout">
        <nav className="panel management-menu" aria-label="CRUD operations">
          <div className="management-menu-heading"><span className="eyebrow">MANAGE RECORDS</span><h2>Data tables</h2></div>
          {managementResources.map((item) => <button key={item.key} className={`management-menu-item ${item.key === resourceKey ? "active" : ""}`} onClick={() => { setResourceKey(item.key); setEditor(null); setCreating(false); }}><span className="management-menu-icon"><Database size={16} /></span><span><strong>{item.title}</strong><small>{item.description}</small></span><ArrowUpRight size={15} /></button>)}
        </nav>
        <section className="panel table-panel management-table-panel">
          <div className="table-toolbar"><div><h2>{resource.title} <span className="count-pill">{rows.length}</span></h2><p>{resource.description}</p></div><div className="toolbar-filters"><button className="primary-button" disabled={isSuperadmin && !organizationId} onClick={() => { setEditor(null); setCreating(true); }}><Plus size={15} />Add {resource.singular}</button><button className="icon-button refresh-button" onClick={() => void reload()} title="Refresh"><Activity size={16} /></button></div></div>
          {error && <div className="inline-error management-error">{error}</div>}
          <div className="table-scroll"><table><thead><tr>{resource.columns.map((column) => <th key={column}>{humanize(column).toUpperCase()}</th>)}<th>ACTIONS</th></tr></thead><tbody>
            {rows.map((row) => <tr key={String(row.id)}>{resource.columns.map((column) => <td key={column}>{column === "is_active" ? <StatusBadge status={row.is_active ? "active" : "terminated"} /> : display(row[column])}</td>)}<td><div className="inline-actions"><button className="management-action edit-action" aria-label={`Edit record ${row.id}`} title="Edit" onClick={() => { setCreating(false); setEditor(row); }}><Pencil size={14} /></button><button className="management-action delete-action" aria-label={`Delete record ${row.id}`} title="Delete" onClick={() => void deleteRecord(row)}><Trash2 size={14} /></button></div></td></tr>)}
          </tbody></table>{!loading && !rows.length && <EmptyState text={isSuperadmin && !organizationId ? "Select an organization to view its records." : `No ${resource.title.toLowerCase()} found in this organization.`} />}{loading && <div className="table-loading"><span className="loader" />Loading {resource.title.toLowerCase()}…</div>}</div>
          <div className="management-footer"><span>{rows.length} records</span><span>Server-side organization scope and validation remain enforced.</span></div>
        </section>
      </div>
      {(creating || editor) && <div className="modal-backdrop" role="presentation" onMouseDown={(event) => { if (event.target === event.currentTarget) { setCreating(false); setEditor(null); } }}><form className="panel management-editor" aria-label={`${creating ? "Create" : "Edit"} ${resource.singular}`} onSubmit={(event) => void saveRecord(event)}><div className="panel-heading"><div><span className="eyebrow">{creating ? "NEW RECORD" : `RECORD #${editor?.id}`}</span><h2>{creating ? `Add ${resource.singular}` : `Edit ${resource.singular}`}</h2><p>{isSuperadmin ? `Organization ${organizationId} is the enforced data scope.` : "Changes are limited to your organization."}</p></div><button type="button" className="icon-button" aria-label="Close editor" onClick={() => { setCreating(false); setEditor(null); }}><X size={17} /></button></div><div className="form-grid management-form-grid">{fields.map((field) => <label key={field.name} className={field.type === "checkbox" ? "checkbox-field" : ""}>{field.label}{field.type === "checkbox" ? <input name={field.name} type="checkbox" defaultChecked={Boolean(fieldValue(field, editor))} /> : field.type === "select" ? <select name={field.name} required={field.required} defaultValue={String(fieldValue(field, editor))}>{!field.required && <option value="">— None —</option>}{optionsFor(field).map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}</select> : <input name={field.name} type={field.type ?? "text"} required={field.required} defaultValue={String(fieldValue(field, editor))} />}</label>)}</div><p className="management-form-hint">Choose related records from this organization. The server validates every relationship.</p>{error && <div className="form-error">{error}</div>}<div className="form-actions"><button type="button" className="secondary-button" onClick={() => { setCreating(false); setEditor(null); }}>Cancel</button><button className="primary-button" disabled={saving}>{saving ? "Saving…" : creating ? "Create record" : "Save changes"}</button></div></form></div>}
    </div>
  );
}

// Employee: own history + Check in / Check out buttons. Admin: live board of today's attendance with a status filter.
function AttendancePage({ user, notify }: { user: UserInfo; notify: (message: string) => void }) {
  const admin = isAdmin(user.role);
  const [rows, setRows] = useState<DataRow[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [filter, setFilter] = useState("all");
  const reload = useCallback(async () => {
    setLoading(true);
    try {
      setRows(await api<DataRow[]>(admin ? "/attendance/today" : "/attendance"));
      setError("");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Attendance could not be loaded.");
    } finally {
      setLoading(false);
    }
  }, [admin]);
  useEffect(() => { void reload(); }, [reload]);
  const filtered = rows.filter((row) => filter === "all" || row.status === filter);

  // POST /attendance/check-in or /attendance/check-out, then refresh the list.
  async function attendanceAction(action: "check-in" | "check-out") {
    setBusy(true);
    try {
      await post(`/attendance/${action}`, {});
      notify(action === "check-in" ? "You’re checked in. Have a great day!" : "You’re checked out for today.");
      await reload();
    } catch (reason) {
      notify(reason instanceof Error ? reason.message : "Attendance could not be updated.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="page-stack">
      <PageTitle eyebrow="TIME & PRESENCE" title="Attendance" subtitle={admin ? "Today’s attendance status for your organization." : "Your attendance history and daily check-in."} />
      {!admin && <div className="action-banner"><div className="banner-icon"><Clock3 size={20} /></div><div><strong>Ready to start your day?</strong><span>Check in or out to keep your attendance up to date.</span></div><div className="banner-actions"><button className="secondary-button" disabled={busy} onClick={() => void attendanceAction("check-in")}>Check in</button><button className="primary-button" disabled={busy} onClick={() => void attendanceAction("check-out")}>Check out</button></div></div>}
      {error && <div className="inline-error">{error}</div>}
      <section className="panel table-panel">
        <div className="table-toolbar"><div><h2>{admin ? "Today’s team" : "Attendance history"} <span className="count-pill">{rows.length}</span></h2><p>{admin ? "Live view of your active employees." : "Your recorded attendance entries."}</p></div><div className="toolbar-filters"><select aria-label="Filter attendance status" value={filter} onChange={(event) => setFilter(event.target.value)}><option value="all">All statuses</option><option value="present">Present</option><option value="late">Late</option><option value="absent">Absent</option><option value="not_checked_in">Not checked in</option></select><button className="icon-button refresh-button" onClick={() => void reload()} title="Refresh"><Activity size={16} /></button></div></div>
        <div className="table-scroll"><table><thead><tr>{admin ? <><th>EMPLOYEE</th><th>DEPARTMENT</th><th>POSITION</th><th>CHECK IN</th><th>CHECK OUT</th><th>STATUS</th></> : <><th>DATE</th><th>CHECK IN</th><th>CHECK OUT</th><th>HOURS</th><th>STATUS</th></>}</tr></thead><tbody>
          {filtered.map((row) => <tr key={String(row.id ?? row.employee_id)}>{admin ? <><td><div className="person-cell"><span className="avatar table-avatar">{initials(String(row.full_name ?? ""))}</span><strong>{display(row.full_name)}</strong></div></td><td>{display(row.department)}</td><td>{display(row.position)}</td><td>{timeLabel(row.check_in)}</td><td>{timeLabel(row.check_out)}</td><td><StatusBadge status={String(row.status ?? "not_checked_in")} /></td></> : <><td>{dateLabel(row.date)}</td><td>{timeLabel(row.check_in)}</td><td>{timeLabel(row.check_out)}</td><td>{display(row.work_hours)}</td><td><StatusBadge status={String(row.status ?? "present")} /></td></>}</tr>)}
        </tbody></table>{!loading && !filtered.length && <EmptyState text="No attendance records for this filter." />}{loading && <div className="table-loading"><span className="loader" />Loading attendance…</div>}</div>
      </section>
    </div>
  );
}

// Employee: request leave and see own requests. Admin: approve / reject pending requests of the organization.
function LeavesPage({ user, notify }: { user: UserInfo; notify: (message: string) => void }) {
  const admin = isAdmin(user.role);
  const [leaves, setLeaves] = useState<DataRow[]>([]);
  const [loading, setLoading] = useState(true);
  const [showForm, setShowForm] = useState(false);
  const [busyId, setBusyId] = useState<number | null>(null);
  const [filter, setFilter] = useState("all");
  const reload = useCallback(async () => {
    setLoading(true);
    try {
      setLeaves(await api<DataRow[]>("/leaves"));
    } catch (reason) {
      notify(reason instanceof Error ? reason.message : "Leave requests could not be loaded.");
    } finally {
      setLoading(false);
    }
  }, [notify]);
  useEffect(() => { void reload(); }, [reload]);
  const filtered = leaves.filter((leave) => filter === "all" || leave.status === filter);

  // PUT /leaves/{id}/approve or /reject.
  async function updateStatus(id: number, status: "approve" | "reject") {
    setBusyId(id);
    try {
      await api(`/leaves/${id}/${status}`, { method: "PUT" });
      notify(`Leave request ${status === "approve" ? "approved" : "rejected"}.`);
      await reload();
    } catch (reason) {
      notify(reason instanceof Error ? reason.message : "The leave request could not be updated.");
    } finally {
      setBusyId(null);
    }
  }

  return (
    <div className="page-stack">
      <PageTitle eyebrow="TIME OFF" title="Leave requests" subtitle={admin ? "Review and manage time-off requests from your team." : "Apply for time off and track your requests."} action={!admin ? <button className="primary-button" onClick={() => setShowForm((open) => !open)}><Plus size={16} /> Request leave</button> : undefined} />
      {showForm && <LeaveForm onCancel={() => setShowForm(false)} onCreated={async () => { setShowForm(false); notify("Your leave request has been submitted."); await reload(); }} />}
      <section className="panel table-panel">
        <div className="table-toolbar"><div><h2>{admin ? "Team requests" : "Your requests"} <span className="count-pill">{leaves.length}</span></h2><p>{admin ? "Leave requests within your organization." : "Your leave history and request status."}</p></div><div className="toolbar-filters"><select aria-label="Filter leave status" value={filter} onChange={(event) => setFilter(event.target.value)}><option value="all">All requests</option><option value="pending">Pending</option><option value="approved">Approved</option><option value="rejected">Rejected</option></select></div></div>
        <div className="table-scroll"><table><thead><tr>{admin && <th>EMPLOYEE</th>}<th>TYPE</th><th>DATES</th><th>REASON</th><th>STATUS</th>{admin && <th>ACTION</th>}</tr></thead><tbody>
          {filtered.map((leave) => <tr key={String(leave.id)}>{admin && <td><div className="person-cell"><span className="avatar table-avatar">{initials(String(leave.employee_name ?? "Employee"))}</span><strong>{display(leave.employee_name)}</strong><small>{display(leave.organization_name)}</small></div></td>}<td><span className="leave-type">{humanize(String(leave.leave_type ?? ""))}</span></td><td><span className="date-range">{dateLabel(leave.start_date)}<span>to</span>{dateLabel(leave.end_date)}</span></td><td className="reason-cell">{display(leave.reason)}</td><td><StatusBadge status={String(leave.status ?? "pending")} /></td>{admin && <td>{leave.status === "pending" ? <div className="inline-actions"><button className="approve-button" disabled={busyId === Number(leave.id)} onClick={() => void updateStatus(Number(leave.id), "approve")} aria-label="Approve leave"><Check size={15} /></button><button className="reject-button" disabled={busyId === Number(leave.id)} onClick={() => void updateStatus(Number(leave.id), "reject")} aria-label="Reject leave"><X size={15} /></button></div> : <span className="muted-text">Reviewed</span>}</td>}</tr>)}
        </tbody></table>{!loading && !filtered.length && <EmptyState text="No leave requests match your filter." />}{loading && <div className="table-loading"><span className="loader" />Loading leave requests…</div>}</div>
      </section>
    </div>
  );
}

// Small form to request leave (type, dates, reason).
function LeaveForm({ onCancel, onCreated }: { onCancel: () => void; onCreated: () => Promise<void> }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError("");
    const form = new FormData(event.currentTarget);
    try {
      await post("/leaves", {
        leave_type: form.get("leave_type"),
        start_date: form.get("start_date"),
        end_date: form.get("end_date"),
        reason: form.get("reason") || null,
      });
      await onCreated();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Your request could not be submitted.");
    } finally {
      setBusy(false);
    }
  }
  return <form className="panel leave-form" onSubmit={submit}><div className="panel-heading"><div><h2>Request time off</h2><p>Your request will be sent to your organization admin.</p></div><button type="button" className="icon-button" onClick={onCancel} aria-label="Close"><X size={17} /></button></div><div className="form-grid"><label>Leave type<select name="leave_type" required><option value="casual">Casual</option><option value="annual">Annual</option><option value="sick">Sick</option></select></label><label>Start date<input name="start_date" type="date" required /></label><label>End date<input name="end_date" type="date" required /></label><label className="form-wide">Reason<textarea name="reason" maxLength={300} rows={2} placeholder="Add a short note for your manager" /></label></div>{error && <div className="form-error">{error}</div>}<div className="form-actions"><button type="button" className="secondary-button" onClick={onCancel}>Cancel</button><button className="primary-button" disabled={busy}>{busy ? "Submitting…" : "Submit request"}</button></div></form>;
}

// Admin: department cards with team size, plus create / edit / delete.
function DepartmentsPage({ notify }: { notify: (message: string) => void }) {
  const [departments, setDepartments] = useState<DataRow[]>([]);
  const [employees, setEmployees] = useState<DataRow[]>([]);
  const [showForm, setShowForm] = useState(false);
  const [editing, setEditing] = useState<DataRow | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const reload = useCallback(async () => {
    setLoading(true);
    try {
      const [deps, people] = await Promise.all([api<DataRow[]>("/departments"), api<DataRow[]>("/employees")]);
      setDepartments(deps);
      setEmployees(people);
      setError("");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Departments could not be loaded.");
    } finally {
      setLoading(false);
    }
  }, []);
  useEffect(() => { void reload(); }, [reload]);
  // People per department, counted from the employee list.
  const counts = useMemo(() => {
    const result = new Map<number, number>();
    employees.forEach((employee) => {
      if (employee.department_id !== null && employee.department_id !== undefined) {
        const id = Number(employee.department_id);
        result.set(id, (result.get(id) ?? 0) + 1);
      }
    });
    return result;
  }, [employees]);
  // Create (POST) or update (PUT) a department.
  async function saveDepartment(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    try {
      const payload = { name: form.get("name"), description: form.get("description") || null };
      if (editing) await api(`/departments/${editing.id}`, { method: "PUT", body: JSON.stringify(payload) });
      else await post("/departments", payload);
      setEditing(null);
      setShowForm(false);
      notify(editing ? "Department updated." : "Department created.");
      await reload();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Department could not be created.");
    }
  }
  // Delete a department (the server refuses while it is still in use).
  async function deleteDepartment(department: DataRow) {
    if (!window.confirm(`Delete ${String(department.name)}?`)) return;
    try {
      await api(`/departments/${department.id}`, { method: "DELETE" });
      notify("Department deleted.");
      await reload();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Department could not be deleted.");
    }
  }
  return (
    <div className="page-stack">
      <PageTitle eyebrow="ORGANIZATION STRUCTURE" title="Departments" subtitle="Organize your teams and understand how your people are distributed." action={<button className="primary-button" onClick={() => { setEditing(null); setShowForm((open) => !open); }}><Plus size={16} /> Add department</button>} />
      {error && <div className="inline-error">{error}</div>}
      {showForm && <form className="panel quick-form" onSubmit={(event) => void saveDepartment(event)}><div className="form-grid"><label>Department name<input name="name" maxLength={100} placeholder="e.g. Product & Design" defaultValue={String(editing?.name ?? "")} required /></label><label>Description<input name="description" maxLength={300} placeholder="What this team does" defaultValue={String(editing?.description ?? "")} /></label></div><div className="form-actions"><button type="button" className="secondary-button" onClick={() => { setShowForm(false); setEditing(null); }}>Cancel</button><button className="primary-button">{editing ? "Save department" : "Create department"}</button></div></form>}
      <div className="department-grid">{departments.map((department, index) => <article className="panel department-card" key={String(department.id)}><div className={`department-card-icon fill-${index % 4}`}><Building2 size={20} /></div><div className="department-card-top"><span className="count-pill">{counts.get(Number(department.id)) ?? 0} people</span><span className="department-id">#{String(department.id)}</span></div><h2>{String(department.name)}</h2><p>{display(department.description)}</p><div className="department-card-footer"><span>Team size</span><strong>{counts.get(Number(department.id)) ?? 0}</strong></div><div className="form-actions"><button className="secondary-button" onClick={() => { setEditing(department); setShowForm(true); }}>Edit</button><button className="secondary-button" onClick={() => void deleteDepartment(department)}>Delete</button></div></article>)}</div>
      {!loading && !departments.length && <div className="panel"><EmptyState text="No departments yet. Add your first team to get started." /></div>}
      {loading && <div className="loading-card"><span className="loader" />Loading departments…</div>}
    </div>
  );
}

// AI chat. Sends the question to /agent/super/chat or /agent/org/chat and shows the answer, chart, map and data table.
function AssistantPage({ user }: { user: UserInfo }) {
  const [messages, setMessages] = useState<AgentMessage[]>([]);
  const [conversationId, setConversationId] = useState<string | null>(null);
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  // Superadmin only: the attached Excel/CSV (uploaded to the server but not saved to the database yet).
  const [attachment, setAttachment] = useState<Attachment | null>(null);
  const suggestions = user.role === "superadmin" ? superPromptExamples : promptExamples;
  const [examples, setExamples] = useState<Record<string, string[]>>({});
  useEffect(() => { api<Record<string, string[]>>("/agent/examples").then(setExamples).catch(() => setExamples({})); }, []);

  // Show the question plus a 'Thinking…' bubble, call the API, then replace the bubble with the real answer.
  async function send(text: string) {
    const question = text.trim();
    if (!question || busy) return;
    setDraft("");
    setError("");
    setMessages((current) => [...current, { role: "user", text: question }, { role: "assistant", text: "Thinking…" }]);
    setBusy(true);
    try {
      // The attachment is sent once (with the first message after attaching); the server remembers its id in the conversation.
      const result = await post<{ answer: string; data: DataRow[]; chart?: ChartData | null; map?: MapData | null; conversation_id: string; tools_used: string[]; accuracy?: Accuracy | null }>(
        user.role === "superadmin" ? "/agent/super/chat" : "/agent/org/chat",
        { message: question, conversation_id: conversationId, upload_id: attachment?.upload_id ?? null },
      );
      setAttachment(null);
      setConversationId(result.conversation_id);
      setMessages((current) => [...current.slice(0, -1), { role: "assistant", text: result.answer, rows: result.data, tools: result.tools_used, chart: result.chart, map: result.map, accuracy: result.accuracy }]);
    } catch (reason) {
      const message = reason instanceof ApiError ? reason.message : "Could not reach the assistant. Check the server and AI provider settings.";
      setMessages((current) => [...current.slice(0, -1), { role: "assistant", text: message }]);
      setError(message);
    } finally {
      setBusy(false);
    }
  }

  // Upload the chosen .xlsx/.csv to POST /agent/super/upload. The server only parses it and keeps it in memory; nothing is saved to the database.
  async function attachFile(file: File | undefined) {
    if (!file) return;
    setError("");
    const form = new FormData();
    form.append("file", file);
    try {
      setAttachment(await api<Attachment>("/agent/super/upload", { method: "POST", body: form }));
    } catch (reason) {
      setAttachment(null);
      setError(reason instanceof ApiError ? reason.message : "The file could not be uploaded.");
    }
  }

  // Save the sheet layout as a CSV file the superadmin can fill in Excel.
  function downloadTemplate() {
    const link = document.createElement("a");
    link.href = URL.createObjectURL(new Blob([importTemplate], { type: "text/csv" }));
    link.download = "attendance_import_template.csv";
    link.click();
    URL.revokeObjectURL(link.href);
  }

  // New conversation: forget the conversation id and the messages.
  function reset() {
    setAttachment(null);
    setMessages([]);
    setConversationId(null);
    setError("");
  }

  return (
    <div className="page-stack assistant-page">
      <PageTitle eyebrow="OMS INTELLIGENCE" title="AI assistant" subtitle={user.role === "superadmin" ? "Ask questions across all organizations." : `Ask questions about ${user.username ? "your organization" : "your team"}.`} action={<button className="secondary-button" onClick={reset}>New conversation</button>} />
      <div className="assistant-layout">
        <section className="panel assistant-chat">
          <div className="chat-toolbar"><div className="assistant-avatar"><Bot size={19} /></div><div><strong>{user.role === "superadmin" ? "Global OMS assistant" : "Organization assistant"}</strong><span><i className="online-dot" /> Connected to your scoped data</span></div><span className="read-only-pill"><ShieldCheck size={13} /> Read only</span></div>
          <div className="chat-messages">
            {!messages.length && <div className="chat-welcome"><div className="assistant-mark"><MessageSquareText size={25} /></div><h2>What can I help you find?</h2><p>Get answers from live OMS data. Your access scope is enforced by the server.</p>{Object.keys(examples).length ? Object.entries(examples).map(([group, items]) => <div key={group}><strong className="example-group">{group}</strong><div className="suggestion-grid">{items.map((prompt) => <button key={prompt} onClick={() => void send(prompt)} disabled={busy}>{prompt}<ArrowUpRight size={15} /></button>)}</div></div>) : <div className="suggestion-grid">{suggestions.map((prompt) => <button key={prompt} onClick={() => void send(prompt)} disabled={busy}>{prompt}<ArrowUpRight size={15} /></button>)}</div>}</div>}
            {messages.map((message, index) => <div className={`chat-message ${message.role}`} key={`${index}-${message.role}`}><span className="message-avatar">{message.role === "assistant" ? <Bot size={16} /> : initials(user.username)}</span><div className="message-content"><span className="message-author">{message.role === "assistant" ? "OMS assistant" : "You"}</span><div className="message-bubble">{message.text === "Thinking…" ? <span className="thinking"><i /><i /><i /></span> : message.text}</div>{message.chart && <Chart chart={message.chart} />}{message.map && <OfficeMap data={message.map} />}{Boolean(message.rows?.length) && <DataTable rows={message.rows ?? []} />}{message.role === "assistant" && message.accuracy && <AccuracyBadge accuracy={message.accuracy} />}{Boolean(message.tools?.length) && <div className="tool-chips">{[...new Set(message.tools)].map((tool) => <span key={tool}>{tool}</span>)}</div>}</div></div>)}
            <div id="chat-end" />
          </div>
          {error && <div className="chat-error">{error}</div>}
          {user.role === "superadmin" && <div className="attach-bar"><label className="secondary-button attach-button"><Paperclip size={14} /> Attach Excel / CSV<input type="file" accept=".xlsx,.csv" hidden disabled={busy} onChange={(event) => { void attachFile(event.target.files?.[0]); event.target.value = ""; }} /></label><button type="button" className="text-button" onClick={downloadTemplate}><Download size={13} /> Template</button>{attachment && <span className="attach-chip"><Paperclip size={12} />{attachment.filename} · {attachment.rows} rows<button type="button" aria-label="Remove attachment" onClick={() => setAttachment(null)}><X size={12} /></button></span>}</div>}
          <form className="chat-compose" onSubmit={(event) => { event.preventDefault(); void send(draft); }}><textarea value={draft} onChange={(event) => setDraft(event.target.value)} placeholder={attachment ? "Tell the assistant what to do with the attached file…" : "Ask a question about your organization…"} rows={1} maxLength={2000} onKeyDown={(event) => { if (event.key === "Enter" && !event.shiftKey) { event.preventDefault(); void send(draft); } }} /><button className="send-button" disabled={busy || !draft.trim()} aria-label="Send message"><ArrowUpRight size={18} /></button><span>AI can make mistakes. Verify important information.</span></form>
        </section>
        <aside className="assistant-aside"><div className="panel context-card"><span className="eyebrow dark-eyebrow">YOUR ACCESS</span><h3>{user.role === "superadmin" ? "Global workspace" : "Organization workspace"}</h3><p>{user.role === "superadmin" ? "You can ask questions across all registered organizations." : "Your assistant can only access data belonging to your organization."}</p><div className="context-divider" /><div className="context-detail"><ShieldCheck size={16} /><span>Organization scope is applied by the server</span></div><div className="context-detail"><Activity size={16} /><span>{user.role === "superadmin" ? "Changes are saved only after you confirm" : "Read-only data tools"}</span></div><div className="context-detail"><Activity size={16} /><span>Tool calls are recorded in activity logs</span></div></div><div className="assistant-tip"><div><CircleHelp size={17} /></div><p><strong>Try asking</strong><br />“Who has pending leave this week?” or “Show attendance by department.”</p></div></aside>
      </div>
    </div>
  );
}

// Rows returned by the AI tool: at most 7 columns and 12 rows are drawn under the answer.
// Small box under an assistant answer: the accuracy % and (when opened) the reasons behind it. It measures how well the answer is backed by
// the data the tools returned; it is an estimate, not a guarantee.
function AccuracyBadge({ accuracy }: { accuracy: Accuracy }) {
  const label = accuracy.percent === null ? "No data claims" : `Accuracy ${accuracy.percent}%`;
  return (
    <details className={`accuracy accuracy-${accuracy.level.replace("/", "")}`}>
      <summary>{label}{accuracy.percent !== null && <em> · {accuracy.level}</em>}</summary>
      <ul>{accuracy.reasons.map((reason) => <li key={reason}>{reason}</li>)}</ul>
      <small>Estimate of how well this answer is backed by database results, not a guarantee.</small>
    </details>
  );
}

function DataTable({ rows }: { rows: DataRow[] }) {
  const columns = [...new Set(rows.flatMap((row) => Object.keys(row)))].filter((key) => key !== "organization_id").slice(0, 7);
  return <div className="chat-data-table"><table><thead><tr>{columns.map((column) => <th key={column}>{humanize(column)}</th>)}</tr></thead><tbody>{rows.slice(0, 12).map((row, index) => <tr key={index}>{columns.map((column) => <td key={column}>{display(row[column])}</td>)}</tr>)}</tbody></table>{rows.length > 12 && <div className="table-note">Showing 12 of {rows.length} rows</div>}</div>;
}

// AI activity log (/agent/logs): who asked what and which tools ran.
function ActivityPage() {
  const [logs, setLogs] = useState<DataRow[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  useEffect(() => {
    api<DataRow[]>("/agent/logs?limit=100")
      .then(setLogs)
      .catch((reason: unknown) => setError(reason instanceof Error ? reason.message : "Activity could not be loaded."))
      .finally(() => setLoading(false));
  }, []);
  return (
    <div className="page-stack">
      <PageTitle eyebrow="AUDIT TRAIL" title="Agent activity" subtitle="Review AI conversations and read-only data tool calls." />
      {error && <div className="inline-error">{error}</div>}
      <section className="panel table-panel">
        <div className="table-toolbar"><div><h2>Recent activity <span className="count-pill">{logs.length}</span></h2><p>Latest 100 events, scoped to your access.</p></div><span className="read-only-pill"><ShieldCheck size={13} /> Audit log</span></div>
        <div className="table-scroll"><table><thead><tr><th>TIME</th><th>USER</th><th>AGENT</th><th>ACTIVITY</th><th>ROWS</th><th>RESULT</th></tr></thead><tbody>
          {logs.map((log) => <tr key={String(log.id)}><td>{log.created_at ? new Date(String(log.created_at)).toLocaleString() : "—"}</td><td><div className="person-cell"><span className="avatar table-avatar">{initials(String(log.username ?? "U"))}</span><span><strong>{display(log.username)}</strong><small>{humanize(String(log.role ?? ""))}</small></span></div></td><td><span className="agent-pill">{String(log.agent) === "super" ? "Global" : "Organization"}</span></td><td><div className="activity-detail"><strong>{display(log.tool)}</strong>{Boolean(log.arguments) && <details><summary>View details</summary><code>{String(log.arguments)}</code></details>}</div></td><td>{display(log.row_count)}</td><td>{log.error ? <StatusBadge status="error" /> : <StatusBadge status="success" />}</td></tr>)}
        </tbody></table>{loading && <div className="table-loading"><span className="loader" />Loading activity…</div>}{!loading && !logs.length && !error && <EmptyState text="Agent interactions will appear here." />}</div>
      </section>
    </div>
  );
}

// Change history (/audit-logs) with filters for organization, action and record type.
function AuditLogPage({ user }: { user: UserInfo }) {
  const [logs, setLogs] = useState<DataRow[]>([]);
  const [organizations, setOrganizations] = useState<DataRow[]>([]);
  const [organization, setOrganization] = useState("all");
  const [action, setAction] = useState("all");
  const [entity, setEntity] = useState("all");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    if (user.role === "superadmin") {
      api<DataRow[]>("/organizations").then(setOrganizations).catch((reason: unknown) => setError(reason instanceof Error ? reason.message : "Organizations could not be loaded."));
    }
  }, [user.role]);

  useEffect(() => {
    setLoading(true);
    const params = new URLSearchParams({ limit: "200" });
    if (organization !== "all") params.set("organization_id", organization);
    if (action !== "all") params.set("action", action);
    if (entity !== "all") params.set("entity_type", entity);
    api<DataRow[]>(`/audit-logs?${params}`)
      .then(setLogs)
      .catch((reason: unknown) => setError(reason instanceof Error ? reason.message : "Audit log could not be loaded."))
      .finally(() => setLoading(false));
  }, [organization, action, entity]);

  return <div className="page-stack"><PageTitle eyebrow="SECURITY & GOVERNANCE" title="Audit log" subtitle="Review organization, administrator, and employee changes." />
    {error && <div className="inline-error">{error}</div>}
    <section className="panel table-panel"><div className="table-toolbar"><div><h2>Recorded changes <span className="count-pill">{logs.length}</span></h2></div><div className="toolbar-filters">
      {user.role === "superadmin" && <select aria-label="Filter organization" value={organization} onChange={(event) => setOrganization(event.target.value)}><option value="all">All organizations</option>{organizations.map((org) => <option key={String(org.id)} value={String(org.id)}>{String(org.name)}</option>)}</select>}
      <select aria-label="Filter action" value={action} onChange={(event) => setAction(event.target.value)}><option value="all">All actions</option>{["create", "update", "deactivate", "reactivate"].map((value) => <option key={value}>{value}</option>)}</select>
      <select aria-label="Filter entity" value={entity} onChange={(event) => setEntity(event.target.value)}><option value="all">All records</option>{["organization", "admin", "employee", "employee_login"].map((value) => <option key={value}>{value.replace(/_/g, " ")}</option>)}</select>
    </div></div><div className="table-scroll"><table><thead><tr><th>WHEN</th><th>ACTOR</th><th>ORGANIZATION</th><th>ACTION</th><th>RECORD</th><th>DETAILS</th></tr></thead><tbody>{logs.map((log) => <tr key={String(log.id)}><td>{log.created_at ? new Date(String(log.created_at)).toLocaleString() : "—"}</td><td>{display(log.actor_name)}<small className="table-secondary">{display(log.actor_role)}</small></td><td>{display(organizations.find((org) => String(org.id) === String(log.organization_id))?.name ?? log.organization_id)}</td><td><StatusBadge status={String(log.action ?? "")} /></td><td>{humanize(String(log.entity_type ?? ""))} #{display(log.entity_id)}</td><td><details><summary>View</summary><code>{JSON.stringify(log.details ?? {})}</code></details></td></tr>)}</tbody></table>{loading && <div className="table-loading"><span className="loader" />Loading audit log…</div>}{!loading && !logs.length && <EmptyState text="No changes match these filters." />}</div></section>
  </div>;
}

// Who is signed in, and the organization they belong to.
function AccountPage({ user, logout }: { user: UserInfo; logout: () => void }) {
  const [organization, setOrganization] = useState<DataRow | null>(null);
  const [organizationError, setOrganizationError] = useState("");
  useEffect(() => {
    if (user.role !== "superadmin") {
      api<DataRow>("/organizations/me")
        .then((org) => { setOrganization(org); setOrganizationError(""); })
        .catch((reason: unknown) => setOrganizationError(reason instanceof Error ? reason.message : "Organization settings could not be loaded."));
    }
  }, [user.role]);
  return (
    <div className="page-stack">
      <PageTitle eyebrow="YOUR WORKSPACE" title="Account" subtitle="Your signed-in identity and organization settings." />
      <div className="account-grid">
        <section className="panel account-card"><div className="account-profile"><span className="avatar account-avatar">{initials(user.username)}</span><div><h2>{user.username}</h2><p>{humanize(user.role)} account</p></div><span className="active-account"><i /> Active</span></div><div className="account-fields"><div><span>Email address</span><strong>{user.email}</strong></div><div><span>Account ID</span><strong>#{user.id}</strong></div><div><span>Access role</span><strong>{humanize(user.role)}</strong></div></div><button className="secondary-button logout-button" onClick={logout}><LogOut size={16} /> Sign out</button></section>
        {user.role === "superadmin" ? <section className="panel organization-settings"><div className="metric-icon purple"><ShieldCheck size={19} /></div><h2>Global administrator</h2><p>This account has global visibility across the registered organization workspaces.</p><span className="scope-badge"><ShieldCheck size={14} /> Cross-organization access</span></section> :
          <section className="panel organization-settings"><div className="settings-title"><div><div className="metric-icon blue"><Building2 size={19} /></div><h2>Organization settings</h2></div></div>{organizationError && <div className="inline-error">{organizationError}</div>}<h2>{String(organization?.name ?? "Organization")}</h2><p>Organization-specific data is isolated from other workspaces.</p><div className="scope-badge"><ShieldCheck size={14} /> Private organization workspace</div></section>}
      </div>
    </div>
  );
}

// Standard page header (small label, title, subtitle, optional action button).
function PageTitle({ eyebrow, title, subtitle, action }: { eyebrow: string; title: string; subtitle: string; action?: ReactNode }) {
  return <div className="page-title-row"><div><div className="eyebrow dark-eyebrow">{eyebrow}</div><h1>{title}</h1><p>{subtitle}</p></div>{action && <div className="page-title-action">{action}</div>}</div>;
}

export default App;
