import { authRequestHeaders } from "@/lib/auth";

type ApiErrorPayload = { detail?: unknown; message?: string; error?: string };

export class ApiError extends Error {
  constructor(message: string, public readonly status: number) {
    super(message);
    this.name = "ApiError";
  }
}

async function parseError(response: Response) {
  try {
    const body = (await response.json()) as ApiErrorPayload;
    if (typeof body.detail === "string") {
      return body.detail;
    }
    if (Array.isArray(body.detail)) {
      const validationMessages = body.detail
        .map((item) => typeof item === "object" && item && "msg" in item ? String(item.msg) : "")
        .filter(Boolean);
      if (validationMessages.length) {
        return validationMessages.join(" ");
      }
    }
    return body.message || body.error || `Request failed (${response.status}).`;
  } catch {
    return `Request failed (${response.status}).`;
  }
}

export async function apiRequest<T>(
  path: string,
  options: RequestInit = {},
  token?: string | null
): Promise<T> {
  const headers = new Headers(options.headers);

  if (!headers.has("Content-Type") && options.body && !(options.body instanceof FormData)) {
    headers.set("Content-Type", "application/json");
  }

  for (const [key, value] of Object.entries(authRequestHeaders(token))) headers.set(key, value);

  const response = await fetch(path, {
    ...options,
    headers,
  });

  if (response.ok) {
    if (response.status === 204) {
      return {} as T;
    }

    return (await response.json()) as T;
  }

  throw new ApiError(await parseError(response), response.status);
}

export function apiGet<T>(path: string, token?: string | null) {
  return apiRequest<T>(path, { method: "GET" }, token);
}

export function apiPost<T>(path: string, payload?: object, token?: string | null) {
  return apiRequest<T>(path, {
    method: "POST",
    body: payload ? JSON.stringify(payload) : undefined,
  }, token);
}

export function apiPut<T>(path: string, payload?: object, token?: string | null) {
  return apiRequest<T>(path, {
    method: "PUT",
    body: payload ? JSON.stringify(payload) : undefined,
  }, token);
}

export function apiDelete<T>(path: string, token?: string | null) {
  return apiRequest<T>(path, { method: "DELETE" }, token);
}

export async function apiDownload(path: string, filename: string, token?: string | null) {
  const response = await fetch(path, { headers: authRequestHeaders(token) });
  if (!response.ok) {
    throw new Error(await parseError(response));
  }

  const blobUrl = URL.createObjectURL(await response.blob());
  const anchor = document.createElement("a");
  anchor.href = blobUrl;
  anchor.download = filename;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  URL.revokeObjectURL(blobUrl);
}
