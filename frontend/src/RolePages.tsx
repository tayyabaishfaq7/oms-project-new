import { FormEvent, ReactNode, useEffect, useMemo, useState } from "react";
import { ArrowLeft, Download, Plus, Search, X } from "lucide-react";
import { api, post } from "./api";

// Generic table row from the API.
type Row = Record<string, unknown>;
type Notify = (message: string) => void;

// Empty values show '—'.
function text(value: unknown): string {
  return value === null || value === undefined || value === "" ? "—" : String(value);
}

// Date only (no time) in the browser's format.
function dateLabel(value: unknown): string {
  if (!value) return "—";
  const date = new Date(`${String(value).slice(0, 10)}T12:00:00`);
  return Number.isNaN(date.getTime()) ? String(value) : date.toLocaleDateString();
}

// Coloured status pill (see .status-* in styles.css).
function Status({ value }: { value: unknown }) {
  const status = String(value ?? "active");
  return <span className={`status-badge status-${status.toLowerCase()}`}><i />{status}</span>;
}

// Export the visible employees as a CSV file, built in the browser (no server call). Quotes are escaped so commas in names are safe.
function csvDownload(rows: Row[]) {
  const keys = ["full_name", "email", "organization_name", "department_name", "position_title", "designation_title", "manager_name", "shift_name", "status", "hire_date"];
  const quote = (value: unknown) => `"${String(value ?? "").replace(/"/g, '""')}"`;
  const content = [keys.map(quote).join(","), ...rows.map((row) => keys.map((key) => quote(row[key])).join(","))].join("\r\n");
  const url = URL.createObjectURL(new Blob([content], { type: "text/csv;charset=utf-8" }));
  const link = document.createElement("a");
  link.href = url;
  link.download = "oms-employees.csv";
  link.click();
  URL.revokeObjectURL(url);
}

