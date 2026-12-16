import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import EngineeringMessageRenderer, {
  EngineeringEvidencePanel,
  detectAdaptiveLayout,
} from "./EngineeringMessageRenderer";

describe("EngineeringMessageRenderer", () => {
  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it("renders headings (H1-H4), bold, italic, tables, blockquotes, lists, task lists, and dividers without raw markers", () => {
    const markdown = [
      "# Overview",
      "#### Subsystem Details",
      "This has **bold** and *italic* text plus `inline_sym`.",
      "",
      "> Verified: `backend/app/db/session.py:118` sets the session user ID.",
      "",
      "- Top item",
      "  - Nested item",
      "- [x] Checked task",
      "- [ ] Open task",
      "",
      "| File | Role |",
      "| --- | --- |",
      "| session.py | Session lifecycle |",
      "",
      "---",
    ].join("\n");

    const { container } = render(
      <EngineeringMessageRenderer
        content={markdown}
        metadata={{
          sources: [
            {
              type: "github_file",
              label: "backend/app/db/session.py",
              url: "https://github.com/sxb05/Pagetrail/blob/main/backend/app/db/session.py",
              commit_sha: "abc1234def",
            },
          ],
        }}
      />,
    );

    expect(screen.getByRole("heading", { level: 1, name: "Overview" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { level: 4, name: "Subsystem Details" })).toBeInTheDocument();
    expect(container.textContent).not.toContain("####");
    expect(container.textContent).not.toContain("**bold**");
    expect(screen.getByText("Verified")).toBeInTheDocument();
    expect(screen.getByRole("table")).toBeInTheDocument();
    expect(screen.getAllByRole("checkbox")).toHaveLength(2);

    const citationLink = screen.getByRole("link", {
      name: /backend\/app\/db\/session\.py:118/i,
    });
    expect(citationLink).toHaveAttribute(
      "href",
      "https://github.com/sxb05/Pagetrail/blob/main/backend/app/db/session.py#L118",
    );
  });

  it("does not fabricate clickable links for citations without matching source metadata", () => {
    render(
      <EngineeringMessageRenderer
        content="Checked `backend/app/db/unknown.py:42`."
        metadata={{ sources: [] }}
      />,
    );

    expect(screen.queryByRole("link")).not.toBeInTheDocument();
    expect(screen.getByText("backend/app/db/unknown.py:42")).toBeInTheDocument();
  });

  it("renders unclosed streaming code fences cleanly and supports copying code", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.assign(navigator, { clipboard: { writeText } });

    render(
      <EngineeringMessageRenderer
        content={"Here is the fix:\n```python\ndef get_db():\n    return session"}
        metadata={{ streaming: true }}
      />,
    );

    expect(screen.getByText("python")).toBeInTheDocument();
    expect(screen.getByText("streaming")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Copy python code/i }));
    expect(writeText).toHaveBeenCalledWith("def get_db():\n    return session");
    expect(await screen.findByText("Copied")).toBeInTheDocument();
  });

  it("groups evidence categories and surfaces retrieval failures without hiding successful sources", () => {
    render(
      <EngineeringEvidencePanel
        sources={[
          {
            type: "github_file",
            label: "backend/app/db/session.py",
            url: "https://github.com/sxb05/Pagetrail/blob/main/backend/app/db/session.py",
            commit_sha: "abc1234567",
          },
          {
            type: "error",
            label: "db.py",
            status: "error",
            error: "File not found: db.py",
          },
        ]}
      />,
    );

    const toggle = screen.getByRole("button", { name: /Evidence · 2 sources/i });
    expect(toggle).toHaveTextContent("1 unavailable");
    fireEvent.click(toggle);

    expect(screen.getByText("Repository files retrieved")).toBeInTheDocument();
    expect(screen.getByText("Retrieval failures")).toBeInTheDocument();
    expect(screen.getByText("File not found: db.py")).toBeInTheDocument();
  });

  it("selects adaptive layouts appropriately", () => {
    expect(detectAdaptiveLayout("Hello!", {})).toBe("compact");
    expect(detectAdaptiveLayout("Reviewing", { workflow_type: "code_review" })).toBe("code_review");
    expect(detectAdaptiveLayout("CI failed", { workflow_type: "ci_investigation" })).toBe(
      "ci_investigation",
    );
  });
});

