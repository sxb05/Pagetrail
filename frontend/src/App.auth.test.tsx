import "@testing-library/jest-dom/vitest";
import { QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import App from "./App";
import { queryClient } from "./queryClient";

vi.mock("@react-oauth/google", () => ({
  GoogleLogin: ({
    onSuccess,
  }: {
    onSuccess: (response: { credential?: string }) => void;
  }) => (
    <button
      type="button"
      onClick={() => onSuccess({ credential: "mock-google-credential" })}
    >
      Continue with Google
    </button>
  ),
}));

vi.mock("./Aurora", () => ({
  default: () => <div data-testid="mock-aurora" />,
}));

vi.mock("./ThemeContext", () => ({
  ThemeSelector: () => <div data-testid="mock-theme-selector" />,
}));

vi.mock("./Overview", () => ({
  default: ({ username }: { username: string }) => (
    <main data-testid="overview-page">Overview for {username}</main>
  ),
}));

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function deferredResponse() {
  let resolve!: (value: Response) => void;
  const promise = new Promise<Response>((res) => {
    resolve = res;
  });
  return { promise, resolve };
}

function renderLoginApp() {
  window.history.pushState(null, "", "/login");
  return render(
    <QueryClientProvider client={queryClient}>
      <App />
    </QueryClientProvider>,
  );
}

describe("Authentication loading and transition UX", () => {
  beforeEach(() => {
    localStorage.clear();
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

  it("shows signing-in and workspace-preparation loading states and redirects on password login", async () => {
    const loginDeferred = deferredResponse();
    const meDeferred = deferredResponse();

    const fetchMock = vi.fn((input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/auth/login") return loginDeferred.promise;
      if (url === "/api/auth/me") return meDeferred.promise;
      if (url === "/api/conversations") return Promise.resolve(jsonResponse([]));
      return Promise.resolve(jsonResponse({}));
    });
    vi.stubGlobal("fetch", fetchMock);

    renderLoginApp();

    fireEvent.change(screen.getByLabelText("Username"), { target: { value: "alex.smith" } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "secret1234" } });
    fireEvent.submit(screen.getByRole("button", { name: "Continue to Pagetrail" }).closest("form")!);

    expect(await screen.findByText("Signing you in...")).toBeInTheDocument();
    expect(screen.getByRole("progressbar")).toBeInTheDocument();

    loginDeferred.resolve(jsonResponse({ access_token: "token-123" }));
    expect(await screen.findByText("Preparing your workspace...")).toBeInTheDocument();

    meDeferred.resolve(jsonResponse({ username: "alex.smith" }));
    expect(await screen.findByTestId("overview-page")).toHaveTextContent("Overview for alex.smith");
    expect(window.location.pathname).toBe("/overview");
  });

  it("shows signing-in and workspace-preparation states for Google login", async () => {
    const googleDeferred = deferredResponse();
    const meDeferred = deferredResponse();

    const fetchMock = vi.fn((input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/auth/google") return googleDeferred.promise;
      if (url === "/api/auth/me") return meDeferred.promise;
      if (url === "/api/conversations") return Promise.resolve(jsonResponse([]));
      return Promise.resolve(jsonResponse({}));
    });
    vi.stubGlobal("fetch", fetchMock);

    renderLoginApp();

    fireEvent.click(screen.getByRole("button", { name: "Continue with Google" }));
    expect(await screen.findByText("Signing you in...")).toBeInTheDocument();

    googleDeferred.resolve(jsonResponse({ access_token: "google-token" }));
    expect(await screen.findByText("Preparing your workspace...")).toBeInTheDocument();

    meDeferred.resolve(jsonResponse({ username: "google.user" }));
    expect(await screen.findByTestId("overview-page")).toHaveTextContent("Overview for google.user");
  });

  it("returns to login form with error message when credentials fail", async () => {
    const fetchMock = vi.fn((input: RequestInfo | URL) => {
      if (String(input) === "/api/auth/login") {
        return Promise.resolve(jsonResponse({ detail: "Invalid username or password." }, 401));
      }
      return Promise.resolve(jsonResponse({}));
    });
    vi.stubGlobal("fetch", fetchMock);

    renderLoginApp();

    fireEvent.change(screen.getByLabelText("Username"), { target: { value: "alex.smith" } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "wrongpass" } });
    fireEvent.submit(screen.getByRole("button", { name: "Continue to Pagetrail" }).closest("form")!);

    expect(await screen.findByRole("alert")).toHaveTextContent("Invalid username or password.");
    expect(screen.getByLabelText("Username")).toBeInTheDocument();
  });

  it("preserves valid token on transient profile failure and allows retry", async () => {
    let meAttempts = 0;
    const fetchMock = vi.fn((input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/auth/login") return Promise.resolve(jsonResponse({ access_token: "valid-token" }));
      if (url === "/api/auth/me") {
        meAttempts += 1;
        if (meAttempts === 1) {
          return Promise.resolve(jsonResponse({ detail: "Service temporarily unavailable." }, 503));
        }
        return Promise.resolve(jsonResponse({ username: "alex.smith" }));
      }
      if (url === "/api/conversations") return Promise.resolve(jsonResponse([]));
      return Promise.resolve(jsonResponse({}));
    });
    vi.stubGlobal("fetch", fetchMock);

    renderLoginApp();

    fireEvent.change(screen.getByLabelText("Username"), { target: { value: "alex.smith" } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "secret1234" } });
    fireEvent.submit(screen.getByRole("button", { name: "Continue to Pagetrail" }).closest("form")!);

    expect(await screen.findByRole("alert")).toHaveTextContent("Unable to load your workspace");
    expect(localStorage.getItem("access_token")).toBe("valid-token");

    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByTestId("overview-page")).toHaveTextContent("Overview for alex.smith");
  });

  it("prevents duplicate login submissions while a request is in flight", async () => {
    const loginDeferred = deferredResponse();
    let loginCalls = 0;

    const fetchMock = vi.fn((input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/auth/login") {
        loginCalls += 1;
        return loginDeferred.promise;
      }
      if (url === "/api/auth/me") return Promise.resolve(jsonResponse({ username: "alex.smith" }));
      if (url === "/api/conversations") return Promise.resolve(jsonResponse([]));
      return Promise.resolve(jsonResponse({}));
    });
    vi.stubGlobal("fetch", fetchMock);

    renderLoginApp();

    fireEvent.change(screen.getByLabelText("Username"), { target: { value: "alex.smith" } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "secret1234" } });
    const form = screen.getByRole("button", { name: "Continue to Pagetrail" }).closest("form")!;

    fireEvent.submit(form);
    fireEvent.submit(form);

    expect(await screen.findByText("Signing you in...")).toBeInTheDocument();
    expect(loginCalls).toBe(1);

    loginDeferred.resolve(jsonResponse({ access_token: "token-123" }));
    await waitFor(() => {
      expect(screen.getByTestId("overview-page")).toBeInTheDocument();
    });
    expect(loginCalls).toBe(1);
  });
});

