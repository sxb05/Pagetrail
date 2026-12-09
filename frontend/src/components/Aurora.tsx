import type { CSSProperties } from "react";
import "./Aurora.css";

type AuroraProps = {
  colorStops?: string[];
  amplitude?: number;
  speed?: number;
  paused?: boolean;
  className?: string;
  style?: CSSProperties;
};

export default function Aurora({
  colorStops,
  paused = false,
  className = "",
  style,
}: AuroraProps) {
  const vars = colorStops && colorStops.length >= 3
    ? ({
        "--aurora-one": colorStops[0],
        "--aurora-two": colorStops[1],
        "--aurora-three": colorStops[2],
      } as CSSProperties)
    : undefined;

  return (
    <div
      className={`pagetrail-aurora${paused ? " pagetrail-aurora--paused" : ""}${className ? ` ${className}` : ""}`}
      style={{ ...vars, ...style }}
      aria-hidden="true"
    >
      <div className="pagetrail-aurora__layer pagetrail-aurora__layer--primary" />
      <div className="pagetrail-aurora__layer pagetrail-aurora__layer--secondary" />
      <div className="pagetrail-aurora__layer pagetrail-aurora__layer--ambient" />
      <div className="pagetrail-aurora__vignette" />
    </div>
  );
}
