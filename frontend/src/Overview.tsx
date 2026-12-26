import { useState, type FormEvent } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  Activity,
  ArrowRight,
  CalendarDays,
  CheckCircle2,
  CircleAlert,
  Clock3,
  FolderKanban,
  LayoutDashboard,
  LogOut,
  MessageSquare,
  Plus,
  Search,
  ShieldCheck,
  Sparkles,
} from "lucide-react";
import brandLogoUrl from "./assets/pagetrail-icon.png";
import BranchedMenu from "./components/BranchedMenu";
import { PagetrailCountUp, PagetrailSpotlightCard } from "./components/PagetrailSurfacePrimitives";
import { ThemeSelector } from "./ThemeContext";
import { fetchJson, getErrorMessage } from "./apiQuery";
import { queryTimes } from "./queryClient";
import { queryKeys } from "./queryKeys";

type Metrics = {
  active_projects: number;
  total_tasks: number;
  completed_tasks: number;
  overdue_tasks: number;
  blocked_tasks: number;
};

type Project = {
  id: number;
  organization_id: number;
  name: string;
  description?: string | null;
  status: string;
  updated_at: string;
};

type PendingTask = {
  id: number;
  project_id: number;
  project_name?: string | null;
  title: string;
  status: string;
  priority: string;
  due_date?: string | null;
};

type UpcomingMilestone = {
  id: number;
  project_id: number;
  project_name?: string | null;
  title: string;
  status: string;
  due_date?: string | null;
};

type RecentActivity = {
  type: "project" | "task" | "milestone";
  title: string;
  detail: string;
  occurred_at?: string | null;
  project_id: number;
};

type OverviewDetails = {
  pending_tasks: PendingTask[];
  upcoming_milestones: UpcomingMilestone[];
  recent_activity: RecentActivity[];
  pending_approvals: Array<{ id: number; action_type: string; requested_at: string }>;
  agent_insights: string[];
};

type Props = {
  authenticatedFetch: (input: RequestInfo | URL, init?: RequestInit) => Promise<Response>;
  navigate: (path: string) => void;
  username: string;
  sessionId: string;
  onLogout: () => void;
};

function getDisplayName(username: string): string {
  const name = username.trim().split("@", 1)[0].replace(/[._-]+/g, " ").trim();
  if (!name || name.toLowerCase() === "guest") return "there";
  return name
    .split(/\s+/)
    .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
    .join(" ");
}

function formatShortDate(value?: string | null): string | null {
  if (!value) return null;
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return null;
  return new Intl.DateTimeFormat(undefined, {
    month: "short",
    day: "numeric",
  }).format(date);
}

function dateTimestamp(value?: string | null): number | null {
  if (!value) return null;
  const timestamp = Date.parse(value);
  return Number.isNaN(timestamp) ? null : timestamp;
}

