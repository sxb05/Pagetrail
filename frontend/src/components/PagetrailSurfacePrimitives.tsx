import type { ComponentPropsWithoutRef, ElementType, ReactNode } from "react";
import { useReducedMotion } from "motion/react";
import { useTheme } from "../ThemeContext";
import BlurText from "./reactbits/BlurText";
import CountUp from "./reactbits/CountUp";
import SpotlightCard, { type SpotlightCardProps } from "./reactbits/SpotlightCard";
import StarBorder, { type StarBorderProps } from "./reactbits/StarBorder";

function useResolvedTheme(): "light" | "dark" {
  try {
    const { preference } = useTheme();
    if (preference === "light" || preference === "dark") {
      return preference;
    }
  } catch {
    // Fallback when rendered outside ThemeProvider in isolated tests
  }
  if (typeof document !== "undefined" && document.documentElement.dataset.theme === "light") {
    return "light";
  }
  return "dark";
}

export function PagetrailSpotlightCard({
  children,
  className = "",
  spotlightColor,
  intensity,
  ...rest
}: SpotlightCardProps) {
  const theme = useResolvedTheme();
  const accent = theme === "light" ? "#b94a18" : "#e87536";

  return (
    <SpotlightCard
      theme={theme}
      spotlightColor={spotlightColor ?? accent}
      intensity={intensity ?? (theme === "light" ? 0.14 : 0.18)}
      borderGlow={0.55}
      spotlightSize={220}
      className={`pt-spotlight-card ${className}`.trim()}
      {...rest}
    >
      {children}
    </SpotlightCard>
  );
}

export function PagetrailStarButton<T extends ElementType = "button">({
  children,
  className = "",
  ...rest
}: StarBorderProps<T>) {
  const theme = useResolvedTheme();
  const reducedMotion = useReducedMotion();
  const accent = theme === "light" ? "#b94a18" : "#e87536";

  return (
    <StarBorder
      theme={theme}
      color={accent}
      trailColor={theme === "light" ? "#d97745" : "#ffb477"}
      backgroundColor={accent}
      textColor={theme === "light" ? "#fffaf6" : "#19110c"}
      borderColor={accent}
      radius={999}
      thickness={1}
      hover={reducedMotion ? "none" : "lap"}
      sparkle={!reducedMotion}
      className={`pt-star-cta ${className}`.trim()}
      {...(rest as ComponentPropsWithoutRef<T>)}
    >
      {children}
    </StarBorder>
  );
}

export function PagetrailCountUp({
  to,
  decimals = 0,
  suffix = "",
  prefix = "",
  className = "",
}: {
  to: number;
  decimals?: number;
  suffix?: string;
  prefix?: string;
  className?: string;
}) {
  const reducedMotion = useReducedMotion();
  if (reducedMotion) {
    return (
      <span className={className}>
        {prefix}
        {decimals > 0 ? to.toFixed(decimals) : Math.round(to)}
        {suffix}
      </span>
    );
  }
  return (
    <CountUp
      from={0}
      to={to}
      decimals={decimals}
      suffix={suffix}
      prefix={prefix}
      duration={0.85}
      easing="easeOut"
      trigger="view"
      className={className}
    />
  );
}

export function PagetrailBlurHeading({
  text,
  className = "",
  as = "h1",
}: {
  text: string;
  className?: string;
  as?: "h1" | "h2" | "h3" | "p" | "span";
}) {
  const reducedMotion = useReducedMotion();
  const Tag = as;

  if (reducedMotion) {
    return <Tag className={className}>{text}</Tag>;
  }

  return (
    <Tag className={className}>
      <BlurText
        text={text}
        delay={38}
        stepDuration={0.28}
        blur={6}
        distance={14}
        animateBy="words"
        direction="bottom"
        trigger="load"
      />
    </Tag>
  );
}

export function PagetrailSection({
  children,
  className = "",
}: {
  children: ReactNode;
  className?: string;
}) {
  return <section className={className}>{children}</section>;
}

