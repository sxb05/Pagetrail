const sessionRoot = (sessionId: string) => ["session", sessionId] as const;

export const queryKeys = {
  session: sessionRoot,
  organizations: (sessionId: string) =>
    [...sessionRoot(sessionId), "organizations"] as const,
  projectList: (sessionId: string) =>
    [...sessionRoot(sessionId), "projects", "list"] as const,
  projectDetail: (sessionId: string, projectId: number) =>
    [...sessionRoot(sessionId), "projects", "detail", projectId] as const,
  projectTasks: (sessionId: string, projectId: number) =>
    [...sessionRoot(sessionId), "projects", "detail", projectId, "tasks"] as const,
  projectTask: (sessionId: string, projectId: number, taskId: number) =>
    [...sessionRoot(sessionId), "projects", "detail", projectId, "tasks", taskId] as const,
  projectMilestones: (sessionId: string, projectId: number) =>
    [...sessionRoot(sessionId), "projects", "detail", projectId, "milestones"] as const,
  projectMembers: (sessionId: string, projectId: number) =>
    [...sessionRoot(sessionId), "projects", "detail", projectId, "members"] as const,
  projectDocuments: (sessionId: string, projectId: number) =>
    [...sessionRoot(sessionId), "projects", "detail", projectId, "documents"] as const,
  projectMeetingNotes: (sessionId: string, projectId: number) =>
    [...sessionRoot(sessionId), "projects", "detail", projectId, "meeting-notes"] as const,
  githubOrganizationConnections: (sessionId: string, organizationId: number) =>
    [...sessionRoot(sessionId), "github", "organizations", organizationId, "connections"] as const,
  githubProjectRepositories: (sessionId: string, projectId: number) =>
    [...sessionRoot(sessionId), "github", "projects", projectId, "repositories"] as const,
  githubInstallationRepositories: (sessionId: string, connectionId: number) =>
    [...sessionRoot(sessionId), "github", "installations", connectionId, "repositories"] as const,
  githubRepositorySyncStatus: (
    sessionId: string,
    projectId: number,
    repositoryId: number,
  ) =>
    [...sessionRoot(sessionId), "github", "projects", projectId, "repositories", repositoryId, "sync-status"] as const,
  repositoryScans: (sessionId: string, projectId: number) =>
    [...sessionRoot(sessionId), "github", "projects", projectId, "scans"] as const,
  repositoryScan: (sessionId: string, projectId: number, runId: number) =>
    [...sessionRoot(sessionId), "github", "projects", projectId, "scans", runId] as const,
  conversations: (sessionId: string) =>
    [...sessionRoot(sessionId), "conversations"] as const,
  conversationHistory: (sessionId: string, conversationId: string) =>
    [...sessionRoot(sessionId), "conversations", conversationId, "history"] as const,
  conversationAttachments: (sessionId: string, conversationId: string) =>
    [...sessionRoot(sessionId), "conversations", conversationId, "attachments"] as const,
  overviewMetrics: (sessionId: string) =>
    [...sessionRoot(sessionId), "overview", "metrics"] as const,
  overviewDetails: (sessionId: string) =>
    [...sessionRoot(sessionId), "overview", "details"] as const,
  workspaceProviders: (sessionId: string) =>
    [...sessionRoot(sessionId), "integrations", "providers"] as const,
  projectTimelinePrefix: (sessionId: string, projectId: number) =>
    [...sessionRoot(sessionId), "projects", projectId, "timeline"] as const,
  projectTimeline: (sessionId: string, projectId: number, providerFilter: string) =>
    [...sessionRoot(sessionId), "projects", projectId, "timeline", providerFilter] as const,
  evaluationHistory: (sessionId: string) =>
    [...sessionRoot(sessionId), "evaluations", "history"] as const,
};
