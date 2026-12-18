import { useEffect, useRef, useState } from "react";
import "./LatticeLoader.css";

const orbit = [0, 1, 2, 7, null, 3, 6, 5, 4];

export type LatticeStatusKind = "thinking" | "attempt" | "fallback" | "generating";

type LatticeLoaderProps = {
  label?: string;
  detail?: string;
  modelBadge?: string;
  statusKind?: LatticeStatusKind;
  className?: string;
};

export default function LatticeLoader({
  label = "Thinking",
  detail,
  modelBadge,
  statusKind = "thinking",
  className = "",
}: LatticeLoaderProps) {
  const [displayedDetail, setDisplayedDetail] = useState(detail ?? "");
  const [swapPhase, setSwapPhase] = useState<"idle" | "exit" | "enter-start">("idle");
  const detailRef = useRef<HTMLSpanElement>(null);

  useEffect(() => {
    const next = detail ?? "";
    if (next === displayedDetail) return;
    if (!displayedDetail) {
      setDisplayedDetail(next);
      return;
    }

    setSwapPhase("exit");
    const exitTimer = window.setTimeout(() => {
      setDisplayedDetail(next);
      setSwapPhase("enter-start");
      if (detailRef.current) {
        void detailRef.current.offsetWidth;
      }
      window.requestAnimationFrame(() => setSwapPhase("idle"));
    }, 150);

    return () => window.clearTimeout(exitTimer);
  }, [detail, displayedDetail]);

  const textStateClass =
    swapPhase === "exit"
      ? " is-exit"
      : swapPhase === "enter-start"
        ? " is-enter-start"
        : "";

  return (
    <div
      className={`pagetrail-lattice-loader pagetrail-lattice-loader--${statusKind}${className ? ` ${className}` : ""}`}
      role="status"
      aria-live="polite"
      aria-label={detail ? `${label}: ${detail}` : label}
    >
      <div className="pagetrail-lattice-loader__row">
        <span className="pagetrail-lattice-loader__grid" aria-hidden="true">
          {orbit.map((step, index) => (
            <span
              key={index}
              className="pagetrail-lattice-loader__cell"
              data-hole={step === null ? "" : undefined}
              style={step === null ? undefined : { animationDelay: `${step * 90}ms` }}
            />
          ))}
        </span>
        <span className="pagetrail-lattice-loader__label">{label}</span>
        {modelBadge && (
          <span className="pagetrail-lattice-loader__badge" key={modelBadge}>
            {modelBadge}
          </span>
        )}
      </div>
      {(detail || displayedDetail) && (
        <span className="pagetrail-lattice-loader__detail t-think">
          <span className="t-think-sizer" aria-hidden="true">
            {detail || displayedDetail}
          </span>
          <span
            ref={detailRef}
            className={`t-think-text${textStateClass}`}
            data-text={displayedDetail || detail || ""}
          >
            {displayedDetail || detail}
          </span>
        </span>
      )}
    </div>
  );
}
