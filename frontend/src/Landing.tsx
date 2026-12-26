import { useEffect, useRef, useState, type MouseEvent } from "react";
import "./Landing.css";
import GridScan from "./GridScan";
import FlexCarousel from "./components/FlexCarousel";
import { pagetrailShowcaseItems } from "./data/pagetrailShowcaseItems";
import brandLogoUrl from "./assets/pagetrail-icon.png";
import { ThemeSelector } from "./ThemeContext";

interface Props {
  onEnterApp: () => void;
  onLogin: () => void;
  onSignup: () => void;
}

const headingWords = ["Engineering", "work,", "in", "focus."];
const demoSections = ["Projects", "Tasks", "Assistant", "Web search", "GitHub"];
const demoInsights = [
  "Organize projects, tasks and milestones.",
  "Track task status, priority and due dates.",
  "Ask about files uploaded to a conversation.",
  "Search the web when workspace configuration allows.",
  "Review repository scan findings and evidence.",
];

function ArrowUpRight() {
  return (
    <svg viewBox="0 0 16 16" fill="none" aria-hidden="true">
      <path d="M3.5 12.5 12 4M5 4h7v7" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

export default function Landing({ onEnterApp, onLogin, onSignup }: Props) {
  const rootRef = useRef<HTMLDivElement>(null);
  const [demoStep, setDemoStep] = useState(0);
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const [activeSection, setActiveSection] = useState("top");
  const [isLightTheme, setIsLightTheme] = useState(
    () => document.documentElement.dataset.theme === "light",
  );
  const [isMobile, setIsMobile] = useState(
    () => window.matchMedia("(max-width: 680px)").matches,
  );

  useEffect(() => {
    const root = rootRef.current;
    let revealFrame = 0;
    if (root) {
      revealFrame = requestAnimationFrame(() => root.classList.add("is-ready"));
    }
    return () => {
      cancelAnimationFrame(revealFrame);
      root?.classList.remove("is-ready");
    };
  }, []);

  useEffect(() => {
    const root = document.documentElement;
    const observer = new MutationObserver(() => {
      setIsLightTheme(root.dataset.theme === "light");
    });
    observer.observe(root, { attributes: true, attributeFilter: ["data-theme"] });
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    const mediaQuery = window.matchMedia("(max-width: 680px)");
    const updateViewport = () => setIsMobile(mediaQuery.matches);
    mediaQuery.addEventListener("change", updateViewport);
    return () => mediaQuery.removeEventListener("change", updateViewport);
  }, []);

  useEffect(() => {
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    const timer = window.setInterval(() => {
      setDemoStep((current) => (current + 1) % 5);
    }, 2600);
    return () => window.clearInterval(timer);
  }, []);

  useEffect(() => {
    const sections = ["top", "product", "features", "how-it-works", "workspace"]
      .map((id) => document.getElementById(id))
      .filter((section): section is HTMLElement => !!section);

    const observer = new IntersectionObserver(
      (entries) => {
        const visible = entries
          .filter((entry) => entry.isIntersecting)
          .sort((a, b) => b.intersectionRatio - a.intersectionRatio)[0];
        if (visible?.target.id) setActiveSection(visible.target.id);
      },
      { rootMargin: "-18% 0px -58% 0px", threshold: [0.05, 0.25, 0.5] },
    );

    sections.forEach((section) => observer.observe(section));
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    const root = rootRef.current;
    if (!root) return;

    const targets = root.querySelectorAll<HTMLElement>(".landing-section, .landing-final");
    targets.forEach((target) => target.classList.add("landing-scroll-reveal"));

    if (
      window.matchMedia("(prefers-reduced-motion: reduce)").matches ||
      !("IntersectionObserver" in window)
    ) {
      targets.forEach((target) => target.classList.add("is-visible"));
      return () => {
        targets.forEach((target) => {
          target.classList.remove("landing-scroll-reveal", "is-visible");
        });
      };
    }

    const revealObserver = new IntersectionObserver(
      (entries) => {
        entries.forEach((entry) => {
          if (!entry.isIntersecting) return;
          entry.target.classList.add("is-visible");
          revealObserver.unobserve(entry.target);
        });
      },
      { rootMargin: "0px 0px -8% 0px", threshold: 0.12 },
    );

    targets.forEach((target) => revealObserver.observe(target));
    return () => {
      revealObserver.disconnect();
      targets.forEach((target) => {
        target.classList.remove("landing-scroll-reveal", "is-visible");
      });
    };
  }, []);

  const scrollToSection = (event: MouseEvent<HTMLAnchorElement>, id: string) => {
    event.preventDefault();
    setMobileMenuOpen(false);
    setActiveSection(id);

    const section = document.getElementById(id);
    if (!section) return;

    window.history.pushState(null, "", `#${id}`);
    section.scrollIntoView({
      behavior: window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth",
      block: "start",
    });
  };

  return (
    <main className="landing-root" ref={rootRef}>
      <section className="hero" id="top">
        <GridScan
          className="hero-grid-scan"
          linesColor={isLightTheme ? "#c9c4bb" : "#403b36"}
          scanColor={isLightTheme ? "#b94a18" : "#e87536"}
          cells={8}
          depth={3}
          scanDuration={2.4}
          scanDelay={1.6}
          clickEffect="ping"
          lightMode={isLightTheme}
          dpr={isMobile ? 1 : undefined}
        />
        <header className="nav">
          <a href="#top" className="brand" aria-label="Pagetrail home" onClick={(event) => scrollToSection(event, "top")}>
            <span className="brand-mark"><img src={brandLogoUrl} alt="" aria-hidden="true" /></span>
            <span>Pagetrail</span>
          </a>

          <nav className={`nav-links ${mobileMenuOpen ? "nav-links--open" : ""}`} aria-label="Primary navigation" id="landing-navigation">
            <a className={activeSection === "product" ? "active" : ""} href="#product" onClick={(event) => scrollToSection(event, "product")}>Product</a>
            <a className={activeSection === "features" ? "active" : ""} href="#features" onClick={(event) => scrollToSection(event, "features")}>Features</a>
            <a className={activeSection === "how-it-works" ? "active" : ""} href="#how-it-works" onClick={(event) => scrollToSection(event, "how-it-works")}>How it works</a>
            <a className={activeSection === "workspace" ? "active" : ""} href="#workspace" onClick={(event) => scrollToSection(event, "workspace")}>Workspace</a>
            <div className="nav-mobile-theme"><ThemeSelector /></div>
          </nav>

          <div className="nav-actions">
            <div className="nav-desktop-theme"><ThemeSelector /></div>
            <button type="button" className="nav-login" onClick={onLogin}>Sign in</button>
            <button type="button" className="pill-button nav-cta" onClick={onSignup}>
              Start organising <ArrowUpRight />
            </button>
            <button
              type="button"
              className="nav-menu-button"
              aria-label={mobileMenuOpen ? "Close navigation" : "Open navigation"}
              aria-expanded={mobileMenuOpen}
              aria-controls="landing-navigation"
              onClick={() => setMobileMenuOpen((current) => !current)}
            >
              <span /><span />
            </button>
          </div>
        </header>

        <div className="hero-content">
          <p className="hero-badge">
            <span className="badge-spark" aria-hidden="true" />
            AI engineering workspace
          </p>

          <h1 className="hero-title" aria-label="Engineering work, in focus.">
            {headingWords.map((word, index) => (
              <span
                className="reveal-word"
                key={word}
                aria-hidden="true"
                style={{ transitionDelay: (480 + index * 85) + "ms" }}
              >
                {word}
              </span>
            ))}
          </h1>

          <p className="hero-copy">
            Keep engineering projects, tasks, milestones and team knowledge together.
            Ask the assistant about files you upload to a conversation, and review
            GitHub repository scan findings in one workspace.
          </p>

          <div className="hero-actions">
            <button type="button" className="pill-button hero-primary" onClick={onEnterApp}>
              Start organising <ArrowUpRight />
            </button>
            <button type="button" className="hero-secondary" onClick={() => document.querySelector("#how-it-works")?.scrollIntoView({ behavior: "smooth" })}>
              Explore how it works
            </button>
          </div>
        </div>
      </section>

      <section className="landing-section showcase-section" aria-label="Workspace visual showcase">
        <div style={{ width: "100%", height: "min(560px, 62vw)", minHeight: "300px", position: "relative" }}>
          <FlexCarousel
            items={pagetrailShowcaseItems}
            preset="ribbon"
            intro="fade"
            fit="natural"
            cardHeight={0.68}
            gap={18}
            radius={18}
            bend={0.16}
            dispersion={0.08}
            autoplay={false}
            captions
          />
        </div>
      </section>

      <section className="landing-section product-section" id="product">
        <div className="section-heading">
          <p>One engineering workspace</p>
          <h2>Project work, notes and assistant tools in one place.</h2>
        </div>
        <div className="demo-shell">
          <div className="demo-sidebar">
            <div className="demo-logo"><span><img src={brandLogoUrl} alt="" /></span>Pagetrail</div>
            {demoSections.map((label, index) => (
              <button
                type="button"
                key={label}
                className={demoStep === index ? "active" : ""}
                aria-pressed={demoStep === index}
                onClick={() => setDemoStep(index)}
              >
                <span>0{index + 1}</span>{label}
              </button>
            ))}
          </div>
          <div className="demo-workspace">
            <div className="demo-toolbar">
              <span>Pagetrail capabilities</span>
              <span className="demo-status">Illustrative</span>
            </div>
            <div className="demo-content">
              <div
                className="demo-graph"
                role="img"
                aria-label="Illustrative flow: a file uploaded to a conversation provides context for an assistant answer."
              >
                {["Uploaded file", "Assistant", "Answer"].map((node, index) => (
                  <MotionNode key={node} label={node} index={index} />
                ))}
                <span className="demo-line line-one" />
                <span className="demo-line line-two" />
              </div>
              <div className="demo-insight">
                <p>Available today</p>
                <h3>{demoInsights[demoStep]}</h3>
                <div className="demo-step-indicator" aria-hidden="true">
                  {demoSections.map((section, index) => (
                    <span className={demoStep === index ? "active" : ""} key={section} />
                  ))}
                </div>
              </div>
            </div>
          </div>
        </div>
      </section>

      <section className="landing-section features-section" id="features">
        <div className="section-heading">
          <p>Built for engineering teams</p>
          <h2>Tools for project work, knowledge and repository review.</h2>
        </div>
        <div className="feature-grid">
          <article className="feature feature-wide">
            <span className="feature-index">01</span>
            <div><p>Project knowledge</p><h3>Keep project documents and meeting notes alongside the work.</h3></div>
            <div className="feature-visual knowledge-visual"><span>Documents</span><span>Meeting notes</span><span>Projects</span></div>
          </article>
          <article className="feature">
            <span className="feature-index">02</span>
            <p>Task management</p>
            <h3>Track project tasks, status, priorities and due dates.</h3>
            <div className="feature-visual task-visual"><span>Status</span><span>Priority</span><span>Due date</span></div>
          </article>
          <article className="feature">
            <span className="feature-index">03</span>
            <p>Repository analysis</p>
            <h3>Run GitHub scans and review code findings with evidence.</h3>
            <div className="feature-visual monitor-visual"><span>Finding</span><span>Evidence</span><span>Review</span></div>
          </article>
          <article className="feature feature-wide">
            <span className="feature-index">04</span>
            <div><p>Document-aware assistant</p><h3>Ask questions about files uploaded to a conversation.</h3></div>
            <div className="assistant-visual"><span>Ask about an uploaded file</span><span>Ask</span></div>
          </article>
        </div>
      </section>

      <section className="landing-section process-section" id="how-it-works">
        <div className="section-heading">
          <p>How it works</p>
          <h2>A practical flow from project setup to useful context.</h2>
        </div>
        <ol className="process-list">
          {[
            ["Create a project", "Set up a workspace for engineering work."],
            ["Track tasks", "Manage status, priorities and due dates."],
            ["Plan milestones", "Organize project delivery goals."],
            ["Add knowledge", "Keep project documents and meeting notes."],
            ["Ask the assistant", "Upload conversation files to ask about their contents."],
            ["Review a repository", "Connect GitHub and inspect scan findings."],
          ].map(([title, detail], index) => (
            <li key={title}>
              <span>0{index + 1}</span>
              <strong>{title}</strong>
              <small>{detail}</small>
            </li>
          ))}
        </ol>
      </section>

      <section className="landing-section workspace-section" id="workspace">
        <div className="workspace-copy">
          <p>Project workspace</p>
          <h2>Keep the project’s working context close at hand.</h2>
          <button type="button" className="pill-button" onClick={onEnterApp}>Open workspace <ArrowUpRight /></button>
        </div>
        <div className="workspace-preview" role="group" aria-label="Illustrative workspace layout; sample interface only, not live project data.">
          <div className="preview-chrome"><span /><span /><span /><small>Illustrative · sample layout</small></div>
          <div className="preview-body">
            <aside><b>Pagetrail</b><span>Overview</span><span className="active">Tasks</span><span>Milestones</span><span>Knowledge</span></aside>
            <div className="preview-main">
              <div className="preview-header"><span>Project workspace</span></div>
              {["Tasks and milestones", "Project documents", "Meeting notes"].map((item, index) => (
                <div className="preview-task" key={item}><span>{String(index + 1).padStart(2, "0")}</span><strong>{item}</strong><small>{["Plan work", "Add context", "Record updates"][index]}</small></div>
              ))}
            </div>
          </div>
        </div>
      </section>

      <section className="landing-final">
        <p>Pagetrail for engineering teams</p>
        <h2>Bring your project work into one workspace.</h2>
        <button type="button" className="pill-button" onClick={onSignup}>Create your workspace <ArrowUpRight /></button>
      </section>

      <footer className="landing-footer">
        <a href="#top" className="brand" onClick={(event) => scrollToSection(event, "top")}><span className="brand-mark"><img src={brandLogoUrl} alt="" /></span><span>Pagetrail</span></a>
        <nav aria-label="Footer navigation"><a href="#product" onClick={(event) => scrollToSection(event, "product")}>Product</a><a href="#features" onClick={(event) => scrollToSection(event, "features")}>Features</a><a href="#how-it-works" onClick={(event) => scrollToSection(event, "how-it-works")}>How it works</a><a href="/privacy">Privacy</a><a href="/terms">Terms</a></nav>
        <span>© 2026 Pagetrail</span>
      </footer>
    </main>
  );
}

function MotionNode({ label, index }: { label: string; index: number }) {
  return <span className={`demo-node demo-node-${index + 1}`}><i />{label}</span>;
}
