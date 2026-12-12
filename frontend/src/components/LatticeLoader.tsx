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
      {detail && (
        <div className="pagetrail-lattice-loader__detail" key={detail}>
          {detail}
        </div>
      )}
    </div>
  );
}
