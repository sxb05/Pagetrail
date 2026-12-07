export type AuthenticatedFetch = (
  input: RequestInfo | URL,
  init?: RequestInit,
) => Promise<Response>;

export class ApiResponseError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
    this.name = "ApiResponseError";
  }
}

export async function fetchJson<T>(
  authenticatedFetch: AuthenticatedFetch,
  input: RequestInfo | URL,
  signal: AbortSignal,
  fallbackMessage: string,
): Promise<T> {
  const response = await authenticatedFetch(input, { signal });
  if (!response.ok) {
    let message = fallbackMessage;
    try {
      const payload = (await response.json()) as { detail?: unknown };
      if (
        typeof payload?.detail === "string" &&
        payload.detail.trim() &&
        !/postgresql:\/\/|postgres:\/\/|DATABASE_|password|sslmode|supabase\.com:\d+/i.test(
          payload.detail,
        )
      ) {
        message = payload.detail;
      }
    } catch {
      // Fall back to the caller-provided message when body is not JSON.
    }
    throw new ApiResponseError(response.status, message);
  }
  return (await response.json()) as T;
}

export function getErrorMessage(error: unknown, fallback: string): string {
  return error instanceof Error ? error.message : fallback;
}
