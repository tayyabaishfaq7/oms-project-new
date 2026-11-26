import { FormEvent, ReactNode, useCallback, useEffect, useMemo, useState } from "react";
import { api, onUnauthorized, post, setToken } from "./api";

type User = { id: number; full_name: string; email: string; role: "superadmin" | "librarian" | "student"; library_id: number | null; must_change_password?: boolean };
type Page<T> = { items: T[]; total: number };
type Book = { id: number; title: string; isbn: string; publisher?: string; year?: number; price: number; category?: string; authors: { id: number; name: string }[]; availability: { available: number; total: number; label: string } };
type Member = { id: number; full_name: string; roll_no: string; department: string; semester: number; status: string; active_loans: number; unpaid_fines: number };
type Loan = { id: number; barcode: string; book_title: string; member_id: number; member_name: string; roll_no: string; due_date: string; status: string; overdue_days: number; fine_accrued: number; renew_count: number };
type Fine = { id: number; member_name: string; book_title: string; amount: number; reason: string; status: string };
type Reservation = { id: number; book_title: string; member_name: string; status: string; position: number | null; ready_until: string | null };
type ChatResponse = { conversation_id: string; answer: string; accuracy: number; confirmations: { confirmation_token: string; action: string; details: Record<string, unknown> }[] };
type Section = "Overview" | "Catalog" | "Members" | "Circulation" | "Reservations" | "Fines" | "Assistant";

const sections: Section[] = ["Overview", "Catalog", "Members", "Circulation", "Reservations", "Fines", "Assistant"];
const initialToken = sessionStorage.getItem("library-token");

function money(value: number): string {
  return new Intl.NumberFormat("en-PK", { style: "currency", currency: "PKR", maximumFractionDigits: 0 }).format(value);
}

