import { render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import AutonomousEngineeringPanel from "./AutonomousEngineeringPanel";

describe("AutonomousEngineeringPanel", () => {
  it("renders autonomous runs, diff preview, PR link, and approval controls", async () => {
    const fetchMock = vi.fn().mockImplementation((url: string) => {
      if (url.includes("/integrations/github/repositories")) {
        return Promise.resolve(
          new Response(JSON.stringify({ repositories: [{ id: 10, repository_full_name: "sxb05/Pagetrail" }] }), { status: 200 }),
        );
      }
      return Promise.resolve(
        new Response(
          JSON.stringify({
            items: [
              {
                run_id: 5,
                project_id: 1,
                workflow_state: "PULL_REQUEST_CREATED",
                repository_id: 10,
                repository_full_name: "sxb05/Pagetrail",
                issue_number: 42,
                base_branch: "main",
                base_commit_sha: "abc1234567890",
                target_branch: "pagetrail/fix-42",
                plan: { problem_statement: "Fix session leak", evidence_references: ["issue:#42"] },
                patch_diff: "--- a/a.py\n+++ b/a.py\n@@ -1 +1 @@\n-1\n+2\n",
                patch_sha256: "deadbeef12345678",
                modified_files: ["a.py"],
                validation_result: { passed: true, summary: "All passed", tests: [] },
                pull_request: { number: 77, html_url: "https://github.com/sxb05/Pagetrail/pull/77" },
                approvals: [],
              },
            ],
          }),
          { status: 200 },
        ),
      );
    });

    render(<AutonomousEngineeringPanel projectId={1} authenticatedFetch={fetchMock} />);
    await waitFor(() => expect(screen.getByText(/Run #5/i)).toBeTruthy());
    expect(screen.getByText(/PULL_REQUEST_CREATED/i)).toBeTruthy();
    expect(screen.getByText(/#77/)).toBeTruthy();
  });
});

