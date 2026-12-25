import { StrictMode } from "react";
import { render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi, beforeEach } from "vitest";
import WorkspaceOAuthCallback, { savePendingOAuthState } from "./WorkspaceOAuthCallback";

describe("WorkspaceOAuthCallback", () => {
  beforeEach(() => {
    sessionStorage.clear();
    window.history.replaceState({}, "", "/");
  });

  it("exchanges Google Calendar OAuth code once under StrictMode and redirects to integrations", async () => {
    savePendingOAuthState({ provider: "google_calendar", state: "st-cal-1", projectId: 7 });
    window.history.replaceState({}, "", "/integrations/google/callback?code=auth-1&state=st-cal-1");

    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ provider: "google_calendar", connection_status: "active", project_ids: [7] }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );
    const navigate = vi.fn();

    render(
      <StrictMode>
        <WorkspaceOAuthCallback channel="google" authenticatedFetch={fetchMock} navigate={navigate} sessionId="s1" />
      </StrictMode>,
    );

    await waitFor(() => expect(navigate).toHaveBeenCalledWith("/projects/7?tab=integrations"));
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/integrations/google_calendar/oauth/callback",
      expect.objectContaining({ method: "POST" }),
    );
    expect(sessionStorage.getItem("pagetrail_oauth_pending:st-cal-1")).toBeNull();
  });

  it("exchanges Gmail and Slack OAuth callbacks and handles provider errors and state mismatch", async () => {
    savePendingOAuthState({ provider: "gmail", state: "st-gm-1", projectId: 9 });
    window.history.replaceState({}, "", "/integrations/google/callback?code=gm-code&state=st-gm-1");
    const gmFetch = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ provider: "gmail", connection_status: "active", project_ids: [9] }), { status: 200 }),
    );
    const gmNav = vi.fn();
    const { unmount } = render(
      <WorkspaceOAuthCallback channel="google" authenticatedFetch={gmFetch} navigate={gmNav} sessionId="s1" />,
    );
    await waitFor(() => expect(gmNav).toHaveBeenCalledWith("/projects/9?tab=integrations"));
    unmount();

    // Slack callback
    savePendingOAuthState({ provider: "slack", state: "st-sl-1", projectId: 12 });
    window.history.replaceState({}, "", "/integrations/slack/callback?code=sl-code&state=st-sl-1");
    const slFetch = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ provider: "slack", connection_status: "active", project_ids: [12] }), { status: 200 }),
    );
    const slNav = vi.fn();
    const slView = render(
      <WorkspaceOAuthCallback channel="slack" authenticatedFetch={slFetch} navigate={slNav} sessionId="s1" />,
    );
    await waitFor(() => expect(slNav).toHaveBeenCalledWith("/projects/12?tab=integrations"));
    slView.unmount();

    // Provider error
    savePendingOAuthState({ provider: "slack", state: "st-err", projectId: 5 });
    window.history.replaceState({}, "", "/integrations/slack/callback?error=access_denied&state=st-err");
    const errFetch = vi.fn();
    const errView = render(
      <WorkspaceOAuthCallback channel="slack" authenticatedFetch={errFetch} navigate={vi.fn()} sessionId="s1" />,
    );
    await waitFor(() => expect(screen.getByText(/access_denied/i)).toBeTruthy());
    expect(errFetch).not.toHaveBeenCalled();
    errView.unmount();

    // State mismatch
    savePendingOAuthState({ provider: "google_calendar", state: "expected-state", projectId: 5 });
    window.history.replaceState({}, "", "/integrations/google/callback?code=abc&state=wrong-state");
    render(
      <WorkspaceOAuthCallback channel="google" authenticatedFetch={errFetch} navigate={vi.fn()} sessionId="s1" />,
    );
    await waitFor(() => expect(screen.getByText(/state verification failed/i)).toBeTruthy());
    expect(errFetch).not.toHaveBeenCalled();
  });
});

