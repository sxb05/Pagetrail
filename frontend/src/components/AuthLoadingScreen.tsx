import { motion, useReducedMotion } from "framer-motion";
import { AlertCircle, ArrowLeft, RefreshCw } from "lucide-react";
import brandLogoUrl from "../assets/pagetrail-icon.png";
import Lightfall from "./Lightfall";
import "./AuthLoadingScreen.css";

export type AuthTransitionPhase = "idle" | "authenticating" | "preparing" | "error";

export type AuthLoadingScreenProps = {
  phase: Exclude<AuthTransitionPhase, "idle">;
  message: string;
  detail?: string;
  error?: string;
  canRetry?: boolean;
  onRetry?: () => void;
  onReturnToLogin?: () => void;
};

export default function AuthLoadingScreen({
  phase,
  message,
  detail,
  error,
  canRetry = false,
  onRetry,
  onReturnToLogin,
}: AuthLoadingScreenProps) {
  const motionReduced = useReducedMotion();
  const reduceMotion =
    Boolean(motionReduced) ||
    (typeof window !== "undefined" &&
      Boolean(window.matchMedia?.("(prefers-reduced-motion: reduce)").matches));
  const isError = phase === "error";

  return (
    <main
      className="auth-loading-screen"
      aria-busy={!isError}
      aria-labelledby="auth-loading-title"
    >
      <div className="auth-loading-backdrop" aria-hidden="true">
        {!reduceMotion && (
          <Lightfall
            className="auth-loading-lightfall"
            colors={["#FF9B45", "#FF6A35", "#FFD6A0", "#FFFFFF"]}
            backgroundColor="#1a0e08"
            speed={0.16}
            streakCount={3}
            streakWidth={0.7}
            streakLength={1.1}
            density={0.45}
            twinkle={0.2}
            glow={0.65}
            backgroundGlow={0.1}
            headGlow={0.45}
            depth={0.6}
            bloom={0.18}
            opacity={0.42}
            mouseInteraction={false}
            holdToWarp={false}
            intro={true}
            paused={Boolean(reduceMotion)}
            dpr={1.5}
          />
        )}
      </div>
      <motion.section
        className="auth-loading-card"
        initial={reduceMotion ? false : { opacity: 0, scale: 0.97, y: 8 }}
        animate={{ opacity: 1, scale: 1, y: 0 }}
        transition={{ duration: reduceMotion ? 0 : 0.24, ease: [0.22, 1, 0.36, 1] }}
      >
        <div className="auth-loading-brand">
          <span className="auth-loading-logo">
            <img src={brandLogoUrl} alt="" width={24} height={24} />
          </span>
          <span className="auth-loading-wordmark">Pagetrail</span>
        </div>

        {isError ? (
          <div className="auth-loading-body" role="alert" aria-live="assertive">
            <div className="auth-loading-icon auth-loading-icon--error" aria-hidden="true">
              <AlertCircle size={22} />
            </div>
            <h1 id="auth-loading-title" className="auth-loading-title">
              {message || "Unable to finish signing in"}
            </h1>
            <p className="auth-loading-detail">
              {error || "Something went wrong while preparing your workspace."}
            </p>
            <div className="auth-loading-actions">
              {canRetry && onRetry && (
                <button
                  type="button"
                  className="auth-loading-btn auth-loading-btn--primary"
                  onClick={onRetry}
                >
                  <RefreshCw size={15} />
                  <span>Try again</span>
                </button>
              )}
              {onReturnToLogin && (
                <button
                  type="button"
                  className="auth-loading-btn auth-loading-btn--secondary"
                  onClick={onReturnToLogin}
                >
                  <ArrowLeft size={15} />
                  <span>Back to login</span>
                </button>
              )}
            </div>
          </div>
        ) : (
          <div className="auth-loading-body" role="status" aria-live="polite">
            <div className="auth-loading-orb" aria-hidden="true">
              <span className="auth-loading-ring" />
              <span className="auth-loading-core" />
            </div>
            <h1 id="auth-loading-title" className="auth-loading-title">
              {message}
            </h1>
            {detail && <p className="auth-loading-detail">{detail}</p>}
            <div
              className="auth-loading-progress"
              role="progressbar"
              aria-label={message}
              aria-valuetext={message}
            >
              <span className="auth-loading-progress-bar" />
            </div>
          </div>
        )}
      </motion.section>
    </main>
  );
}

