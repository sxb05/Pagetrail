import { ArrowLeft } from "lucide-react";
import brandLogoUrl from "./assets/pagetrail-icon.png";
import "./LegalPage.css";

type LegalPageProps = {
  kind: "privacy" | "terms";
  onNavigate: (path: string) => void;
};

const PRIVACY_SECTIONS = [
  { id: "section-1", title: "1. Information We Collect" },
  { id: "section-2", title: "2. Google User Data & Workspace Integrations" },
  { id: "section-3", title: "3. Data Isolation & Security" },
  { id: "section-4", title: "4. Data Retention & Deletion" },
  { id: "section-5", title: "5. Contact" },
];

const TERMS_SECTIONS = [
  { id: "section-1", title: "1. Acceptance of Terms" },
  { id: "section-2", title: "2. Workspace Use & Authorization" },
  { id: "section-3", title: "3. AI-Assisted Outputs & Human Approval" },
  { id: "section-4", title: "4. Availability & Disclaimers" },
  { id: "section-5", title: "5. Contact" },
];

export function LegalPage({ kind, onNavigate }: LegalPageProps) {
  const isPrivacy = kind === "privacy";
  const sections = isPrivacy ? PRIVACY_SECTIONS : TERMS_SECTIONS;

  return (
    <main className="legal-page-root">
      <header className="legal-topbar">
        <a
          href="/"
          className="legal-brand"
          onClick={(e) => {
            e.preventDefault();
            onNavigate("/");
          }}
        >
          <span className="legal-brand-mark">
            <img src={brandLogoUrl} alt="" />
          </span>
          <span>Pagetrail</span>
        </a>
        <div className="legal-nav-actions">
          <button
            type="button"
            className="legal-nav-btn"
            onClick={() => onNavigate(isPrivacy ? "/terms" : "/privacy")}
          >
            {isPrivacy ? "Terms of Service" : "Privacy Policy"}
          </button>
          <button
            type="button"
            className="legal-nav-btn legal-nav-btn--primary"
            onClick={() => onNavigate("/")}
          >
            <ArrowLeft size={15} /> Back to Home
          </button>
        </div>
      </header>

      <div className="legal-layout">
        <aside className="legal-toc" aria-label="Document sections">
          <p className="legal-toc-title">On this page</p>
          <ul className="legal-toc-list">
            {sections.map((sec) => (
              <li key={sec.id}>
                <a href={`#${sec.id}`}>{sec.title}</a>
              </li>
            ))}
          </ul>
        </aside>

        <article className="legal-article">
          <p className="legal-eyebrow">Pagetrail Legal</p>
          <h1 className="legal-title">{isPrivacy ? "Privacy Policy" : "Terms of Service"}</h1>
          <p className="legal-meta">Effective Date: December 25, 2026</p>

          {isPrivacy ? (
            <div className="legal-sections">
              <section id="section-1" className="legal-section">
                <h2>1. Information We Collect</h2>
                <p>
                  Pagetrail collects information you provide directly when creating an account or signing in with Google (such as your name, email address, and profile identifier), as well as workspace data you choose to upload or connect, including project tasks, meeting notes, documents, and repository metadata.
                </p>
              </section>
              <section id="section-2" className="legal-section">
                <h2>2. Google User Data &amp; Workspace Integrations</h2>
                <p>
                  If you connect optional integrations such as Google Calendar or Gmail, Pagetrail requests only the read-only OAuth scopes you explicitly authorize. OAuth tokens are encrypted at rest and used solely to synchronize the calendars, events, or message threads you select into your authorized Pagetrail workspace. Pagetrail does not sell Google user data, use it for advertising, or transfer it to third parties except as necessary to provide the requested workspace features.
                </p>
              </section>
              <section id="section-3" className="legal-section">
                <h2>3. Data Isolation &amp; Security</h2>
                <p>
                  Workspace data is scoped by user, organization, and project membership. Sensitive credentials and OAuth tokens are stored encrypted on the server and are never exposed to client browsers. Uploaded documents and retrieved repository evidence are processed strictly within your authorized project context.
                </p>
              </section>
              <section id="section-4" className="legal-section">
                <h2>4. Data Retention &amp; Deletion</h2>
                <p>
                  You may disconnect any connected Google, GitHub, or Slack integration at any time from your project Integrations settings, which revokes and removes stored integration tokens. You may also delete conversations, documents, and workspace records directly within the application.
                </p>
              </section>
              <section id="section-5" className="legal-section">
                <h2>5. Contact</h2>
                <p>
                  For privacy questions or data deletion requests, please contact the Pagetrail team via the project repository at{" "}
                  <a href="https://github.com/sxb05/Pagetrail" target="_blank" rel="noreferrer">
                    github.com/sxb05/Pagetrail
                  </a>.
                </p>
              </section>
            </div>
          ) : (
            <div className="legal-sections">
              <section id="section-1" className="legal-section">
                <h2>1. Acceptance of Terms</h2>
                <p>
                  By accessing or using Pagetrail, you agree to be bound by these Terms of Service. If you are using Pagetrail on behalf of an organization, you represent that you have authority to bind that organization to these terms.
                </p>
              </section>
              <section id="section-2" className="legal-section">
                <h2>2. Workspace Use &amp; Authorization</h2>
                <p>
                  You are responsible for maintaining the security of your account and ensuring you have authorization for any repositories, documents, calendars, emails, or Slack channels you connect to Pagetrail. You may not use the service to bypass access controls, abuse connected APIs, or process unlawful content.
                </p>
              </section>
              <section id="section-3" className="legal-section">
                <h2>3. AI-Assisted Outputs &amp; Human Approval</h2>
                <p>
                  Pagetrail provides AI-assisted engineering analysis, task planning, and proposed code changes. Automated actions that modify project state or publish GitHub branches and pull requests require explicit human approval. You remain responsible for reviewing and verifying any AI-generated output or code before merging or deploying.
                </p>
              </section>
              <section id="section-4" className="legal-section">
                <h2>4. Availability &amp; Disclaimers</h2>
                <p>
                  Pagetrail is provided on an &ldquo;as is&rdquo; and &ldquo;as available&rdquo; basis without warranties of any kind. We may update, suspend, or discontinue features to maintain security, reliability, or compliance.
                </p>
              </section>
              <section id="section-5" className="legal-section">
                <h2>5. Contact</h2>
                <p>
                  Questions regarding these Terms of Service may be directed to{" "}
                  <a href="https://github.com/sxb05/Pagetrail" target="_blank" rel="noreferrer">
                    github.com/sxb05/Pagetrail
                  </a>.
                </p>
              </section>
            </div>
          )}
        </article>
      </div>

      <footer className="legal-footer">
        <span>© 2026 Pagetrail</span>
        <div className="legal-footer-links">
          <a
            href="/privacy"
            onClick={(e) => {
              e.preventDefault();
              onNavigate("/privacy");
            }}
          >
            Privacy Policy
          </a>
          <a
            href="/terms"
            onClick={(e) => {
              e.preventDefault();
              onNavigate("/terms");
            }}
          >
            Terms of Service
          </a>
          <a
            href="/"
            onClick={(e) => {
              e.preventDefault();
              onNavigate("/");
            }}
          >
            Home
          </a>
        </div>
      </footer>
    </main>
  );
}

export default LegalPage;
