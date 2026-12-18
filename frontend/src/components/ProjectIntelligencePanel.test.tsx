import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import ProjectIntelligencePanel from "./ProjectIntelligencePanel";

describe("ProjectIntelligencePanel", () => {
  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it("loads project understanding, my work, meetings, and operations", async () => {
    const fetchMock = vi.fn((input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/intelligence/understanding")) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              project_id: 1,
              project_name: "Pagetrail",
              status: "active",
              generated_at: "2026-12-17T12:00:00Z",
              evidence: { task_count: 2 },
              derived: {
                purpose: "AI Engineering Operations Workspace",
                technology_stack: ["Python / FastAPI", "React / TypeScript"],
                active_tasks: [],
                risks_and_blockers: [],
              },
              confirmed_decisions: [],
              freshness: { is_stale: false, stale_sources: [], stale_threshold_hours: 48 },
              provenance: [],
            }),
            { status: 200, headers: { "Content-Type": "application/json" } },
          ),
        );
      }
      if (url.endsWith("/intelligence/personal-workspace")) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              project_role: "owner",
              active_tasks: [{ source_id: 10, title: "Verify RLS", status: "in_progress", priority: "high", due_date: null }],
              blocked_tasks: [],
              overdue_tasks: [],
              upcoming_deadlines: [],
              blocking_dependencies: [],
              suggested_next_actions: [{ kind: "recommendation", text: "Review task #10." }],
            }),
            { status: 200, headers: { "Content-Type": "application/json" } },
          ),
        );
      }
      return Promise.resolve(new Response(JSON.stringify({ items: [] }), { status: 200 }));
    });

    const navigate = vi.fn();
    render(
      <ProjectIntelligencePanel
        projectId={1}
        authenticatedFetch={fetchMock}
        navigate={navigate}
      />,
    );

    expect(await screen.findByText("AI Engineering Operations Workspace")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "My Work" }));
    expect(await screen.findByText(/#10 Verify RLS/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Ask agent" }));
    await waitFor(() => {
      expect(navigate).toHaveBeenCalledWith(expect.stringContaining("/app?prompt="));
    });
  });
});