export default function LibraryApp() {
  const [token, setTokenState] = useState<string | null>(initialToken);
  const [user, setUser] = useState<User | null>(null);
  const [section, setSection] = useState<Section>("Overview");
  const [books, setBooks] = useState<Book[]>([]);
  const [members, setMembers] = useState<Member[]>([]);
  const [loans, setLoans] = useState<Loan[]>([]);
  const [reservations, setReservations] = useState<Reservation[]>([]);
  const [fines, setFines] = useState<Fine[]>([]);
  const [query, setQuery] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const [messages, setMessages] = useState<{ role: "assistant" | "user"; text: string; confirmation?: ChatResponse["confirmations"][number] }[]>([]);
  const canManage = user?.role === "librarian";

  const logout = useCallback(() => {
    sessionStorage.removeItem("library-token");
    setTokenState(null);
    setUser(null);
    setToken(null);
  }, []);

  useEffect(() => {
    setToken(token);
    onUnauthorized(logout);
    return () => onUnauthorized(null);
  }, [token, logout]);

  const refresh = useCallback(async () => {
    if (!token) return;
    setBusy(true);
    try {
      const [catalog, loanPage, finePage, reservationPage] = await Promise.all([
        api<Page<Book>>("/api/books?page=1&page_size=100"),
        api<Page<Loan>>("/api/loans?page=1&page_size=100"),
        api<Page<Fine>>("/api/fines?page=1&page_size=100"),
        api<Page<Reservation>>("/api/reservations?page=1&page_size=100"),
      ]);
      setBooks(catalog.items);
      setLoans(loanPage.items);
      setFines(finePage.items);
      setReservations(reservationPage.items);
      if (user?.role !== "student") {
        const memberPage = await api<Page<Member>>("/api/members?page=1&page_size=100");
        setMembers(memberPage.items);
      }
    } catch (error) {
      setNotice(error instanceof Error ? error.message : "Unable to load library data.");
    } finally {
      setBusy(false);
    }
  }, [token, user?.role]);

  useEffect(() => {
    if (!token) return;
    api<User>("/api/auth/me").then(setUser).catch(() => logout());
  }, [token, logout]);

  useEffect(() => {
    if (user) void refresh();
  }, [user, refresh]);

  const visibleBooks = useMemo(() => books.filter((book) =>
    `${book.title} ${book.isbn} ${book.authors.map((author) => author.name).join(" ")}`.toLowerCase().includes(query.toLowerCase())
  ), [books, query]);

  async function signIn(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setBusy(true);
    setNotice("");
    try {
      const result = await post<{ access_token: string; user: User }>("/api/auth/login", {
        email: form.get("email"), password: form.get("password"),
      });
      sessionStorage.setItem("library-token", result.access_token);
      setTokenState(result.access_token);
      setUser(result.user);
    } catch (error) {
      setNotice(error instanceof Error ? error.message : "Sign in failed.");
    } finally {
      setBusy(false);
    }
  }

  async function changePassword(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    try {
      const updated = await post<User>("/api/auth/change-password", {
        current_password: form.get("current_password"), new_password: form.get("new_password"),
      });
      setUser(updated);
      setNotice("");
    } catch (error) {
      setNotice(error instanceof Error ? error.message : "Password change failed.");
    }
  }

  async function submitAction(event: FormEvent<HTMLFormElement>, endpoint: string, fields: string[]) {
    event.preventDefault();
    const formElement = event.currentTarget;
    const form = new FormData(formElement);
    const body = Object.fromEntries(fields.filter((name) => String(form.get(name) ?? "").trim()).map((name) => [name, form.get(name)]));
    try {
      await post(endpoint, body);
      setNotice("Saved successfully.");
      formElement.reset();
      await refresh();
    } catch (error) {
      setNotice(error instanceof Error ? error.message : "The change could not be saved.");
    }
  }

  async function sendQuestion(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const question = String(form.get("question") ?? "").trim();
    if (!question) return;
    setMessages((items) => [...items, { role: "user", text: question }]);
    event.currentTarget.reset();
    try {
      const result = await post<ChatResponse>("/api/agent/chat", { question });
      setMessages((items) => [
        ...items,
        { role: "assistant", text: `${result.answer}\n\nGrounding score: ${Math.round(result.accuracy * 100)}%` },
        ...result.confirmations.map((confirmation) => ({
          role: "assistant" as const, text: `Review requested action: ${confirmation.action}`,
          confirmation,
        })),
      ]);
    } catch (error) {
      setMessages((items) => [...items, { role: "assistant", text: error instanceof Error ? error.message : "Assistant unavailable." }]);
    }
  }

  async function confirmAction(confirmation: ChatResponse["confirmations"][number]) {
    try {
      await post("/api/agent/actions/confirm", { confirmation_token: confirmation.confirmation_token });
      setMessages((items) => [...items, { role: "assistant", text: "Confirmed and completed. The library data is refreshed." }]);
      await refresh();
    } catch (error) {
      setNotice(error instanceof Error ? error.message : "This action could not be confirmed.");
    }
  }

  async function reserveBook(bookId: number) {
    try {
      await post("/api/reservations", { book_id: bookId });
      setNotice("Your reservation was added to the queue.");
      await refresh();
    } catch (error) {
      setNotice(error instanceof Error ? error.message : "Reservation failed.");
    }
  }

  async function renewLoan(loanId: number) {
    try {
      await post(`/api/loans/${loanId}/renew`, {});
      setNotice("Loan renewed.");
      await refresh();
    } catch (error) {
      setNotice(error instanceof Error ? error.message : "Renewal failed.");
    }
  }

  if (!token || !user || user.must_change_password) {
    return <main className="login-shell">
      <section className="login-card">
        <div className="brand-mark">L</div>
        <p className="eyebrow">LIBRARY OPERATIONS</p>
        <h1>{user?.must_change_password ? "Choose a new password." : "Welcome back."}</h1>
        <p className="muted">{user?.must_change_password ? "Update your temporary password to continue." : "Sign in to your library workspace."}</p>
        <form className="form-stack" onSubmit={user?.must_change_password ? changePassword : signIn}>
          {user?.must_change_password ? <>
            <label>Temporary password<input name="current_password" type="password" autoComplete="current-password" required /></label>
            <label>New password<input name="new_password" type="password" autoComplete="new-password" minLength={12} required /></label>
          </> : <>
            <label>Email address<input name="email" type="email" autoComplete="username" required placeholder="you@library.org" /></label>
            <label>Password<input name="password" type="password" autoComplete="current-password" required placeholder="Your password" /></label>
          </>}
          {notice && <p className="error">{notice}</p>}
          <button className="primary-button" disabled={busy}>{user?.must_change_password ? "Update password" : busy ? "Signing in..." : "Sign in"} <span>→</span></button>
        </form>
        <p className="login-foot">Secure access for library staff and members</p>
      </section>
    </main>;
  }

  const activeLoans = loans.filter((loan) => loan.status === "active");
  const overdue = activeLoans.filter((loan) => loan.overdue_days > 0);
  const unpaid = fines.filter((fine) => fine.status === "unpaid").reduce((sum, fine) => sum + fine.amount, 0);

  return <div className="workspace">
    <aside className="sidebar">
      <div className="brand"><div className="brand-mark">L</div><div><strong>Leafline</strong><small>LIBRARY SYSTEM</small></div></div>
      <div className="side-label">WORKSPACE</div>
      <nav>{sections.filter((item) => item !== "Members" || user.role !== "student").map((item) =>
        <button key={item} className={`nav-item ${section === item ? "selected" : ""}`} onClick={() => setSection(item)}>
          <span className="nav-icon">{({ Overview: "⌂", Catalog: "▤", Members: "♙", Circulation: "⇄", Reservations: "◷", Fines: "◇", Assistant: "✳" } as Record<Section, string>)[item]}</span>{item}
        </button>
      )}</nav>
      <div className="sidebar-bottom">
        <div className="help-card"><span>✦</span><strong>Need a hand?</strong><small>Ask the library assistant about policies or your books.</small><button onClick={() => setSection("Assistant")}>Open assistant →</button></div>
        <div className="profile"><div className="avatar">{user.full_name.slice(0, 1).toUpperCase()}</div><div className="profile-copy"><strong>{user.full_name}</strong><small>{user.role}</small></div><button aria-label="Sign out" className="logout" onClick={logout}>↗</button></div>
      </div>
    </aside>
    <main className="main-panel">
      <header className="topbar"><div><p className="eyebrow">{user.role === "student" ? "MEMBER PORTAL" : "LIBRARY WORKSPACE"}</p><h1>{section}</h1></div>
        <div className="top-actions"><span className="status-dot">● <b>All systems normal</b></span><button className="icon-button" aria-label="Refresh" onClick={() => void refresh()}>↻</button><div className="avatar small">{user.full_name.slice(0, 1).toUpperCase()}</div></div>
      </header>
      {notice && <div className="notice" role="status">{notice}<button onClick={() => setNotice("")}>×</button></div>}
      {busy && <div className="loading-bar" />}
      {section === "Overview" && <section className="content">
        <div className="welcome-row"><div><h2>Good day, {user.full_name.split(" ")[0]} <span>✦</span></h2><p>Here’s what’s happening at your library today.</p></div><button className="quiet-button" onClick={() => void refresh()}>↻ &nbsp; Refresh data</button></div>
        <div className="metric-grid">
          <Metric label="CATALOG TITLES" value={books.length} icon="▤" accent="blue" note="Across this collection" />
          <Metric label="ACTIVE LOANS" value={activeLoans.length} icon="⇄" accent="green" note="Currently checked out" />
          <Metric label="OVERDUE" value={overdue.length} icon="◷" accent="amber" note="Need staff attention" />
          <Metric label="UNPAID FINES" value={money(unpaid)} icon="◇" accent="violet" note="Outstanding balance" />
        </div>
        <div className="overview-grid">
          <Panel title="Recent circulation" subtitle="Latest loans across your library"><LoanTable loans={loans.slice(0, 6)} /></Panel>
          <Panel title="Quick actions" subtitle="Common library tasks"><div className="quick-list">
            <QuickAction icon="＋" title="Add a new title" desc="Grow your library catalog" onClick={() => setSection("Catalog")} />
            <QuickAction icon="⇄" title="Issue or return" desc="Manage book circulation" onClick={() => setSection("Circulation")} />
            <QuickAction icon="✳" title="Ask the assistant" desc="Get answers from library data" onClick={() => setSection("Assistant")} />
          </div></Panel>
        </div>
      </section>}
      {section === "Catalog" && <section className="content">
        <div className="section-tools"><div><h2>Library catalog</h2><p>Search and manage titles in your collection.</p></div><input className="search-input" value={query} onChange={(event) => setQuery(event.target.value)} placeholder="⌕  Search titles, ISBN, authors..." />
          {canManage && <button className="primary-button compact" onClick={() => document.getElementById("add-book")?.scrollIntoView({ behavior: "smooth" })}>＋ Add title</button>}</div>
        <div className="book-grid">{visibleBooks.map((book) => <article className="book-card" key={book.id}><div className="book-cover"><span>{book.title.slice(0, 1).toUpperCase()}</span><small>{book.category ?? "GENERAL"}</small></div><div className="book-info"><div className="book-heading"><h3>{book.title}</h3><span className={`availability ${book.availability.available ? "in-stock" : "out-stock"}`}>{book.availability.label}</span></div><p>{book.authors.map((author) => author.name).join(", ") || "Author not listed"}</p><div className="book-meta"><span>ISBN {book.isbn}</span><b>{book.availability.available}/{book.availability.total} available</b></div>{user.role === "student" && !book.availability.available && <button className="text-button" onClick={() => void reserveBook(book.id)}>Join reservation queue</button>}</div></article>)}</div>
        {canManage && <Panel title="Add a catalog title" subtitle="Create the bibliographic record; add physical copies in Circulation."><form id="add-book" className="inline-form" onSubmit={(event) => void submitAction(event, "/api/books", ["title", "isbn", "publisher", "year", "price", "description"])}><input name="title" placeholder="Book title" required /><input name="isbn" placeholder="ISBN" required /><input name="publisher" placeholder="Publisher" /><input name="year" type="number" placeholder="Year" /><input name="price" type="number" min="0" placeholder="Price (PKR)" /><button className="primary-button compact">Save title</button></form></Panel>}
      </section>}
      {section === "Members" && <section className="content"><div className="section-tools"><div><h2>Members</h2><p>Borrower profiles and account standing.</p></div><input className="search-input" placeholder="Search name or roll number" value={query} onChange={(event) => setQuery(event.target.value)} /></div>
        <Panel title="Member directory" subtitle={`${members.length} members in view`}><div className="table-wrap"><table><thead><tr><th>MEMBER</th><th>ROLL NO.</th><th>DEPARTMENT</th><th>LOANS</th><th>FINES</th><th>STATUS</th></tr></thead><tbody>{members.filter((m) => `${m.full_name} ${m.roll_no}`.toLowerCase().includes(query.toLowerCase())).map((m) => <tr key={m.id}><td><strong>{m.full_name}</strong></td><td>{m.roll_no}</td><td>{m.department}</td><td>{m.active_loans}</td><td>{money(m.unpaid_fines)}</td><td><span className="pill">{m.status}</span></td></tr>)}</tbody></table></div></Panel>
        {canManage && <Panel title="Register a member" subtitle="A login address generates a one-time temporary password."><form className="inline-form" onSubmit={(event) => void submitAction(event, "/api/members", ["roll_no", "full_name", "department", "semester", "phone", "login_email"])}><input name="roll_no" placeholder="Roll number" required /><input name="full_name" placeholder="Full name" required /><input name="department" placeholder="Department" required /><input name="semester" type="number" placeholder="Semester" required /><input name="login_email" type="email" placeholder="Login email (optional)" /><button className="primary-button compact">Add member</button></form></Panel>}
      </section>}
      {section === "Circulation" && <section className="content"><div className="section-tools"><div><h2>Circulation desk</h2><p>Check books out and record returns.</p></div></div>
        {canManage && <div className="form-grid"><Panel title="Issue a book" subtitle="Assign an available copy to a member."><form className="form-stack" onSubmit={(event) => void submitAction(event, "/api/loans/issue", ["member_id", "barcode"])}><label>Member<select name="member_id" required defaultValue=""><option value="" disabled>Select member</option>{members.map((m) => <option value={m.id} key={m.id}>{m.full_name} — {m.roll_no}</option>)}</select></label><label>Copy barcode<input name="barcode" placeholder="e.g. CEN-0001-1" required /></label><button className="primary-button">Issue book →</button></form></Panel><Panel title="Return a book" subtitle="Late fines and reservation holds are calculated automatically."><form className="form-stack" onSubmit={(event) => void submitAction(event, "/api/loans/return", ["barcode"])}><label>Copy barcode<input name="barcode" placeholder="Scan or enter barcode" required /></label><button className="primary-button">Record return →</button></form></Panel></div>}
        <Panel title="Loan register" subtitle="Active and historical circulation records"><LoanTable loans={loans} canRenew={user.role === "student"} onRenew={(id) => void renewLoan(id)} /></Panel>
      </section>}
      {section === "Reservations" && <section className="content"><div className="section-tools"><div><h2>Reservations</h2><p>First-in, first-out holds on unavailable books.</p></div></div>{canManage && <Panel title="Place a reservation" subtitle="Reserve a title for a member."><form className="inline-form" onSubmit={(event) => void submitAction(event, "/api/reservations", ["book_id", "member_id"])}><select name="book_id" required defaultValue=""><option value="" disabled>Choose title</option>{books.map((b) => <option key={b.id} value={b.id}>{b.title}</option>)}</select><select name="member_id" required defaultValue=""><option value="" disabled>Choose member</option>{members.map((m) => <option key={m.id} value={m.id}>{m.full_name}</option>)}</select><button className="primary-button compact">Reserve title</button></form></Panel>}
        <Panel title="Queue activity" subtitle={`${reservations.length} reservations`}><div className="table-wrap"><table><thead><tr><th>TITLE</th><th>MEMBER</th><th>QUEUE</th><th>STATUS</th><th>HOLD UNTIL</th></tr></thead><tbody>{reservations.map((item) => <tr key={item.id}><td><strong>{item.book_title}</strong></td><td>{item.member_name}</td><td>{item.position ? `#${item.position}` : "—"}</td><td><span className="pill">{item.status}</span></td><td>{item.ready_until ?? "—"}</td></tr>)}</tbody></table></div></Panel>
      </section>}
      {section === "Fines" && <section className="content"><div className="section-tools"><div><h2>Fines & payments</h2><p>Amounts are calculated by circulation rules.</p></div></div><Panel title="Fine register" subtitle={`${fines.filter((fine) => fine.status === "unpaid").length} unpaid fines · ${money(unpaid)} outstanding`}><div className="table-wrap"><table><thead><tr><th>MEMBER</th><th>TITLE</th><th>REASON</th><th>AMOUNT</th><th>STATUS</th>{canManage && <th>ACTION</th>}</tr></thead><tbody>{fines.map((fine) => <tr key={fine.id}><td><strong>{fine.member_name}</strong></td><td>{fine.book_title}</td><td>{fine.reason}</td><td>{money(fine.amount)}</td><td><span className="pill">{fine.status}</span></td>{canManage && <td>{fine.status === "unpaid" && <button className="text-button" onClick={() => void api(`/api/fines/${fine.id}/pay`, { method: "POST" }).then(refresh).catch((error) => setNotice(error.message))}>Record payment</button>}</td>}</tr>)}</tbody></table></div></Panel></section>}
      {section === "Assistant" && <section className="content assistant-content"><div className="assistant-intro"><div className="assistant-orb">✳</div><h2>Your library, in conversation.</h2><p>Ask about catalog availability, borrowing rules, reservations, and your library account.</p></div><div className="chat-card"><div className="chat-top"><div><strong>Library assistant</strong><small>Connected to authorized library data</small></div><span className="online">● ONLINE</span></div><div className="chat-messages">{messages.length === 0 && <div className="starter"><strong>Try asking</strong><button onClick={() => setMessages([{ role: "user", text: "What books are available?" }])}>“What books are available?”</button><button onClick={() => setMessages([{ role: "user", text: "What is the borrowing policy?" }])}>“What is the borrowing policy?”</button></div>}{messages.map((message, index) => <div className={`message ${message.role}`} key={index}><div>{message.text}{message.confirmation && <button className="primary-button compact confirm-button" onClick={() => void confirmAction(message.confirmation!)}>Confirm this action</button>}</div></div>)}</div><form className="chat-form" onSubmit={(event) => void sendQuestion(event)}><input name="question" placeholder="Ask a question about your library..." autoComplete="off" /><button className="primary-button" aria-label="Send message">↑</button></form><small className="chat-note">AI responses can be inaccurate. Confirm every action before it is performed.</small></div></section>}
      <footer className="footer">LEAFLINE LIBRARY MANAGEMENT <span>·</span> Secure, scoped library services</footer>
    </main>
  </div>;
}

