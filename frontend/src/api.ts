// An error that carries the HTTP status, so screens can show the server's message (the backend's `detail`).
export class ApiError extends Error {
  status: number;

  constructor(message: string, status: number) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

// The JWT is kept in memory here and added to every request. App.tsx also keeps a copy in sessionStorage.
let token: string | null = null;
// Function to call on a 401 answer (App.tsx passes `logout`, so an expired token returns the user to the login page).
let unauthorizedHandler: (() => void) | null = null;

// Store (or clear) the token used by api().
export function setToken(value: string | null): void {
  token = value;
}

// Register the 401 handler.
export function onUnauthorized(handler: (() => void) | null): void {
  unauthorizedHandler = handler;
}

// The ONE function every screen uses to call the backend: adds the token, sets JSON headers when needed,
// turns error responses into ApiError, and returns the parsed JSON (or undefined for 204 No Content).
export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  if (token) headers.set("Authorization", `Bearer ${token}`);
  // Do not force JSON for form posts (login) and file uploads (CSV); the browser sets their content type itself.
  if (init.body && !(init.body instanceof URLSearchParams) && !(init.body instanceof FormData)) {
    headers.set("Content-Type", "application/json");
  }

  // VITE_API_BASE_URL is empty by default: same origin (Vite proxy in dev, FastAPI in production).
  const response = await fetch(`${import.meta.env.VITE_API_BASE_URL ?? ""}${path}`, { ...init, headers });
  if (response.status === 401) {
    unauthorizedHandler?.();
  }
  if (!response.ok) {
    const body = await response.json().catch(() => ({})) as { detail?: string };
    throw new ApiError(body.detail || `Request failed (${response.status})`, response.status);
  }
  if (response.status === 204) return undefined as T;
  return response.json() as Promise<T>;
}

// Shortcut for POST with a JSON body.
export function post<T>(path: string, body: unknown): Promise<T> {
  return api<T>(path, { method: "POST", body: JSON.stringify(body) });
}
