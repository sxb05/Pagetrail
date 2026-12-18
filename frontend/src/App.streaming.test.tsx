import "@testing-library/jest-dom/vitest";
import { QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import App from "./App";
import { queryClient } from "./queryClient";

vi.mock("@react-oauth/google", () => ({
  GoogleLogin: () => <button type="button">Continue with Google</button>,
}));

vi.mock("./Aurora", () => ({
  default: () => <div data-testid="mock-aurora" />,
}));

vi.mock("./ThemeContext", () => ({
  ThemeSelector: () => <div data-testid="mock-theme-selector" />,
}));

function sseResponse(frames: string[]): Response {
  const encoder = new TextEncoder();
  const stream = new ReadableStream({
    start(controller) {
      for (const frame of frames) {
        controller.enqueue(encoder.encode(frame));
      }
      controller.close();
    },
  });
  return new Response(stream, {
    status: 200,
    headers: { "Content-Type": "text/event-stream" },
  });
}

describe("Live model status and automatic model routing UI", () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem("access_token", "test-token");
    localStorage.setItem("username", "alex.smith");
    queryClient.clear();
    window.scrollTo = vi.fn();
    Element.prototype.scrollIntoView = vi.fn();
    Object.defineProperty(window, "matchMedia", {
      writable: true,
      value: vi.fn().mockImplementation(() => ({
        matches: false,
        media: "",
        onchange: null,
        addListener: vi.fn(),
        removeListener: vi.fn(),
        addEventListener: vi.fn(),
        removeEventListener: vi.fn(),
        dispatchEvent: vi.fn(),
      })),
    });
  });

  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it("replaces manual model picker with auto indicator and renders live fallback status + final model label", async () => {
    const fetchMock = vi.fn((input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/conversations") {
        return Promise.resolve(
          new Response(JSON.stringify([]), {
            status: 200,
            headers: { "Content-Type": "application/json" },
          }),
        );
      }
      if (url === "/api/projects?limit=200") {
        return Promise.resolve(
          new Response(JSON.stringify([]), {
            status: 200,
            headers: { "Content-Type": "application/json" },
          }),
        );
      }
      if (url.endsWith("/api/conversations") || url === "/api/conversations") {
        return Promise.resolve(
          new Response(JSON.stringify({ thread_id: "thread-1", name: "New chat" }), {
            status: 200,
            headers: { "Content-Type": "application/json" },
          }),
        );
      }
      if (url === "/api/chat/stream") {
        return Promise.resolve(
          sseResponse([
            'event: meta\ndata: {"workflow_type":"general","read_only":false,"run_id":1}\n\n',
            'event: status\ndata: {"stage":"understanding","message":"Understanding your request..."}\n\n',
            'event: model_attempt\ndata: {"model":"gemini-3.1-flash-lite","display_name":"Gemini Flash-Lite","attempt":1}\n\n',
            'event: model_fallback\ndata: {"previous_model":"gemini-3.1-flash-lite","previous_display_name":"Gemini Flash-Lite","next_model":"gemini-2.5-flash","next_display_name":"Gemini Flash","reason":"rate_limit","message":"Gemini Flash-Lite is temporarily unavailable. Switching to Gemini Flash."}\n\n',
            'event: model_selected\ndata: {"actual_model":"gemini-2.5-flash","display_name":"Gemini Flash","provider":"gemini","fallback_used":true}\n\n',
            'event: delta\ndata: {"text":"Final grounded answer"}\n\n',
            'event: done\ndata: {"role":"assistant","content":"Final grounded answer","metadata":{"workflow_type":"general","model_used":"gemini-2.5-flash","model_display_name":"Gemini Flash","provider_used":"gemini","fallback_used":true,"policy_name":"pagetrail_default_v1"}}\n\n',
          ]),
        );
      }
      return Promise.resolve(
        new Response(JSON.stringify({ thread_id: "thread-1", name: "New chat" }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        }),
      );
    });
    vi.stubGlobal("fetch", fetchMock);

    window.history.pushState(null, "", "/app");
    render(
      <QueryClientProvider client={queryClient}>
        <App />
      </QueryClientProvider>,
    );

    expect(screen.queryByRole("button", { name: "Assistant model" })).not.toBeInTheDocument();
    expect(screen.getByLabelText("Automatic model routing")).toHaveTextContent(
      "Auto · Pagetrail Routing",
    );

    const textarea = screen.getByPlaceholderText(
      "Ask Pagetrail Ops Agent about your project, repo, or files...",
    );
    fireEvent.change(textarea, { target: { value: "Explain session management" } });
    fireEvent.submit(textarea.closest("form")!);

    await waitFor(() => {
      expect(screen.getByText("Final grounded answer")).toBeInTheDocument();
    });
    expect(screen.getByText("Fallback · Gemini Flash")).toBeInTheDocument();
  });
});

