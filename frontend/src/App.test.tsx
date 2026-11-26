import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import App from "./App";

// Fake /auth/me answers, one per role.
const profiles = {
  admin: {
    id: 2,
    organization_id: 1,
    username: "org_admin",
    email: "hr@example.test",
    role: "admin",
    is_active: true,
  },
  employee: {
    id: 7,
    organization_id: 1,
    username: "employee",
    email: "employee@example.test",
    role: "employee",
    is_active: true,
  },
  superadmin: {
    id: 1,
    organization_id: null,
    username: "superadmin",
    email: "superadmin@example.test",
    role: "superadmin",
    is_active: true,
  },
};

// Build a fake fetch Response with a JSON body.
function response(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

// Replace fetch() with a fake backend that answers the endpoints each role needs (no real server is started).
function mockApi(role: "admin" | "employee" | "superadmin", chatReply?: Record<string, unknown>) {
  const fetchMock = vi.fn(async (input: RequestInfo | URL, _init?: RequestInit) => {
    const url = String(input);
    if (url === "/auth/login") return response({ access_token: "test-access-token" });
    if (url === "/auth/me") return response(profiles[role]);
    if (url === "/organizations") return response([{ id: 42, name: "Scoped demo organization", is_active: true, employee_count: 3, admin_name: "Admin Person", admin_email: "admin@example.test" }]);
    if (url === "/organizations/42") return response({ id: 42, name: "Scoped demo organization", is_active: true, admin_name: "Admin Person", admin_email: "admin@example.test", metrics: { employees: 3, present_today: 1, late_today: 0, pending_leaves: 0, resigned: 1 } });
    if (url === "/superadmin/data/organizations") return response([{ id: 42, name: "Scoped demo organization" }]);
    if (url === "/dashboard/summary") return response({
      scope: role === "employee" ? "employee" : role === "superadmin" ? "all" : "organization",
      organization: "Test organization",
      organizations: role === "superadmin" ? [{ organization_id: 42, organization: "Scoped demo organization", employees: 3, active_employees: 2 }] : undefined,
      metrics: role === "employee"
        ? { days_present: 2, days_late: 0, pending_leaves: 0 }
        : { employees: 1, active_employees: 1, present_today: 1, late_today: 0, pending_leaves: 0 },
      attendance_by_status: [{ status: "present", count: 1 }],
      headcount_by_department: [],
      employee: role === "employee" ? { id: 1, full_name: "Test employee", email: profiles.employee.email, status: "active" } : undefined,
      recent_attendance: [],
    });
    if (url === "/agent/org/chat") return response(chatReply ?? {
      answer: "There is one teammate present today.",
      data: [{ full_name: "Test employee", status: "present" }],
      conversation_id: "conversation-1",
      tools_used: ["employees_present_today"],
    });
    return response([]);
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

async function signIn(role: "admin" | "employee" | "superadmin") {
  const user = userEvent.setup();
  render(<App />);
  await user.type(screen.getByLabelText("Email"), role === "admin" ? "admin@example.test" : role === "superadmin" ? "superadmin@example.test" : "employee@example.test");
  await user.type(screen.getByLabelText("Password"), "password123");
  await user.click(screen.getByRole("button", { name: "Sign in" }));
  if (role === "superadmin") await screen.findByRole("heading", { name: "Organizations" });
  else await screen.findByText(/Good day,/);
  return user;
}

// UI tests: render <App /> and click through it like a user.
describe("OMS application flows", () => {
  beforeEach(() => {
    sessionStorage.clear();
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  it("submits login credentials, loads the authenticated profile, and opens the dashboard", async () => {
    const fetchMock = mockApi("admin");
    const user = userEvent.setup();
    render(<App />);

    await user.type(screen.getByLabelText("Email"), "admin@example.test");
    await user.type(screen.getByLabelText("Password"), "password123");
    await user.click(screen.getByRole("button", { name: "Sign in" }));

    expect(await screen.findByText("Team members")).toBeTruthy();
    const loginCall = fetchMock.mock.calls.find(([url]) => url === "/auth/login");
    const profileCall = fetchMock.mock.calls.find(([url]) => url === "/auth/me");
    expect(loginCall?.[1]?.method).toBe("POST");
    expect(new Headers(profileCall?.[1]?.headers).get("Authorization")).toBe("Bearer test-access-token");
  });

  it("routes organization admins and employees to their role-based pages", async () => {
    mockApi("admin");
    await signIn("admin");
    expect(screen.getByRole("button", { name: "Employees" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Data management" })).toBeTruthy();
    expect(screen.getByRole("button", { name: /AI assistant/ })).toBeTruthy();

    cleanup();
    sessionStorage.clear();
    mockApi("employee");
    await signIn("employee");
    expect(screen.getByRole("button", { name: "Attendance" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Employees" })).toBeNull();
    expect(screen.queryByRole("button", { name: /AI assistant/ })).toBeNull();
  });

  it("opens organization-scoped CRUD menus and creates a shift from the management form", async () => {
    const fetchMock = mockApi("admin");
    const user = await signIn("admin");

    await user.click(screen.getByRole("button", { name: "Data management" }));
    expect(await screen.findByRole("heading", { name: "Data management" })).toBeTruthy();
    const crudMenu = screen.getByRole("navigation", { name: "CRUD operations" });
    expect(within(crudMenu).getByRole("button", { name: /Employees/ })).toBeTruthy();
    expect(within(crudMenu).getByRole("button", { name: /Designations/ })).toBeTruthy();
    expect(within(crudMenu).getByRole("button", { name: /Positions/ })).toBeTruthy();
    expect(within(crudMenu).getByRole("button", { name: /Users/ })).toBeTruthy();
    expect(within(crudMenu).getByRole("button", { name: /Attendance/ })).toBeTruthy();
    await user.click(within(crudMenu).getByRole("button", { name: /Shifts/ }));
    await user.click(screen.getByRole("button", { name: "Add shift" }));
    await user.type(screen.getByLabelText("Shift name"), "Early shift");
    await user.type(screen.getByLabelText("Start time"), "08:00");
    await user.type(screen.getByLabelText("End time"), "16:00");
    await user.click(screen.getByRole("button", { name: "Create record" }));

    await waitFor(() => expect(fetchMock.mock.calls.some(([url, init]) =>
      url === "/shifts" && init?.method === "POST" &&
      JSON.parse(String(init.body)).name === "Early shift",
    )).toBe(true));
  });

  it("shows required employee fields in the organization admin add form", async () => {
    mockApi("admin");
    const user = await signIn("admin");
    await user.click(screen.getByRole("button", { name: "Employees" }));
    await user.click(await screen.findByRole("button", { name: "Add employee" }));
    expect((screen.getByLabelText("Full name") as HTMLInputElement).required).toBe(true);
    expect((screen.getByLabelText("Email") as HTMLInputElement).required).toBe(true);
    expect((screen.getByLabelText("Position") as HTMLSelectElement).required).toBe(true);
    expect(screen.getByRole("dialog", { name: "Add employee" })).toBeTruthy();
  });

  it("keeps superadmin employee access read-only and offers organization drill-down", async () => {
    const fetchMock = mockApi("superadmin");
    const user = await signIn("superadmin");
    expect(screen.queryByRole("button", { name: "Data management" })).toBeNull();
    expect(screen.getByRole("button", { name: "Organizations" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Employees" })).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "Organizations" }));
    expect(await screen.findByRole("button", { name: "Scoped demo organization" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Edit" })).toBeNull();
    await user.click(screen.getByRole("button", { name: "Scoped demo organization" }));
    expect(await screen.findByText(/Admin Person/)).toBeTruthy();
    expect(fetchMock.mock.calls.some(([url]) => String(url) === "/organizations/42")).toBe(true);
  });

  it("sends an assistant question and renders its answer, data and tool name", async () => {
    mockApi("admin");
    const user = await signIn("admin");

    await user.click(screen.getByRole("button", { name: /AI assistant/ }));
    await user.click(screen.getByRole("button", { name: "Who is present today?" }));

    expect(await screen.findByText("There is one teammate present today.")).toBeTruthy();
    expect(screen.getByText("Test employee")).toBeTruthy();
    expect(screen.getByText("employees_present_today")).toBeTruthy();
    await waitFor(() => expect(screen.getByRole("heading", { name: "AI assistant" })).toBeTruthy());
  });
});
