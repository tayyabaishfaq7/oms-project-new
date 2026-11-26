export type Role = "superadmin" | "admin" | "employee";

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
  | "account";

export function allowedPages(role: Role): Page[] {
  if (role === "superadmin") return ["dashboard", "organizations", "employees", "audit", "assistant", "activity", "account"];
  if (role === "employee") return ["dashboard", "attendance", "leaves", "account"];
  return ["dashboard", "manage", "employees", "attendance", "leaves", "departments", "assistant", "activity", "account"];
}

export function isAdmin(role: Role): boolean {
  return role === "admin";
}
