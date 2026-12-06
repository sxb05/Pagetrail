import "./LatticeLoader.css";

const orbit = [0, 1, 2, 7, null, 3, 6, 5, 4];

type LatticeLoaderProps = {
  label?: string;
  className?: string;
};

export default function LatticeLoader({
  label = "Thinking",
  className = "",
}: LatticeLoaderProps) {
  return (
    <span
      className={`pagetrail-lattice-loader${className ? ` ${className}` : ""}`}
      role="status"
      aria-label={label}
    >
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
      <span className="pagetrail-lattice-loader__label" aria-hidden="true">
        {label}
      </span>
    </span>
  );
}
