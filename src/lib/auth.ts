export type UserRole = "agent" | "supervisor" | "admin";

export interface AuthUser {
  id: string;
  name: string;
  email: string;
  role: UserRole;
}

export interface LoginPayload {
  email: string;
  password: string;
}

export interface SignupPayload {
  name: string;
  companyName?: string;
  companyDescription?: string;
  email: string;
  phoneNumber?: string;
  country?: string;
  password: string;
  role?: UserRole;
}

export interface AuthSuccessResponse {
  token: string;
  user: AuthUser;
}

export interface SignupSuccessResponse {
  success: boolean;
  message: string;
}

type BackendAuthResponse = {
  token?: string;
  access_token?: string;
  token_type?: string;
  user: AuthUser;
};

export const AUTH_TOKEN_KEY = "echoai_token";
export const AUTH_USER_KEY = "echoai_user";
const TOKEN_COOKIE_KEY = "echoai_token";
const BROWSER_MARKER = "browser-session:";

const ROLE_ACCESS = {
  "/agent": ["agent", "supervisor", "admin"],
  "/dashboard": ["agent", "supervisor", "admin"],
  "/supervisor": ["supervisor", "admin"],
  "/admin": ["admin"],
} as const;

export function getDefaultRouteForRole(role: UserRole) {
  switch (role) {
    case "admin":
      return "/admin";
    case "supervisor":
      return "/supervisor";
    case "agent":
    default:
      return "/dashboard";
  }
}

export function getAllowedRolesForPath(pathname: string): UserRole[] | null {
  const match = Object.entries(ROLE_ACCESS).find(([prefix]) => pathname.startsWith(prefix));
  return match ? [...match[1]] : null;
}

export function canAccessPath(pathname: string, role: UserRole) {
  const allowedRoles = getAllowedRolesForPath(pathname);
  return allowedRoles ? allowedRoles.includes(role) : true;
}

function base64UrlDecode(value: string) {
  const normalized = value.replace(/-/g, "+").replace(/_/g, "/");
  const padding = normalized.length % 4 === 0 ? "" : "=".repeat(4 - (normalized.length % 4));
  const encoded = normalized + padding;

  if (typeof globalThis.atob === "function") {
    return globalThis.atob(encoded);
  }

  if (typeof Buffer !== "undefined") {
    return Buffer.from(encoded, "base64").toString("utf8");
  }

  return "";
}

export function decodeJwtPayload(token: string): Record<string, unknown> | null {
  try {
    const [, payload] = token.split(".");

    if (!payload) {
      return null;
    }

    return JSON.parse(base64UrlDecode(payload));
  } catch {
    return null;
  }
}

export function decodeRoleFromToken(token: string): UserRole | null {
  const payload = decodeJwtPayload(token);
  const role = payload?.role;

  return role === "agent" || role === "supervisor" || role === "admin" ? role : null;
}

export function isTokenExpired(token: string) {
  const payload = decodeJwtPayload(token);
  const exp = typeof payload?.exp === "number" ? payload.exp : null;

  if (!exp) {
    return false;
  }

  return Date.now() >= exp * 1000;
}

export function persistAuthSession(token: string, user: AuthUser) {
  if (typeof window === "undefined") {
    return;
  }

  window.localStorage.removeItem(AUTH_TOKEN_KEY);
  window.localStorage.setItem(AUTH_USER_KEY, JSON.stringify(user));
  window.localStorage.setItem(BROWSER_MARKER, token);
  document.cookie = `${TOKEN_COOKIE_KEY}=; path=/; max-age=0; samesite=lax`;
}

export function authRequestHeaders(token?: string | null): Record<string, string> {
  return token && !token.startsWith(BROWSER_MARKER)
    ? { Authorization: `Bearer ${token}` }
    : { "X-EchoAI-Browser": "1" };
}

export function clearAuthSession() {
  if (typeof window === "undefined") {
    return;
  }

  const token = getStoredAuthToken();
  if (token) {
    void fetch("/api/auth/logout", {
      method: "POST", headers: authRequestHeaders(token), keepalive: true,
    }).catch(() => {});
  }
  window.localStorage.removeItem(AUTH_TOKEN_KEY);
  window.localStorage.removeItem(BROWSER_MARKER);
  window.localStorage.removeItem(AUTH_USER_KEY);
  document.cookie = `${TOKEN_COOKIE_KEY}=; path=/; max-age=0; samesite=lax`;
}

export function getStoredAuthToken() {
  if (typeof window === "undefined") {
    return null;
  }

  return window.localStorage.getItem(BROWSER_MARKER) ?? window.localStorage.getItem(AUTH_TOKEN_KEY);
}

export function getStoredAuthUser(): AuthUser | null {
  if (typeof window === "undefined") {
    return null;
  }

  const raw = window.localStorage.getItem(AUTH_USER_KEY);

  if (!raw) {
    return null;
  }

  try {
    return JSON.parse(raw) as AuthUser;
  } catch {
    return null;
  }
}

export function getStoredSessionRole(): UserRole | null {
  const token = getStoredAuthToken();
  if (token?.startsWith(BROWSER_MARKER)) return getStoredAuthUser()?.role ?? null;

  if (!token || isTokenExpired(token)) {
    return null;
  }

  return decodeRoleFromToken(token);
}

async function parseError(response: Response) {
  try {
    const body = (await response.json()) as { message?: string; error?: string; detail?: string };
    return body.message || body.error || body.detail || "Authentication request failed.";
  } catch {
    return "Authentication request failed.";
  }
}

async function safePost<T>(path: string, payload: object): Promise<T | null> {
  try {
    const response = await fetch(path, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-EchoAI-Browser": "1",
      },
      body: JSON.stringify(payload),
    });

    if (response.ok) {
      return (await response.json()) as T;
    }

    if (response.status !== 404 && response.status !== 405) {
      throw new Error(await parseError(response));
    }

    return null;
  } catch (error) {
    if (error instanceof Error && error.message !== "Failed to fetch") {
      throw error;
    }

    return null;
  }
}

export async function loginWithPassword(payload: LoginPayload): Promise<AuthSuccessResponse> {
  const apiResponse = await safePost<BackendAuthResponse>("/api/auth/login", payload);

  if (apiResponse) {
    if (apiResponse.token || apiResponse.access_token) throw new Error("This server does not support secure browser sessions.");
    return { token: `${BROWSER_MARKER}${apiResponse.user.id}:${Date.now()}`, user: apiResponse.user };
  }

  // No demo fallback - require real backend authentication
  throw new Error("Backend authentication failed. Check your credentials or try again when the service is available.");
}

export async function signupWithPassword(payload: SignupPayload): Promise<SignupSuccessResponse> {
  const apiResponse = await safePost<AuthUser>("/api/auth/signup", payload);

  if (apiResponse) {
    return {
      success: true,
      message: payload.role === "admin" ? "Admin account created successfully." : "Account created successfully.",
    };
  }

  throw new Error("Organization registration failed. Please ensure the backend is running and no organization owner already exists.");
}