// SUPERADMIN: list organizations, open one (details + its employees), create an organization with its first admin,
// assign/replace an admin, or deactivate an organization.
export function OrganizationsPage({ notify }: { notify: Notify }) {
  const [organizations, setOrganizations] = useState<Row[]>([]);
  const [selected, setSelected] = useState<number | null>(null);
  const [detail, setDetail] = useState<Row | null>(null);
  const [employees, setEmployees] = useState<Row[]>([]);
  const [profile, setProfile] = useState<Row | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [adding, setAdding] = useState(false);
  const [assigning, setAssigning] = useState<number | null>(null);

  // GET /organizations.
  async function loadOrganizations() {
    setLoading(true);
    try {
      setOrganizations(await api<Row[]>("/organizations"));
      setError("");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Organizations could not be loaded.");
    } finally {
      setLoading(false);
    }
  }

  // Load one organization's detail numbers and its employees in parallel.
  async function openOrganization(id: number) {
    setSelected(id);
    setLoading(true);
    try {
      const [organization, people] = await Promise.all([
        api<Row>(`/organizations/${id}`),
        api<Row[]>(`/employees?organization_id=${id}`),
      ]);
      setDetail(organization);
      setEmployees(people);
      setError("");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Organization details could not be loaded.");
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => { void loadOrganizations(); }, []);

  // POST /organizations (organization + first admin with a temporary password).
  async function createOrganization(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    try {
      await post("/organizations", {
        name: form.get("name"),
        admin_name: form.get("admin_name"),
        admin_email: form.get("admin_email"),
        temporary_password: form.get("temporary_password"),
      });
      setAdding(false);
      notify("Organization and initial admin created.");
      await loadOrganizations();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Organization could not be created.");
    }
  }

  // POST /organizations/{id}/admins (replace_existing confirms replacing the current admin).
  async function assignAdmin(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (assigning === null) return;
    const form = new FormData(event.currentTarget);
    try {
      await post(`/organizations/${assigning}/admins`, {
        full_name: form.get("full_name"),
        email: form.get("email"),
        temporary_password: form.get("temporary_password"),
        replace_existing: true,
      });
      notify("Organization admin assigned.");
      setAssigning(null);
      await loadOrganizations();
      if (selected === assigning) await openOrganization(assigning);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Admin could not be assigned.");
    }
  }

  // PUT /organizations/{id} with is_active=false (blocks every login of that organization).
  async function deactivateOrganization(organization: Row) {
    if (!window.confirm(`Deactivate ${String(organization.name)}?`)) return;
    try {
      await api(`/organizations/${organization.id}`, { method: "PUT", body: JSON.stringify({ is_active: false }) });
      notify("Organization deactivated.");
      await loadOrganizations();
      if (selected === Number(organization.id)) setDetail((current) => current ? { ...current, is_active: false } : current);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Organization could not be deactivated.");
    }
  }

  if (selected !== null && detail) {
    const metrics = (detail.metrics ?? {}) as Row;
    return <div className="page-stack">
      <button className="secondary-button" onClick={() => { setSelected(null); setDetail(null); }}><ArrowLeft size={16} /> Organizations</button>
      <div className="welcome-row"><div><div className="eyebrow dark-eyebrow">ORGANIZATION</div><h1>{text(detail.name)}</h1><p>Admin: {text(detail.admin_name)} · {text(detail.admin_email)}</p></div><Status value={detail.is_active ? "active" : "inactive"} /></div>
      <section className="metric-grid metric-grid-three">
        {["employees", "present_today", "late_today", "pending_leaves", "resigned"].map((key) => <article className="metric-card" key={key}><div className="metric-title">{key.replace(/_/g, " ")}</div><div className="metric-value">{text(metrics[key] ?? 0)}</div></article>)}
      </section>
      <section className="panel table-panel"><div className="table-toolbar"><div><h2>Employees <span className="count-pill">{employees.length}</span></h2><p>Read-only organization directory.</p></div></div>
        <div className="table-scroll"><table><thead><tr><th>EMPLOYEE</th><th>DEPARTMENT</th><th>POSITION</th><th>MANAGER</th><th>HIRE DATE</th><th>STATUS</th></tr></thead><tbody>
          {employees.map((person) => <tr key={String(person.id)}><td><button className="text-button" onClick={() => setProfile(person)}>{text(person.full_name)}</button><small className="table-secondary">{text(person.email)}</small></td><td>{text(person.department_name)}</td><td>{text(person.position_title)}</td><td>{text(person.manager_name)}</td><td>{dateLabel(person.hire_date)}</td><td><Status value={person.status} /></td></tr>)}
        </tbody></table>{!loading && !employees.length && <div className="empty-state"><p>No employees in this organization.</p></div>}</div>
      </section>
      {profile && <div className="role-modal-backdrop" role="presentation" onClick={() => setProfile(null)}><section className="panel role-modal" role="dialog" aria-modal="true" aria-label="Employee profile" onClick={(event) => event.stopPropagation()}><button className="icon-button role-modal-close" onClick={() => setProfile(null)} aria-label="Close"><X size={18} /></button><h2>{text(profile.full_name)}</h2><p>{text(profile.email)}</p>{["organization_name", "department_name", "position_title", "designation_title", "manager_name", "shift_name", "shift_start_time", "shift_end_time", "status", "hire_date"].map((field) => <p key={field}><strong>{field.replace(/_/g, " ")}:</strong> {field === "hire_date" ? dateLabel(profile[field]) : text(profile[field])}</p>)}</section></div>}
    </div>;
  }

  return <div className="page-stack">
    <PageHeading title="Organizations" subtitle="Manage organizations and their administrator accounts." action={<button className="primary-button" onClick={() => setAdding(true)}><Plus size={16} /> Add organization</button>} />
    {error && <div className="inline-error">{error}</div>}
    <section className="panel table-panel"><div className="table-scroll"><table><thead><tr><th>ORGANIZATION</th><th>ADMIN</th><th>EMPLOYEES</th><th>STATUS</th><th>ACTIONS</th></tr></thead><tbody>
      {organizations.map((organization) => <tr key={String(organization.id)}><td><button className="text-button" onClick={() => void openOrganization(Number(organization.id))}>{text(organization.name)}</button></td><td>{text(organization.admin_name)}<small className="table-secondary">{text(organization.admin_email)}</small></td><td>{text(organization.employee_count)}</td><td><Status value={organization.is_active ? "active" : "inactive"} /></td><td><button className="secondary-button compact-button" onClick={() => setAssigning(Number(organization.id))}>Assign/Replace admin</button> <button className="secondary-button compact-button" disabled={!organization.is_active} onClick={() => void deactivateOrganization(organization)}>Deactivate</button></td></tr>)}
    </tbody></table>{loading && <div className="table-loading">Loading organizations…</div>}{!loading && !organizations.length && <div className="empty-state"><p>No organizations yet.</p></div>}</div></section>
    {adding && <Modal title="Add organization" onClose={() => setAdding(false)}><form className="form-grid" onSubmit={(event) => void createOrganization(event)}><label>Organization name<input name="name" required maxLength={150} /></label><label>Admin full name<input name="admin_name" required maxLength={150} /></label><label>Admin email<input name="admin_email" type="email" required /></label><label>Temporary password<input name="temporary_password" type="password" minLength={12} required /></label><div className="form-actions form-wide"><button type="button" className="secondary-button" onClick={() => setAdding(false)}>Cancel</button><button className="primary-button">Create organization</button></div></form></Modal>}
    {assigning !== null && <Modal title="Assign or replace admin" onClose={() => setAssigning(null)}><form className="form-grid" onSubmit={(event) => void assignAdmin(event)}><label>Admin full name<input name="full_name" required maxLength={150} /></label><label>Admin email<input name="email" type="email" required /></label><label>Temporary password<input name="temporary_password" type="password" minLength={12} required /></label><div className="form-actions form-wide"><button type="button" className="secondary-button" onClick={() => setAssigning(null)}>Cancel</button><button className="primary-button">Assign admin</button></div></form></Modal>}
  </div>;
}

// SUPERADMIN: read-only directory of all employees with filters, search, sorting, paging and CSV export.
export function AllEmployeesPage() {
  const [organizations, setOrganizations] = useState<Row[]>([]);
  const [rows, setRows] = useState<Row[]>([]);
  const [organization, setOrganization] = useState("all");
  const [department, setDepartment] = useState("all");
  const [status, setStatus] = useState("all");
  const [search, setSearch] = useState("");
  const [sort, setSort] = useState("full_name");
  const [page, setPage] = useState(0);
  const [error, setError] = useState("");
  const pageSize = 15;

  useEffect(() => {
    api<Row[]>("/organizations").then(setOrganizations).catch((reason: unknown) => setError(reason instanceof Error ? reason.message : "Organizations could not be loaded."));
    api<Row[]>("/employees?limit=500").then(setRows).catch((reason: unknown) => setError(reason instanceof Error ? reason.message : "Employees could not be loaded."));
  }, []);

  const departments = useMemo(() => [...new Set(rows.map((row) => String(row.department_name ?? "")).filter(Boolean))].sort(), [rows]);
  // Apply filters + search + sorting in the browser, then page through the result.
  const visible = useMemo(() => rows.filter((row) =>
    (organization === "all" || String(row.organization_id) === organization) &&
    (department === "all" || String(row.department_name ?? "") === department) &&
    (status === "all" || String(row.status) === status) &&
    `${row.full_name ?? ""} ${row.email ?? ""}`.toLowerCase().includes(search.toLowerCase()),
  ).sort((a, b) => String(a[sort] ?? "").localeCompare(String(b[sort] ?? ""))), [rows, organization, department, status, search, sort]);
  const pageRows = visible.slice(page * pageSize, (page + 1) * pageSize);

  return <div className="page-stack"><PageHeading title="All employees" subtitle="Read-only employee directory across all organizations." action={<button className="secondary-button" onClick={() => csvDownload(visible)}><Download size={16} /> Export CSV</button>} />
    {error && <div className="inline-error">{error}</div>}
    <section className="panel table-panel"><div className="table-toolbar"><div><h2>Employee directory <span className="count-pill">{visible.length}</span></h2></div><div className="toolbar-filters"><div className="search-box"><Search size={16} /><input aria-label="Search employees" placeholder="Search name or email" value={search} onChange={(event) => { setSearch(event.target.value); setPage(0); }} /></div><select aria-label="Filter organization" value={organization} onChange={(event) => setOrganization(event.target.value)}><option value="all">All organizations</option>{organizations.map((org) => <option key={String(org.id)} value={String(org.id)}>{String(org.name)}</option>)}</select><select aria-label="Filter department" value={department} onChange={(event) => setDepartment(event.target.value)}><option value="all">All departments</option>{departments.map((name) => <option key={name}>{name}</option>)}</select><select aria-label="Filter status" value={status} onChange={(event) => setStatus(event.target.value)}><option value="all">All statuses</option><option value="active">Active</option><option value="resigned">Resigned</option><option value="terminated">Terminated</option></select><select aria-label="Sort employees" value={sort} onChange={(event) => setSort(event.target.value)}><option value="full_name">Sort by name</option><option value="organization_name">Sort by organization</option><option value="hire_date">Sort by hire date</option></select></div></div>
      <div className="table-scroll"><table><thead><tr><th>EMPLOYEE</th><th>ORGANIZATION</th><th>DEPARTMENT</th><th>POSITION</th><th>DESIGNATION</th><th>MANAGER</th><th>SHIFT</th><th>HIRE DATE</th><th>STATUS</th></tr></thead><tbody>{pageRows.map((person) => <tr key={String(person.id)}><td>{text(person.full_name)}<small className="table-secondary">{text(person.email)}</small></td><td>{text(person.organization_name)}</td><td>{text(person.department_name)}</td><td>{text(person.position_title)}</td><td>{text(person.designation_title)}</td><td>{text(person.manager_name)}</td><td>{person.shift_name ? `${text(person.shift_name)} (${text(person.shift_start_time)}–${text(person.shift_end_time)})` : "—"}</td><td>{dateLabel(person.hire_date)}</td><td><Status value={person.status} /></td></tr>)}</tbody></table>{!pageRows.length && <div className="empty-state"><p>No employees match these filters.</p></div>}</div>
      <div className="table-toolbar"><span>{visible.length ? `${page * pageSize + 1}–${Math.min((page + 1) * pageSize, visible.length)} of ${visible.length}` : "0 results"}</span><div className="form-actions"><button className="secondary-button" disabled={page === 0} onClick={() => setPage((value) => value - 1)}>Previous</button><button className="secondary-button" disabled={(page + 1) * pageSize >= visible.length} onClick={() => setPage((value) => value + 1)}>Next</button></div></div>
    </section>
  </div>;
}

// ADMIN: add, edit, deactivate and reactivate employees of the organization.
export function AdminEmployeesPage({ notify }: { notify: Notify }) {
  const [employees, setEmployees] = useState<Row[]>([]);
  const [departments, setDepartments] = useState<Row[]>([]);
  const [positions, setPositions] = useState<Row[]>([]);
  const [designations, setDesignations] = useState<Row[]>([]);
  const [shifts, setShifts] = useState<Row[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [editor, setEditor] = useState<Row | null>(null);
  const [creating, setCreating] = useState(false);
  const [search, setSearch] = useState("");
  const [departmentFilter, setDepartmentFilter] = useState("all");
  const [statusFilter, setStatusFilter] = useState("all");
  const [sort, setSort] = useState("full_name");
  const [page, setPage] = useState(0);
  const pageSize = 15;

  // Load employees and all reference lists (departments, positions, designations, shifts) at once.
  async function reload() {
    setLoading(true);
    try {
      const [people, deps, roles, titles, workshifts] = await Promise.all([
        api<Row[]>("/employees?limit=500"), api<Row[]>("/departments"), api<Row[]>("/positions"),
        api<Row[]>("/designations"), api<Row[]>("/shifts"),
      ]);
      setEmployees(people); setDepartments(deps); setPositions(roles); setDesignations(titles); setShifts(workshifts); setError("");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Employee records could not be loaded.");
    } finally { setLoading(false); }
  }
  useEffect(() => { void reload(); }, []);

  // POST (create) or PUT (edit) an employee.
  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const payload: Row = {};
    ["full_name", "email", "phone", "hire_date", "temporary_password"].forEach((key) => {
      const value = form.get(key);
      if (value) payload[key] = value;
    });
    ["department_id", "position_id", "designation_id", "shift_id", "manager_id"].forEach((key) => {
      const value = form.get(key);
      payload[key] = value ? Number(value) : null;
    });
    const selectedPosition = positions.find((position) => String(position.id) === String(payload.position_id));
    payload.department_id = selectedPosition?.department_id ? Number(selectedPosition.department_id) : null;
    try {
      if (creating) await post("/employees", payload);
      else if (editor) {
        payload.status = form.get("status");
        await api(`/employees/${editor.id}`, { method: "PUT", body: JSON.stringify(payload) });
      }
      notify(creating ? "Employee added." : "Employee updated.");
      setCreating(false); setEditor(null); await reload();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Employee could not be saved.");
    }
  }

  // DELETE /employees/{id} = soft delete (history is kept).
  async function deactivate(person: Row) {
    if (!window.confirm(`Resign and deactivate ${String(person.full_name)}? Attendance and leave history will be kept.`)) return;
    try {
      await api(`/employees/${person.id}`, { method: "DELETE" });
      notify("Employee deactivated. History has been retained.");
      await reload();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Employee could not be deactivated.");
    }
  }

  // POST /employees/{id}/reactivate.
  async function reactivate(person: Row) {
    try {
      await api(`/employees/${person.id}/reactivate`, { method: "POST" });
      notify("Employee reactivated.");
      await reload();
    } catch (reason) { setError(reason instanceof Error ? reason.message : "Employee could not be reactivated."); }
  }

  const activeOptions = employees.filter((person) => person.status === "active");
  const visible = employees.filter((person) =>
    (departmentFilter === "all" || String(person.department_name ?? "") === departmentFilter) &&
    (statusFilter === "all" || String(person.status) === statusFilter) &&
    `${person.full_name ?? ""} ${person.email ?? ""}`.toLowerCase().includes(search.toLowerCase()),
  ).sort((a, b) => String(a[sort] ?? "").localeCompare(String(b[sort] ?? "")));
  const pageRows = visible.slice(page * pageSize, (page + 1) * pageSize);
  const departmentNames = [...new Set(employees.map((person) => String(person.department_name ?? "")).filter(Boolean))].sort();
  return <div className="page-stack"><PageHeading title="Employees" subtitle="Manage employee profiles and employment status." action={<button className="primary-button" onClick={() => { setEditor(null); setCreating(true); }}><Plus size={16} /> Add employee</button>} />
    {error && <div className="inline-error">{error}</div>}
    <section className="panel table-panel"><div className="table-toolbar"><div><h2>Employee directory <span className="count-pill">{visible.length}</span></h2><p>Search, filter, and manage your organization’s people.</p></div><div className="toolbar-filters"><div className="search-box"><Search size={16} /><input aria-label="Search employees" placeholder="Search name or email" value={search} onChange={(event) => { setSearch(event.target.value); setPage(0); }} /></div><select aria-label="Filter department" value={departmentFilter} onChange={(event) => { setDepartmentFilter(event.target.value); setPage(0); }}><option value="all">All departments</option>{departmentNames.map((name) => <option key={name}>{name}</option>)}</select><select aria-label="Filter status" value={statusFilter} onChange={(event) => { setStatusFilter(event.target.value); setPage(0); }}><option value="all">All statuses</option><option value="active">Active</option><option value="resigned">Resigned</option><option value="terminated">Terminated</option></select><select aria-label="Sort employees" value={sort} onChange={(event) => setSort(event.target.value)}><option value="full_name">Sort by name</option><option value="hire_date">Sort by hire date</option></select></div></div><div className="table-scroll"><table><thead><tr><th>EMPLOYEE</th><th>DEPARTMENT</th><th>POSITION</th><th>DESIGNATION</th><th>MANAGER</th><th>SHIFT</th><th>HIRE DATE</th><th>STATUS</th><th>ACTIONS</th></tr></thead><tbody>{pageRows.map((person) => <tr key={String(person.id)}><td>{text(person.full_name)}<small className="table-secondary">{text(person.email)}</small></td><td>{text(person.department_name)}</td><td>{text(person.position_title)}</td><td>{text(person.designation_title)}</td><td>{text(person.manager_name)}</td><td>{person.shift_name ? `${text(person.shift_name)} (${text(person.shift_start_time)}–${text(person.shift_end_time)})` : "—"}</td><td>{dateLabel(person.hire_date)}</td><td><Status value={person.status} /></td><td>{person.is_deleted ? <button className="secondary-button compact-button" onClick={() => void reactivate(person)}>Reactivate</button> : <><button className="secondary-button compact-button" onClick={() => { setCreating(false); setEditor(person); }}>Edit</button>{person.status === "active" ? <button className="secondary-button compact-button" onClick={() => void deactivate(person)}>Resign</button> : <button className="secondary-button compact-button" onClick={() => void reactivate(person)}>Reactivate</button>}</>}</td></tr>)}</tbody></table>{loading && <div className="table-loading">Loading employees…</div>}{!loading && !pageRows.length && <div className="empty-state"><p>No employees match these filters.</p></div>}</div><div className="table-toolbar"><span>{visible.length ? `${page * pageSize + 1}–${Math.min((page + 1) * pageSize, visible.length)} of ${visible.length}` : "0 results"}</span><div className="form-actions"><button className="secondary-button" disabled={page === 0} onClick={() => setPage((value) => value - 1)}>Previous</button><button className="secondary-button" disabled={(page + 1) * pageSize >= visible.length} onClick={() => setPage((value) => value + 1)}>Next</button></div></div></section>
    {(creating || editor) && <Modal title={creating ? "Add employee" : "Edit employee"} onClose={() => { setCreating(false); setEditor(null); }}><form className="form-grid" onSubmit={(event) => void save(event)}>
      <label>Full name<input name="full_name" required defaultValue={String(editor?.full_name ?? "")} /></label>
      <label>Email<input name="email" type="email" required defaultValue={String(editor?.email ?? "")} /></label>
      <label>Phone<input name="phone" defaultValue={String(editor?.phone ?? "")} /></label>
      <label>Department<select name="department_id" defaultValue={String(editor?.department_id ?? "")}><option value="">Organization-wide</option>{departments.map((row) => <option key={String(row.id)} value={String(row.id)}>{String(row.name)}</option>)}</select></label>
      <label>Position<select name="position_id" required defaultValue={String(editor?.position_id ?? "")}><option value="">Select position</option>{positions.map((row) => <option key={String(row.id)} value={String(row.id)}>{String(row.title)}</option>)}</select></label>
      <label>Designation<select name="designation_id" defaultValue={String(editor?.designation_id ?? "")}><option value="">None</option>{designations.map((row) => <option key={String(row.id)} value={String(row.id)}>{String(row.title)}</option>)}</select></label>
      <label>Shift<select name="shift_id" defaultValue={String(editor?.shift_id ?? "")}><option value="">None</option>{shifts.map((row) => <option key={String(row.id)} value={String(row.id)}>{String(row.name)} ({String(row.start_time)}–{String(row.end_time)})</option>)}</select></label>
      <label>Manager<select name="manager_id" defaultValue={String(editor?.manager_id ?? "")}><option value="">No manager</option>{activeOptions.filter((row) => row.id !== editor?.id).map((row) => <option key={String(row.id)} value={String(row.id)}>{String(row.full_name)}</option>)}</select></label>
      <label>Hire date<input name="hire_date" type="date" required defaultValue={String(editor?.hire_date ?? "")} /></label>
      {creating && <label>Temporary password (optional)<input name="temporary_password" type="password" minLength={12} /><small>Leave blank to allow the pre-added employee to register with this email.</small></label>}
      {!creating && <label>Status<select name="status" defaultValue={String(editor?.status ?? "active")}><option value="active">Active</option><option value="resigned">Resigned</option><option value="terminated">Terminated</option></select></label>}
      <div className="form-actions form-wide"><button type="button" className="secondary-button" onClick={() => { setCreating(false); setEditor(null); }}>Cancel</button><button className="primary-button">{creating ? "Add employee" : "Save changes"}</button></div>
    </form></Modal>}
  </div>;
}

// Page header used by the pages in this file.
function PageHeading({ title, subtitle, action }: { title: string; subtitle: string; action?: ReactNode }) {
  return <div className="welcome-row"><div><div className="eyebrow dark-eyebrow">WORKSPACE</div><h1>{title}</h1><p>{subtitle}</p></div>{action}</div>;
}

// Pop-up dialog; clicking the dark background closes it.
function Modal({ title, onClose, children }: { title: string; onClose: () => void; children: ReactNode }) {
  return <div className="role-modal-backdrop" role="presentation" onClick={onClose}><section className="panel role-modal" role="dialog" aria-modal="true" aria-label={title} onClick={(event) => event.stopPropagation()}><div className="panel-heading"><h2>{title}</h2><button className="icon-button" onClick={onClose} aria-label="Close"><X size={18} /></button></div>{children}</section></div>;
}
