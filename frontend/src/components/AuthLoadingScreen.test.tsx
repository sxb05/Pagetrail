import "@testing-library/jest-dom/vitest";
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import AuthLoadingScreen from "./AuthLoadingScreen";

describe("AuthLoadingScreen with Lightfall background", () => {
  beforeEach(() => {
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

  it("renders Lightfall backdrop behind post-auth loading UI and falls back gracefully when WebGL2 is unavailable", () => {
    const getContextSpy = vi
      .spyOn(HTMLCanvasElement.prototype, "getContext")
      .mockReturnValue(null);

    const { container, unmount } = render(
      <AuthLoadingScreen
        phase="preparing"
        message="Preparing your workspace..."
        detail="Loading your profile and conversations..."
      />,
    );

    expect(screen.getByRole("status")).toHaveTextContent("Preparing your workspace...");
    const canvas = container.querySelector("canvas.lightfall-canvas");
    expect(canvas).toBeInTheDocument();
    expect(canvas).toHaveAttribute("aria-hidden", "true");
    expect(getContextSpy).toHaveBeenCalled();

    expect(() => unmount()).not.toThrow();
  });

  it("does not mount Lightfall animation when prefers-reduced-motion is enabled", () => {
    Object.defineProperty(window, "matchMedia", {
      writable: true,
      value: vi.fn().mockImplementation((query: string) => ({
        matches: query.includes("prefers-reduced-motion"),
        media: query,
        onchange: null,
        addListener: vi.fn(),
        removeListener: vi.fn(),
        addEventListener: vi.fn(),
        removeEventListener: vi.fn(),
        dispatchEvent: vi.fn(),
      })),
    });

    const { container } = render(
      <AuthLoadingScreen
        phase="authenticating"
        message="Signing you in..."
        detail="Verifying your credentials..."
      />,
    );

    expect(screen.getByRole("status")).toHaveTextContent("Signing you in...");
    expect(container.querySelector("canvas.lightfall-canvas")).not.toBeInTheDocument();
  });
});

