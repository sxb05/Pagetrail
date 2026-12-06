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
    throw new ApiResponseError(response.status, fallbackMessage);
  }
  return (await response.json()) as T;
}

export function getErrorMessage(error: unknown, fallback: string): string {
  return error instanceof Error ? error.message : fallback;
}
