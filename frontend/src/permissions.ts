// The three account types of the system.
export type Role = "superadmin" | "admin" | "employee";

// Every page the sidebar can open.
export type Page =
  | "dashboard"
  | "manage"
  | "organizations"
  | "employees"
  | "attendance"
  | "leaves"
  | "departments"
  | "assistant"
  | "activity"
  | "audit"
  | "tracking"
  | "account";

// Which pages each role may see. This only controls the MENU; the backend enforces the real permissions on every request.
export function allowedPages(role: Role): Page[] {
  if (role === "superadmin") return ["dashboard", "organizations", "employees", "audit", "assistant", "activity", "account"];
  if (role === "employee") return ["dashboard", "attendance", "leaves", "account"];
  return ["dashboard", "manage", "employees", "attendance", "leaves", "departments", "tracking", "assistant", "activity", "account"];
}

// True only for an organization admin (the superadmin is read-only on organization data).
export function isAdmin(role: Role): boolean {
  return role === "admin";
}