function Metric({ label, value, icon, accent, note }: { label: string; value: string | number; icon: string; accent: string; note: string }) {
  return <article className="metric-card"><div className={`metric-icon ${accent}`}>{icon}</div><span className="metric-label">{label}</span><strong className="metric-value">{value}</strong><small>{note}</small></article>;
}

function Panel({ title, subtitle, children }: { title: string; subtitle: string; children: ReactNode }) {
  return <section className="panel"><div className="panel-head"><div><h3>{title}</h3><p>{subtitle}</p></div></div>{children}</section>;
}

function LoanTable({ loans, canRenew = false, onRenew }: { loans: Loan[]; canRenew?: boolean; onRenew?: (loanId: number) => void }) {
  return <div className="table-wrap"><table><thead><tr><th>TITLE / COPY</th><th>MEMBER</th><th>DUE DATE</th><th>STATUS</th>{canRenew && <th>ACTION</th>}</tr></thead><tbody>{loans.map((loan) => <tr key={loan.id}><td><strong>{loan.book_title}</strong><small>{loan.barcode}</small></td><td>{loan.member_name}<small>{loan.roll_no}</small></td><td>{loan.due_date}</td><td><span className={`pill ${loan.overdue_days ? "warning" : ""}`}>{loan.overdue_days ? `${loan.overdue_days} days overdue` : loan.status}</span></td>{canRenew && <td>{loan.status === "active" && loan.renew_count < 2 && <button className="text-button" onClick={() => onRenew?.(loan.id)}>Renew</button>}</td>}</tr>)}{loans.length === 0 && <tr><td colSpan={canRenew ? 5 : 4} className="empty-row">No circulation records yet.</td></tr>}</tbody></table></div>;
}

function QuickAction({ icon, title, desc, onClick }: { icon: string; title: string; desc: string; onClick: () => void }) {
  return <button className="quick-action" onClick={onClick}><span>{icon}</span><div><strong>{title}</strong><small>{desc}</small></div><b>→</b></button>;
}
