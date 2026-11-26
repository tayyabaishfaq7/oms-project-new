import { describe, expect, it } from "vitest";
import { allowedPages, isAdmin } from "./permissions";

// Unit tests for the role -> pages mapping.
describe("role-scoped navigation", () => {
  it("limits employees to personal pages", () => {
    expect(allowedPages("employee")).toEqual(["dashboard", "attendance", "leaves", "account"]);
    expect(isAdmin("employee")).toBe(false);
  });

  it("lets organization admins manage only their organization", () => {
    expect(allowedPages("admin")).toContain("activity");
    expect(allowedPages("admin")).toContain("employees");
    expect(allowedPages("admin")).toContain("manage");
    expect(isAdmin("admin")).toBe(true);
  });

  it("gives superadmins read-only organization and employee screens", () => {
    expect(allowedPages("superadmin")).toContain("organizations");
    expect(allowedPages("superadmin")).toContain("employees");
    expect(allowedPages("superadmin")).toContain("audit");
    expect(allowedPages("superadmin")).not.toContain("manage");
    expect(isAdmin("superadmin")).toBe(false);
  });
});