export default function Overview({
  authenticatedFetch,
  navigate,
  username,
  sessionId,
  onLogout,
}: Props) {
  const metricsQuery = useQuery({
    queryKey: queryKeys.overviewMetrics(sessionId),
    queryFn: ({ signal }) =>
      fetchJson<Metrics>(
        authenticatedFetch,
        "/api/projects/overview/metrics",
        signal,
        "Unable to load overview metrics.",
      ),
    staleTime: queryTimes.overviewMetrics,
  });
  const projectsQuery = useQuery({
    queryKey: queryKeys.projectList(sessionId),
    queryFn: ({ signal }) =>
      fetchJson<Project[]>(
        authenticatedFetch,
        "/api/projects",
        signal,
        "Unable to load projects.",
      ),
    staleTime: queryTimes.projectList,
  });
  const detailsQuery = useQuery({
    queryKey: queryKeys.overviewDetails(sessionId),
    queryFn: ({ signal }) =>
      fetchJson<OverviewDetails>(
        authenticatedFetch,
        "/api/projects/overview/details",
        signal,
        "Unable to load overview details.",
      ),
    staleTime: queryTimes.overviewDetails,
  });
  const metrics = metricsQuery.data ?? {
    active_projects: 0,
    total_tasks: 0,
    completed_tasks: 0,
    overdue_tasks: 0,
    blocked_tasks: 0,
  };
  const projects = projectsQuery.data ?? [];
  const details = detailsQuery.data ?? {
    pending_tasks: [],
    upcoming_milestones: [],
    recent_activity: [],
    pending_approvals: [],
    agent_insights: [],
  };
  const [askText, setAskText] = useState("");
  const hasData =
    metricsQuery.data !== undefined &&
    projectsQuery.data !== undefined &&
    detailsQuery.data !== undefined;
  const queryError = metricsQuery.error ?? projectsQuery.error ?? detailsQuery.error;
  const error = queryError
    ? getErrorMessage(queryError, "Unable to load operations overview.")
    : "";
  const isRefreshing =
    hasData &&
    (metricsQuery.isFetching || projectsQuery.isFetching || detailsQuery.isFetching);

  const retryOverview = () => {
    void Promise.all([
      metricsQuery.refetch(),
      projectsQuery.refetch(),
      detailsQuery.refetch(),
    ]);
  };

  const displayName = getDisplayName(username);
  const openTasks = Math.max(0, metrics.total_tasks - metrics.completed_tasks);
  const attentionItems = metrics.overdue_tasks + metrics.blocked_tasks;
  const completion = metrics.total_tasks
    ? Math.min(100, Math.round((metrics.completed_tasks / metrics.total_tasks) * 100))
    : 0;
  const recentProjects = [...projects]
    .sort((left, right) => {
      return (dateTimestamp(right.updated_at) ?? 0) -
        (dateTimestamp(left.updated_at) ?? 0);
    })
    .slice(0, 5);
  const nextMilestone = [...details.upcoming_milestones].sort((left, right) => {
    const leftDue = dateTimestamp(left.due_date) ?? Number.POSITIVE_INFINITY;
    const rightDue = dateTimestamp(right.due_date) ?? Number.POSITIVE_INFINITY;
    if (leftDue === rightDue) return 0;
    return leftDue - rightDue;
  })[0];
  const nextMilestoneDue = formatShortDate(nextMilestone?.due_date);

  const askPagetrail = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const prompt = askText.trim();
    if (!prompt) return;
    navigate(`/app?prompt=${encodeURIComponent(prompt)}`);
  };

  return (
    <main className="operations-shell overview-shell">
      <aside className="overview-sidebar">
        <button className="brand overview-brand" onClick={() => navigate("/")} aria-label="Pagetrail overview">
          <span className="brand-mark">
            <img className="brand-logo-image" src={brandLogoUrl} alt="" aria-hidden="true" />
          </span>
          <span>Pagetrail</span>
        </button>
        <BranchedMenu
          className="workspace-navigation overview-workspace-navigation"
          items={[
            {
              label: "Workspace",
              children: [
                { value: "overview", label: "Overview", icon: <LayoutDashboard aria-hidden="true" /> },
                { value: "projects", label: "Projects", icon: <FolderKanban aria-hidden="true" /> },
                { value: "assistant", label: "AI Assistant", icon: <MessageSquare aria-hidden="true" /> },
              ],
            },
          ]}
          activeValue="overview"
          onSelect={(value) => navigate(value === "assistant" ? "/app" : `/${value}`)}
        />
        <nav className="overview-navigation" aria-label="Workspace navigation">
          <button className="active" aria-current="page" onClick={() => navigate("/overview")}><LayoutDashboard size={16} /> Overview</button>
          <button onClick={() => navigate("/projects")}><FolderKanban size={16} /> Projects</button>
          <button onClick={() => navigate("/app")}><MessageSquare size={16} /> AI Assistant</button>
          <button className="overview-signout-mobile" onClick={onLogout}><LogOut size={16} /> Sign out</button>
        </nav>
        <div className="overview-user">
          <span>{displayName.slice(0, 1).toUpperCase()}</span>
          <small title={displayName}>{displayName}</small>
          <button type="button" onClick={onLogout} aria-label="Sign out" title="Sign out"><LogOut size={16} /></button>
        </div>
      </aside>

      <div className="overview-main">
        <header className="operations-topbar overview-topbar">
          <span>Workspace</span>
          <div className="overview-topbar-actions">
            {isRefreshing && <span className="query-refresh-status" role="status">Updating…</span>}
            <ThemeSelector />
            <button className="operations-back" onClick={() => navigate("/app")}>
              <MessageSquare size={16} /> AI Assistant
            </button>
            <span className="operations-user">{displayName}</span>
          </div>
        </header>

        <div className="overview-dashboard">
        <header className="overview-header">
          <div>
            <p className="operations-kicker">Engineering workspace</p>
            <h1>Welcome back, {displayName}</h1>
            <p>Project delivery, team context, and the next important step in one place.</p>
          </div>
          <button className="operations-primary" onClick={() => navigate("/projects")}>
            <FolderKanban size={16} /> View projects
          </button>
        </header>

        <section className="overview-ask-panel" aria-labelledby="overview-ask-title">
          <div className="overview-ask-copy">
            <p className="overview-section-label"><Sparkles size={14} /> Workspace assistant</p>
            <h2 id="overview-ask-title">Ask Pagetrail</h2>
            <p>Ask about documents uploaded to a conversation, or explore a question with the assistant.</p>
          </div>
          <form className="overview-ask" onSubmit={askPagetrail}>
            <Search size={18} aria-hidden="true" />
            <input
              value={askText}
              onChange={(event) => setAskText(event.target.value)}
              placeholder="Ask a question or describe what to search for"
              aria-label="Ask Pagetrail"
            />
            <button type="submit" disabled={!askText.trim()}>
              Ask <ArrowRight size={15} />
            </button>
          </form>
        </section>

        {error && !hasData ? (
          <div className="overview-error-state" role="alert">
            <CircleAlert size={22} />
            <div>
              <strong>Unable to load operations overview</strong>
              <p>{error}</p>
            </div>
            <button type="button" onClick={retryOverview}>
              Retry
            </button>
          </div>
        ) : !hasData ? (
          <div className="operations-state">Loading operations overview…</div>
        ) : (
          <>
            {error && (
              <div className="overview-error-state" role="alert">
                <CircleAlert size={18} />
                <div><strong>Showing the latest available overview data</strong><p>{error}</p></div>
                <button type="button" onClick={retryOverview}>Retry</button>
              </div>
            )}
            <section className="overview-metrics" aria-label="Project metrics">
              <PagetrailSpotlightCard className="overview-metric-spotlight">
                <article>
                  <span><FolderKanban size={17} /> Active projects</span>
                  <strong><PagetrailCountUp to={metrics.active_projects} /></strong>
                  <small>Currently in progress</small>
                </article>
              </PagetrailSpotlightCard>
              <PagetrailSpotlightCard className="overview-metric-spotlight">
                <article>
                  <span><Activity size={17} /> Open tasks</span>
                  <strong><PagetrailCountUp to={openTasks} /></strong>
                  <small>Tasks not yet completed</small>
                </article>
              </PagetrailSpotlightCard>
              <PagetrailSpotlightCard className="overview-metric-spotlight">
                <article>
                  <span><CheckCircle2 size={17} /> Completed tasks</span>
                  <strong><PagetrailCountUp to={metrics.completed_tasks} /></strong>
                  <small>Marked complete</small>
                </article>
              </PagetrailSpotlightCard>
              <PagetrailSpotlightCard className="overview-metric-spotlight">
                <article className={attentionItems ? "attention" : ""}>
                  <span><CircleAlert size={17} /> Needs attention</span>
                  <strong><PagetrailCountUp to={attentionItems} /></strong>
                  <small>{metrics.overdue_tasks} overdue · {metrics.blocked_tasks} blocked</small>
                </article>
              </PagetrailSpotlightCard>
            </section>

            <section className="overview-grid overview-primary-grid">
              <div className="overview-panel project-health">
                <header>
                  <div>
                    <p>Portfolio health</p>
                    <h2>Delivery snapshot</h2>
                  </div>
                  {metrics.total_tasks > 0 && <span>{completion}% complete</span>}
                </header>
                {metrics.total_tasks > 0 ? (
                  <>
                    <div className="health-progress-copy">
                      <strong>{metrics.completed_tasks}</strong>
                      <span>of {metrics.total_tasks} tasks complete</span>
                    </div>
                    <div
                      className="health-progress"
                      role="progressbar"
                      aria-label="Overall task completion"
                      aria-valuemin={0}
                      aria-valuemax={100}
                      aria-valuenow={completion}
                    >
                      <span style={{ width: `${completion}%` }} />
                    </div>
                    <div className="health-breakdown">
                      <div><span className="health-dot complete" /><strong>{metrics.completed_tasks}</strong><small>Completed</small></div>
                      <div><span className="health-dot open" /><strong>{openTasks}</strong><small>Open</small></div>
                      <div><span className="health-dot attention" /><strong>{attentionItems}</strong><small>Overdue or blocked</small></div>
                    </div>
                  </>
                ) : (
                  <div className="overview-empty compact">
                    <LayoutDashboard size={20} />
                    <h3>No task data yet</h3>
                    <p>Task delivery will appear here as work is added to your projects.</p>
                  </div>
                )}
              </div>

              <div className="overview-panel activity-panel">
                <header>
                  <div><p>Project activity</p><h2>Latest changes</h2></div>
                  <Activity size={17} aria-hidden="true" />
                </header>
                {details.recent_activity.length === 0 ? (
                  <div className="overview-empty compact">
                    <Clock3 size={20} />
                    <h3>No recent activity</h3>
                    <p>Project updates will appear here when work changes.</p>
                  </div>
                ) : (
                  <div className="overview-list">
                    {details.recent_activity.slice(0, 4).map((activity, index) => {
                      const projectName = projects.find(
                        (project) => project.id === activity.project_id,
                      )?.name;
                      return (
                        <button
                          key={`${activity.type}-${activity.project_id}-${index}`}
                          onClick={() => navigate(`/projects/${activity.project_id}`)}
                        >
                          <span>
                            <strong>{activity.title}</strong>
                            <small>{activity.detail} · {projectName || `Project ${activity.project_id}`}</small>
                          </span>
                          <small>{formatShortDate(activity.occurred_at) || ""}</small>
                        </button>
                      );
                    })}
                  </div>
                )}
              </div>
            </section>

            <section className="overview-panel recent-projects">
              <header>
                <div><p>Projects</p><h2>Recent workspaces</h2></div>
                <button onClick={() => navigate("/projects")}>View all <ArrowRight size={14} /></button>
              </header>
              {projects.length === 0 ? (
                <div className="overview-empty">
                  <FolderKanban size={24} />
                  <h3>No projects yet</h3>
                  <p>Create a project to start organising tasks and milestones.</p>
                  <button className="operations-primary" onClick={() => navigate("/projects")}>
                    <Plus size={16} /> Create project
                  </button>
                </div>
              ) : (
                <div className="recent-project-list">
                  {recentProjects.map((project) => {
                    const updatedDate = formatShortDate(project.updated_at);
                    return (
                      <button
                        key={project.id}
                        onClick={() => navigate(`/projects/${project.id}`)}
                      >
                        <span className="project-monogram">
                          {project.name.trim().slice(0, 2).toUpperCase()}
                        </span>
                        <span className="project-list-copy">
                          <strong>{project.name}</strong>
                          <small>{project.description || "No description"}</small>
                          <small className="project-updated">
                            {updatedDate ? `Updated ${updatedDate}` : "Updated date unavailable"}
                          </small>
                        </span>
                        <span className={`status status-${project.status}`}>{project.status}</span>
                        <ArrowRight size={15} />
                      </button>
                    );
                  })}
                </div>
              )}
            </section>

            <section className="overview-panel quick-actions">
              <header>
                <div><p>Quick actions</p><h2>Pick up where you left off</h2></div>
              </header>
              <div className="overview-quick-actions">
                {nextMilestone && (
                  <button onClick={() => navigate(`/projects/${nextMilestone.project_id}`)}>
                    <CalendarDays size={17} aria-hidden="true" />
                    <span>
                      <strong>Review {nextMilestone.title}</strong>
                      <small>
                        {nextMilestoneDue
                          ? `Due ${nextMilestoneDue}`
                          : nextMilestone.project_name || `Project ${nextMilestone.project_id}`}
                      </small>
                    </span>
                    <ArrowRight size={15} aria-hidden="true" />
                  </button>
                )}
                {!nextMilestone && (
                  <div className="overview-empty compact">
                    <CheckCircle2 size={20} />
                    <h3>No upcoming milestone</h3>
                    <p>Milestone reminders will appear here when they are available.</p>
                  </div>
                )}
              </div>
            </section>

            <section className="overview-grid overview-detail-grid">
              <div className="overview-panel">
                <header>
                  <div><p>Work queue</p><h2>Pending tasks</h2></div>
                  <Clock3 size={17} />
                </header>
                {details.pending_tasks.length === 0 ? (
                  <div className="overview-empty compact"><CheckCircle2 size={20} /><h3>No pending tasks</h3><p>All visible project tasks are completed.</p></div>
                ) : (
                  <div className="overview-list">
                    {details.pending_tasks.map((task) => {
                      const dueDate = formatShortDate(task.due_date);
                      return (
                        <button key={task.id} onClick={() => navigate(`/projects/${task.project_id}`)}>
                          <span>
                            <strong>{task.title}</strong>
                            <small>
                              {task.project_name || `Project ${task.project_id}`}
                              {dueDate ? ` · Due ${dueDate}` : ""}
                            </small>
                          </span>
                          <span className={`status status-${task.status}`}>{task.status.replace("_", " ")}</span>
                        </button>
                      );
                    })}
                  </div>
                )}
              </div>

              <div className="overview-panel">
                <header>
                  <div><p>Schedule</p><h2>Upcoming milestones</h2></div>
                  <CalendarDays size={17} />
                </header>
                {details.upcoming_milestones.length === 0 ? (
                  <div className="overview-empty compact"><CalendarDays size={20} /><h3>No upcoming milestones</h3><p>Add milestones to a project to see them here.</p></div>
                ) : (
                  <div className="overview-list">
                    {details.upcoming_milestones.map((milestone) => (
                      <button key={milestone.id} onClick={() => navigate(`/projects/${milestone.project_id}`)}>
                        <span><strong>{milestone.title}</strong><small>{milestone.project_name || `Project ${milestone.project_id}`}</small></span>
                        <small>{formatShortDate(milestone.due_date) || "Date unavailable"}</small>
                      </button>
                    ))}
                  </div>
                )}
              </div>
            </section>

            <section className="overview-grid overview-detail-grid">
              <div className="overview-panel">
                <header>
                  <div><p>Agent</p><h2>Insights and approvals</h2></div>
                  <ShieldCheck size={17} />
                </header>
                {details.agent_insights.length === 0 && details.pending_approvals.length === 0 ? (
                  <div className="overview-empty compact"><ShieldCheck size={20} /><h3>No agent activity</h3><p>Agent insights and pending approvals will appear here when available.</p></div>
                ) : (
                  <div className="overview-list">
                    {details.agent_insights.map((insight, index) => (
                      <div className="overview-insight" key={`${insight}-${index}`}>
                        <Sparkles size={15} aria-hidden="true" />
                        <span>{insight}</span>
                      </div>
                    ))}
                    {details.pending_approvals.map((approval) => (
                      <button key={approval.id} onClick={() => navigate("/projects")}>
                        <span><strong>{approval.action_type}</strong><small>Pending approval</small></span>
                        <small>{formatShortDate(approval.requested_at) || "Date unavailable"}</small>
                      </button>
                    ))}
                  </div>
                )}
              </div>
            </section>
          </>
        )}
        </div>
      </div>
    </main>
  );
}
