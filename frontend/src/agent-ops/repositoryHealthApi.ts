import type {
  AgentRun,
  AgentRunList,
  GitHubConnection,
  LinkedRepository,
  RepositoryScanRequest,
} from "./repositoryHealthTypes";

export type AuthenticatedFetch = (
  input: RequestInfo | URL,
  init?: RequestInit,
) => Promise<Response>;

async function decodeResponse<T>(response: Response, fallback: string): Promise<T> {
  if (!response.ok) {
    let detail = "";
    try {
      const body: unknown = await response.json();
      if (
        typeof body === "object" &&
        body !== null &&
        "detail" in body &&
        typeof body.detail === "string"
      ) {
        detail = body.detail;
      }
    } catch {
      detail = "";
    }

    const safeServerMessage =
      response.status < 500 ||
      /^(?:GitHub|Stored GitHub|Repository scan)/i.test(detail);
    const safeDetail =
      safeServerMessage &&
      detail.length <= 240 &&
      !/traceback|exception|stack trace|bearer\s+\S+|(?:postgresql|postgres):\/\/|(?:password|token)\s*[:=]/i.test(
        detail,
      )
        ? detail
        : "";
    throw new Error(safeDetail || fallback);
  }
  return (await response.json()) as T;
}

export async function listLinkedRepositories(
  authenticatedFetch: AuthenticatedFetch,
  projectId: number,
  signal?: AbortSignal,
): Promise<LinkedRepository[]> {
  const response = await authenticatedFetch(
    `/api/projects/${projectId}/integrations/github/repositories`,
    signal ? { signal } : undefined,
  );
  return decodeResponse(response, "Unable to load project repositories.");
}

export async function listActiveGitHubConnections(
  authenticatedFetch: AuthenticatedFetch,
  organizationId: number,
  signal?: AbortSignal,
): Promise<GitHubConnection[]> {
  const response = await authenticatedFetch(
    `/api/organizations/${organizationId}/integrations/github`,
    signal ? { signal } : undefined,
  );
  return decodeResponse(response, "Unable to load GitHub connection status.");
}

export async function listRepositoryScans(
  authenticatedFetch: AuthenticatedFetch,
  projectId: number,
  signal?: AbortSignal,
): Promise<AgentRunList> {
  const response = await authenticatedFetch(
    `/api/projects/${projectId}/agent-ops/scans?limit=50`,
    signal ? { signal } : undefined,
  );
  return decodeResponse(response, "Unable to load scan history.");
}

export async function getRepositoryScan(
  authenticatedFetch: AuthenticatedFetch,
  projectId: number,
  runId: number,
  signal?: AbortSignal,
): Promise<AgentRun> {
  const response = await authenticatedFetch(
    `/api/projects/${projectId}/agent-ops/scans/${runId}`,
    signal ? { signal } : undefined,
  );
  return decodeResponse(response, "Unable to load the scan report.");
}

export async function createRepositoryScan(
  authenticatedFetch: AuthenticatedFetch,
  projectId: number,
  request: RepositoryScanRequest,
): Promise<AgentRun> {
  const response = await authenticatedFetch(
    `/api/projects/${projectId}/agent-ops/scans`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(request),
    },
  );
  return decodeResponse(response, "Repository scan could not be completed.");
}

export function newIdempotencyKey(): string {
  const key = globalThis.crypto?.randomUUID?.();
  if (!key) {
    throw new Error("This browser cannot create a secure scan request key.");
  }
  return key;
}
