import { QueryClient } from "@tanstack/react-query";
import { ApiResponseError } from "./apiQuery";

export const queryTimes = {
  overviewMetrics: 30_000,
  overviewDetails: 30_000,
  projectList: 60_000,
  projectDetails: 60_000,
  tasks: 30_000,
  milestones: 30_000,
  projectDocuments: 120_000,
  meetingNotes: 120_000,
  projectMembers: 120_000,
  githubMetadata: 5 * 60_000,
  conversationList: 30_000,
  conversationHistory: 30_000,
  conversationAttachments: 30_000,
  repositoryScans: 30_000,
  workspaceProviders: 120_000,
  projectTimeline: 30_000,
  evaluationHistory: 60_000,
};

export const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      gcTime: 7 * 60_000,
      refetchOnWindowFocus: false,
      retry: (failureCount, error) =>
        !(
          error instanceof ApiResponseError &&
          [400, 401, 403, 404].includes(error.status)
        ) && failureCount < 2,
      retryDelay: (attemptIndex) => Math.min(400 * 2 ** attemptIndex, 2000),
    },
    mutations: {
      retry: false,
    },
  },
});
