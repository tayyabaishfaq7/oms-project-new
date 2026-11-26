import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import LibraryApp from "./LibraryApp";
import { setToken } from "./api";

function jsonResponse(body: unknown): Response {
  return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
}

describe("library application", () => {
  afterEach(() => {
    cleanup();
    sessionStorage.clear();
    setToken(null);
    vi.unstubAllGlobals();
  });

  it("authenticates through the API wrapper and opens the scoped library dashboard", async () => {
    const user = userEvent.setup();
    const profile = { id: 1, full_name: "Library Admin", email: "librarian@example.test",
      role: "librarian", library_id: 1 };
    const fetchMock = vi.fn(async (input: RequestInfo | URL, _init?: RequestInit) => {
      const path = String(input);
      if (path === "/api/auth/login") return jsonResponse({ access_token: "library-token", user: profile });
      if (path === "/api/auth/me") return jsonResponse(profile);
      return jsonResponse({ items: [], total: 0, page: 1, page_size: 100, unpaid_total: 0 });
    });
    vi.stubGlobal("fetch", fetchMock);
    render(<LibraryApp />);

    await user.type(screen.getByLabelText("Email address"), profile.email);
    await user.type(screen.getByLabelText("Password"), "password123");
    await user.click(screen.getByRole("button", { name: /Sign in/ }));

    expect(await screen.findByText("Good day, Library")).toBeTruthy();
    expect(screen.getByText("CATALOG TITLES")).toBeTruthy();
    expect(fetchMock.mock.calls.some(([path]) => path === "/api/books?page=1&page_size=100")).toBe(true);
    expect(new Headers(fetchMock.mock.calls.find(([path]) => path === "/api/auth/me")?.[1]?.headers)
      .get("Authorization")).toBe("Bearer library-token");
  });
});
