import { useEffect, useRef, useState, type ReactNode } from "react";

function readCssNumber(name: string, fallback: number): number {
  if (typeof window === "undefined") return fallback;
  const raw = getComputedStyle(document.documentElement).getPropertyValue(name);
  const parsed = parseFloat(raw);
  return Number.isFinite(parsed) ? parsed : fallback;
}

function readCssString(name: string, fallback: string): string {
  if (typeof window === "undefined") return fallback;
  const raw = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  return raw || fallback;
}

export function SkeletonReveal({
  loading,
  skeleton,
  children,
  className = "",
}: {
  loading: boolean;
  skeleton: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  const wrapRef = useRef<HTMLDivElement>(null);
  const prevLoadingRef = useRef(loading);
  const [revealed, setRevealed] = useState(!loading);
  const [resetting, setResetting] = useState(false);

  useEffect(() => {
    if (prevLoadingRef.current === loading) return;
    prevLoadingRef.current = loading;
    if (!loading) {
      setResetting(false);
      setRevealed(true);
      return;
    }
    setResetting(true);
    setRevealed(false);
    if (wrapRef.current) {
      void wrapRef.current.offsetWidth;
    }
    const frame = window.requestAnimationFrame(() => setResetting(false));
    return () => window.cancelAnimationFrame(frame);
  }, [loading]);

  return (
    <div
      ref={wrapRef}
      className={`t-skel${revealed ? " is-revealed" : ""}${resetting ? " is-resetting" : ""}${className ? ` ${className}` : ""}`}
      data-state={loading ? "loading" : "revealed"}
    >
      <div className={`t-skel-skeleton${loading ? " is-pulsing" : ""}`} aria-hidden={!loading}>
        {skeleton}
      </div>
      <div className="t-skel-content" aria-hidden={loading}>
        {children}
      </div>
    </div>
  );
}

export function AvatarGroup({
  children,
  className = "",
  ariaLabel,
}: {
  children: ReactNode;
  className?: string;
  ariaLabel?: string;
}) {
  const rootRef = useRef<HTMLDivElement>(null);

  const applyShifts = (activeIdx: number | null, phase: "in" | "out") => {
    const root = rootRef.current;
    if (!root) return;
    const items = Array.from(root.querySelectorAll<HTMLElement>(".t-avatar"));
    const lift = readCssNumber("--avatar-lift", -4);
    const falloff = readCssNumber("--avatar-falloff", 0.45);
    const scale = readCssNumber("--avatar-scale", 1.05);
    const tf =
      phase === "out"
        ? readCssString("--avatar-ease-out", "cubic-bezier(0.34, 3.85, 0.64, 1)")
        : readCssString("--avatar-ease-in", "cubic-bezier(0.22, 1, 0.36, 1)");

    items.forEach((el, i) => {
      el.style.transitionTimingFunction = tf;
      if (activeIdx === null) {
        el.style.setProperty("--shift", "0px");
        el.style.setProperty("--scale-active", "1");
        return;
      }
      const distance = Math.abs(i - activeIdx);
      el.style.setProperty("--shift", `${(lift * Math.pow(falloff, distance)).toFixed(3)}px`);
      el.style.setProperty("--scale-active", i === activeIdx ? String(scale) : "1");
    });
  };

  const handleMouseOver = (event: React.MouseEvent<HTMLDivElement>) => {
    const root = rootRef.current;
    if (!root) return;
    const target = (event.target as HTMLElement | null)?.closest<HTMLElement>(".t-avatar");
    if (!target || !root.contains(target)) return;
    const items = Array.from(root.querySelectorAll<HTMLElement>(".t-avatar"));
    const idx = items.indexOf(target);
    if (idx >= 0) applyShifts(idx, "in");
  };

  return (
    <div
      ref={rootRef}
      className={`t-avatar-group${className ? ` ${className}` : ""}`}
      aria-label={ariaLabel}
      onMouseOver={handleMouseOver}
      onMouseLeave={() => applyShifts(null, "out")}
    >
      {children}
    </div>
  );
}

