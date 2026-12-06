import { useEffect, useState, type CSSProperties, type FormEvent, type ReactNode } from "react";
import {
  ArrowLeft,
  CalendarDays,
  CheckCircle2,
  CircleAlert,
  FolderKanban,
  GitBranch,
  Link2,
  ListChecks,
  Plus,
  RefreshCw,
  Search,
  Trash2,
  Unlink,
  Users,
} from "lucide-react";
import RepositoryHealth from "./agent-ops/RepositoryHealth";

type Organization = { id: number; name: string; slug: string };
type Project = {
  id: number;
  organization_id: number;
  name: string;
  description?: string | null;
  status: string;
  updated_at: string;
};
type Task = {
  id: number;
  project_id: number;
  title: string;
  status: string;
  priority: string;
  assignee_id?: number | null;
  due_date?: string | null;
  milestone_id?: number | null;
};
type Milestone = {
  id: number;
  title: string;
  status: string;
  due_date?: string | null;
  description?: string | null;
};

type Props = {
  authenticatedFetch: (input: RequestInfo | URL, init?: RequestInit) => Promise<Response>;
  navigate: (path: string) => void;
  username: string;
};

export default function Projects({ authenticatedFetch, navigate, username }: Props) {
  const pathParts = window.location.pathname.split("/").filter(Boolean);
  const projectId = pathParts[1] ? Number(pathParts[1]) : null;
  const [organizations, setOrganizations] = useState<Organization[]>([]);
  const [projects, setProjects] = useState<Project[]>([]);
  const [project, setProject] = useState<Project | null>(null);
  const [tasks, setTasks] = useState<Task[]>([]);
  const [milestones, setMilestones] = useState<Milestone[]>([]);
  const [metrics, setMetrics] = useState({ active_projects: 0, total_tasks: 0, completed_tasks: 0, overdue_tasks: 0, blocked_tasks: 0 });
  const [activeTab, setActiveTab] = useState(() => {
    const params = new URLSearchParams(window.location.search);
    const requestedTab = params.get("tab");
    if (requestedTab === "integrations" || params.has("github")) return "integrations";
    return requestedTab === "agent-ops" ? "agent-ops" : "overview";
  });
  const [search, setSearch] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [showCreateProject, setShowCreateProject] = useState(false);
  const [showCreateTask, setShowCreateTask] = useState(false);

  useEffect(() => {
    const load = async () => {
      setLoading(true);
      setError("");
      try {
        const [orgRes, projectRes, metricsRes] = await Promise.all([
          authenticatedFetch("/api/organizations"),
          authenticatedFetch("/api/projects"),
          authenticatedFetch("/api/projects/overview/metrics"),
        ]);
        if (!orgRes.ok || !projectRes.ok) throw new Error("Unable to load project workspace.");
        setOrganizations(await orgRes.json());
        setProjects(await projectRes.json());
        if (metricsRes.ok) setMetrics(await metricsRes.json());
      } catch (cause) {
        setError(cause instanceof Error ? cause.message : "Unable to load projects.");
      } finally {
        setLoading(false);
      }
    };
    void load();
  }, [authenticatedFetch]);

  useEffect(() => {
    if (!projectId) return;
    const loadProject = async () => {
      setLoading(true);
      setError("");
      try {
        const [projectRes, tasksRes, milestonesRes] = await Promise.all([
          authenticatedFetch(`/api/projects/${projectId}`),
          authenticatedFetch(`/api/projects/${projectId}/tasks`),
          authenticatedFetch(`/api/projects/${projectId}/milestones`),
        ]);
        if (!projectRes.ok) throw new Error("Project not found or access denied.");
        setProject(await projectRes.json());
        setTasks(tasksRes.ok ? await tasksRes.json() : []);
        setMilestones(milestonesRes.ok ? await milestonesRes.json() : []);
      } catch (cause) {
        setError(cause instanceof Error ? cause.message : "Unable to load project.");
      } finally {
        setLoading(false);
      }
    };
    void loadProject();
  }, [projectId, authenticatedFetch]);

  const createOrganization = async (name: string) => {
    const response = await authenticatedFetch("/api/organizations", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name }),
    });
    if (!response.ok) throw new Error("Unable to create organization.");
    return response.json() as Promise<Organization>;
  };

  const handleCreateProject = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const form = event.currentTarget;
    const data = new FormData(form);
    let organizationId = Number(data.get("organization_id"));
    if (!organizationId) {
      const name = String(data.get("organization_name") || "").trim();
      if (!name) return;
      try {
        const organization = await createOrganization(name);
        organizationId = organization.id;
        setOrganizations((current) => [...current, organization]);
      } catch (cause) {
        setError(cause instanceof Error ? cause.message : "Unable to create organization.");
        return;
      }
    }
    const response = await authenticatedFetch("/api/projects", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        organization_id: organizationId,
        name: String(data.get("name")),
        description: String(data.get("description") || ""),
        status: "active",
      }),
    });
    if (!response.ok) {
      setError("Unable to create project.");
      return;
    }
    const created = await response.json();
    setProjects((current) => [created, ...current]);
    setShowCreateProject(false);
  };

  const handleCreateTask = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!projectId) return;
    const data = new FormData(event.currentTarget);
    const response = await authenticatedFetch(`/api/projects/${projectId}/tasks`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        title: String(data.get("title")),
        description: String(data.get("description") || ""),
        status: String(data.get("status") || "todo"),
        priority: String(data.get("priority") || "medium"),
        milestone_id: data.get("milestone_id") ? Number(data.get("milestone_id")) : null,
        due_date: data.get("due_date") ? new Date(String(data.get("due_date"))).toISOString() : null,
      }),
    });
    if (!response.ok) {
      setError("Unable to create task.");
      return;
    }
    const createdTask = await response.json();
    setTasks((current) => [createdTask, ...current]);
    setShowCreateTask(false);
  };

  const updateTaskStatus = async (taskId: number, status: string) => {
    const response = await authenticatedFetch(`/api/tasks/${taskId}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ status }),
    });
    if (!response.ok) {
      setError("Unable to update task.");
      return;
    }
    const updated = await response.json();
    setTasks((current) => current.map((task) => task.id === taskId ? updated : task));
  };

  const visibleProjects = projects.filter((item) =>
    item.name.toLowerCase().includes(search.toLowerCase()) ||
    (item.description || "").toLowerCase().includes(search.toLowerCase()),
  );

  if (projectId) {
    const completed = tasks.filter((task) => task.status === "done").length;
    const progress = tasks.length ? Math.round((completed / tasks.length) * 100) : 0;
    return (
      <main className="operations-shell">
        <header className="operations-topbar">
          <button className="operations-back" onClick={() => navigate("/projects")}><ArrowLeft size={16} /> Projects</button>
          <span className="operations-user">{username}</span>
        </header>
        {loading ? (
          <div className="operations-state">Loading project…</div>
        ) : error ? (
          <div className="operations-state operations-error">{error}</div>
        ) : project ? (
          <div className={`project-workspace ${activeTab === "agent-ops" ? "project-workspace--agent-ops" : ""}`}>
            <header className="project-header">
              <div>
                <p className="operations-kicker">Project workspace</p>
                <h1>{project.name}</h1>
                <p>{project.description || "No project description yet."}</p>
              </div>
              <button className="operations-primary" onClick={() => setShowCreateTask(true)}><Plus size={16} /> New task</button>
            </header>
            <nav className="project-tabs" aria-label="Project sections">
              {["overview", "tasks", "milestones", "members", "knowledge", "integrations", "agent-ops"].map((tab) => (
                <button key={tab} className={activeTab === tab ? "active" : ""} onClick={() => setActiveTab(tab)}>
                  {tab === "agent-ops" ? "Agent Ops" : tab[0].toUpperCase() + tab.slice(1)}
                </button>
              ))}
            </nav>
            {activeTab === "overview" && (
              <div className="project-overview">
                <section className="progress-card">
                  <div className="progress-ring" style={{ "--progress": `${progress}%` } as CSSProperties}>
                    <strong>{progress}%</strong>
                  </div>
                  <div><p>Task completion</p><h2>{completed} of {tasks.length} complete</h2></div>
                </section>
                <section className="operations-grid">
                  <article><CircleAlert size={18} /><span>Blocked</span><strong>{tasks.filter((task) => task.status === "blocked").length}</strong></article>
                  <article><CalendarDays size={18} /><span>Milestones</span><strong>{milestones.length}</strong></article>
                  <article><CheckCircle2 size={18} /><span>Completed</span><strong>{completed}</strong></article>
                </section>
                <section className="operations-panel">
                  <h2>Recently updated tasks</h2>
                  {tasks.length === 0 ? <p className="operations-empty">No tasks yet.</p> : tasks.slice(0, 8).map((task) => (
                    <button className="task-row" key={task.id} onClick={() => setActiveTab("tasks")}>
                      <span>{task.title}</span><span className={`status status-${task.status}`}>{task.status.replace("_", " ")}</span>
                    </button>
                  ))}
                </section>
              </div>
            )}
            {activeTab === "tasks" && (
              <section className="operations-panel">
                <div className="operations-panel-header"><h2>Tasks</h2><button onClick={() => setShowCreateTask(true)}><Plus size={15} /> Add task</button></div>
                {tasks.length === 0 ? <p className="operations-empty">No tasks in this project.</p> : (
                  <div className="task-table">
                    {tasks.map((task) => (
                      <div className="task-table-row" key={task.id}>
                        <div><strong>{task.title}</strong><small>{task.priority} priority</small></div>
                        <select value={task.status} onChange={(event) => void updateTaskStatus(task.id, event.target.value)}>
                          <option value="todo">To do</option><option value="in_progress">In progress</option><option value="blocked">Blocked</option><option value="done">Done</option>
                        </select>
                      </div>
                    ))}
                  </div>
                )}
              </section>
            )}
            {activeTab === "milestones" && (
              <section className="operations-panel">
                <h2>Milestones</h2>
                {milestones.length === 0 ? <p className="operations-empty">No milestones yet.</p> : milestones.map((milestone) => (
                  <div className="task-row" key={milestone.id}><span>{milestone.title}</span><span className={`status status-${milestone.status}`}>{milestone.status}</span></div>
                ))}
              </section>
            )}
            {activeTab === "members" && <Members projectId={project.id} authenticatedFetch={authenticatedFetch} />}
            {activeTab === "knowledge" && <Knowledge projectId={project.id} authenticatedFetch={authenticatedFetch} />}
            {activeTab === "integrations" && (
              <Integrations
                project={project}
                authenticatedFetch={authenticatedFetch}
              />
            )}
            {activeTab === "agent-ops" && (
              <RepositoryHealth
                projectId={project.id}
                projectName={project.name}
                organizationId={project.organization_id}
                authenticatedFetch={authenticatedFetch}
                onOpenIntegrations={() => setActiveTab("integrations")}
              />
            )}
          </div>
        ) : null}
        {showCreateTask && (
          <Modal title="Create task" onClose={() => setShowCreateTask(false)}>
            <form className="operations-form" onSubmit={handleCreateTask}>
              <label>Title<input name="title" required /></label>
              <label>Description<textarea name="description" /></label>
              <div className="operations-form-grid">
                <label>Status<select name="status"><option value="todo">To do</option><option value="in_progress">In progress</option><option value="blocked">Blocked</option><option value="done">Done</option></select></label>
                <label>Priority<select name="priority"><option value="medium">Medium</option><option value="low">Low</option><option value="high">High</option><option value="urgent">Urgent</option></select></label>
              </div>
              <label>Milestone<select name="milestone_id" defaultValue=""><option value="">No milestone</option>{milestones.map((milestone) => <option value={milestone.id} key={milestone.id}>{milestone.title}</option>)}</select></label>
              <label>Due date<input type="datetime-local" name="due_date" /></label>
              <button className="operations-primary" type="submit">Create task</button>
            </form>
          </Modal>
        )}
      </main>
    );
  }

  return (
    <main className="operations-shell">
      <header className="operations-topbar"><button className="operations-back" onClick={() => navigate("/app")}><ArrowLeft size={16} /> Chat</button><span className="operations-user">{username}</span></header>
      <div className="projects-dashboard">
        <header className="projects-header">
          <div><p className="operations-kicker">Pagetrail workspace</p><h1>Projects</h1><p>Plan work, track milestones, and coordinate execution.</p></div>
          <button className="operations-primary" onClick={() => setShowCreateProject(true)}><Plus size={16} /> New project</button>
        </header>
        {error && <div className="operations-error">{error}</div>}
        <section className="metric-grid">
          <article><FolderKanban size={19} /><span>Active projects</span><strong>{metrics.active_projects}</strong></article>
          <article><ListChecks size={19} /><span>Total tasks</span><strong>{metrics.total_tasks}</strong></article>
          <article><CheckCircle2 size={19} /><span>Completed</span><strong>{metrics.completed_tasks}</strong></article>
          <article><CircleAlert size={19} /><span>Overdue / blocked</span><strong>{metrics.overdue_tasks} / {metrics.blocked_tasks}</strong></article>
        </section>
        <div className="projects-toolbar"><label><Search size={15} /><input value={search} onChange={(event) => setSearch(event.target.value)} placeholder="Search projects" /></label></div>
        {loading ? <div className="operations-state">Loading projects…</div> : visibleProjects.length === 0 ? (
          <div className="operations-empty-card"><FolderKanban size={28} /><h2>No projects yet</h2><p>Create a project to organize tasks and milestones.</p><button className="operations-primary" onClick={() => setShowCreateProject(true)}><Plus size={16} /> Create project</button></div>
        ) : (
          <section className="project-grid">
            {visibleProjects.map((item) => (
              <button className="project-card" key={item.id} onClick={() => navigate(`/projects/${item.id}`)}>
                <div className="project-card-top"><span className={`status status-${item.status}`}>{item.status}</span></div>
                <h2>{item.name}</h2><p>{item.description || "No description"}</p>
                <div className="project-card-footer"><span><Users size={14} /> Team workspace</span><span>{new Date(item.updated_at).toLocaleDateString()}</span></div>
              </button>
            ))}
          </section>
        )}
      </div>
      {showCreateProject && (
        <Modal title="Create project" onClose={() => setShowCreateProject(false)}>
          <form className="operations-form" onSubmit={handleCreateProject}>
            {organizations.length > 0 ? <label>Organization<select name="organization_id" defaultValue={organizations[0].id}>{organizations.map((organization) => <option key={organization.id} value={organization.id}>{organization.name}</option>)}</select></label> : <label>Organization name<input name="organization_name" required placeholder="My organization" /></label>}
            <label>Project name<input name="name" required /></label>
            <label>Description<textarea name="description" /></label>
            <button className="operations-primary" type="submit">Create project</button>
          </form>
        </Modal>
      )}
    </main>
  );
}

function Modal({ title, onClose, children }: { title: string; onClose: () => void; children: ReactNode }) {
  return (
    <div className="operations-modal-backdrop" role="presentation" onMouseDown={(event) => { if (event.target === event.currentTarget) onClose(); }}>
      <section className="operations-modal" role="dialog" aria-modal="true" aria-label={title}>
        <header><h2>{title}</h2><button onClick={onClose} aria-label="Close">×</button></header>
        {children}
      </section>
    </div>
  );
}

function Members({ projectId, authenticatedFetch }: { projectId: number; authenticatedFetch: Props["authenticatedFetch"] }) {
  const [members, setMembers] = useState<Array<{ id: number; user_id: number; role: string }>>([]);
  useEffect(() => {
    void authenticatedFetch(`/api/projects/${projectId}/members`).then(async (response) => {
      if (response.ok) setMembers(await response.json());
    });
  }, [projectId, authenticatedFetch]);
  return <section className="operations-panel"><h2>Members</h2>{members.length === 0 ? <p className="operations-empty">No project members found.</p> : members.map((member) => <div className="task-row" key={member.id}><span>User {member.user_id}</span><span className="status">{member.role}</span></div>)}</section>;
}

function Knowledge({ projectId, authenticatedFetch }: { projectId: number; authenticatedFetch: Props["authenticatedFetch"] }) {
  const [documents, setDocuments] = useState<Array<{ id: number; filename: string; processing_status: string }>>([]);
  const [notes, setNotes] = useState<Array<{ id: number; title: string }>>([]);
  useEffect(() => {
    void Promise.all([
      authenticatedFetch(`/api/projects/${projectId}/documents`),
      authenticatedFetch(`/api/projects/${projectId}/meeting-notes`),
    ]).then(async ([documentResponse, noteResponse]) => {
      if (documentResponse.ok) setDocuments(await documentResponse.json());
      if (noteResponse.ok) setNotes(await noteResponse.json());
    });
  }, [projectId, authenticatedFetch]);
  return (
    <section className="operations-panel">
      <h2>Project knowledge</h2>
      {documents.length === 0 && notes.length === 0 ? <p className="operations-empty">No project documents or meeting notes yet.</p> : (
        <div className="knowledge-list">
          {documents.map((document) => <div className="task-row" key={`doc-${document.id}`}><span>{document.filename}</span><span className="status">{document.processing_status}</span></div>)}
          {notes.map((note) => <div className="task-row" key={`note-${note.id}`}><span>{note.title}</span><span className="status">Meeting note</span></div>)}
        </div>
      )}
    </section>
  );
}


type GitHubConnection = {
  id: number;
  organization_id: number;
  provider: string;
  external_account_id: string;
  external_account_type?: string | null;
  display_name?: string | null;
  connection_status: string;
};

type GitHubRepositoryItem = {
  github_repository_id: number;
  repository_full_name: string;
  owner: string;
  name: string;
  default_branch?: string | null;
  private: boolean;
};

type ConnectedRepository = {
  id: number;
  integration_connection_id: number;
  project_id: number;
  github_repository_id: number;
  repository_full_name: string;
  owner: string;
  name: string;
  default_branch?: string | null;
  is_active: boolean;
  sync_status: string;
  last_successful_sync_at?: string | null;
  last_attempted_sync_at?: string | null;
  last_error_summary?: string | null;
  issue_count: number;
  pull_request_count: number;
  commit_count: number;
  review_count: number;
};

function Integrations({
  project,
  authenticatedFetch,
}: {
  project: Project;
  authenticatedFetch: Props["authenticatedFetch"];
}) {
  const [connections, setConnections] = useState<GitHubConnection[]>([]);
  const [selectedConnectionId, setSelectedConnectionId] = useState<number | null>(null);
  const [availableRepos, setAvailableRepos] = useState<GitHubRepositoryItem[]>([]);
  const [connectedRepos, setConnectedRepos] = useState<ConnectedRepository[]>([]);
  const [repoSearch, setRepoSearch] = useState("");
  const [loading, setLoading] = useState(true);
  const [loadingRepos, setLoadingRepos] = useState(false);
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [statusMessage, setStatusMessage] = useState("");
  const [error, setError] = useState("");

  const loadIntegrations = async () => {
    setLoading(true);
    setError("");
    try {
      const [connRes, linkedRes] = await Promise.all([
        authenticatedFetch(`/api/organizations/${project.organization_id}/integrations/github`),
        authenticatedFetch(`/api/projects/${project.id}/integrations/github/repositories`),
      ]);
      if (!connRes.ok || !linkedRes.ok) {
        throw new Error("Unable to load GitHub integrations.");
      }
      const connData = (await connRes.json()) as GitHubConnection[];
      const linkedData = (await linkedRes.json()) as ConnectedRepository[];
      setConnections(connData);
      setConnectedRepos(linkedData);
      setSelectedConnectionId((current) => {
        if (current && connData.some((item) => item.id === current)) return current;
        return connData[0]?.id ?? null;
      });
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Unable to load GitHub integrations.");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const githubResult = params.get("github");

    if (githubResult === "connected") {
      setStatusMessage("GitHub App installation connected.");
    } else if (githubResult === "cancelled") {
      setStatusMessage("GitHub App installation was cancelled.");
    }

    if (params.has("tab") || params.has("github")) {
      window.history.replaceState({}, "", window.location.pathname);
    }

    void loadIntegrations();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [project.id, project.organization_id]);

  useEffect(() => {
    if (!selectedConnectionId) {
      setAvailableRepos([]);
      return;
    }
    const fetchRepos = async () => {
      setLoadingRepos(true);
      setError("");
      try {
        const response = await authenticatedFetch(`/api/integrations/${selectedConnectionId}/repositories`);
        const data = await response.json().catch(() => []);
        if (!response.ok) {
          throw new Error((data as { detail?: string }).detail || "Unable to load repositories.");
        }
        setAvailableRepos(data as GitHubRepositoryItem[]);
      } catch (cause) {
        setError(cause instanceof Error ? cause.message : "Unable to load repositories.");
        setAvailableRepos([]);
      } finally {
        setLoadingRepos(false);
      }
    };
    void fetchRepos();
  }, [selectedConnectionId, authenticatedFetch]);

  const handleConnectGitHub = async () => {
    setBusyAction("install");
    setError("");
    setStatusMessage("");
    try {
      const response = await authenticatedFetch("/api/integrations/github/install", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          organization_id: project.organization_id,
          project_id: project.id,
        }),
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) {
        throw new Error(data.detail || "Unable to start GitHub installation.");
      }
      window.location.assign(data.install_url);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Unable to start GitHub installation.");
      setBusyAction(null);
    }
  };

  const handleDisconnectGitHub = async (connectionId: number) => {
    setBusyAction(`disconnect-${connectionId}`);
    setError("");
    setStatusMessage("");
    try {
      const response = await authenticatedFetch(`/api/integrations/${connectionId}`, {
        method: "DELETE",
      });
      if (!response.ok) {
        const data = await response.json().catch(() => ({}));
        throw new Error(data.detail || "Unable to disconnect GitHub.");
      }
      setStatusMessage("GitHub integration disconnected.");
      await loadIntegrations();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Unable to disconnect GitHub.");
    } finally {
      setBusyAction(null);
    }
  };

  const handleSyncRepo = async (repo: ConnectedRepository) => {
    if (busyAction === `sync-${repo.id}`) return;
    setBusyAction(`sync-${repo.id}`);
    setError("");
    setStatusMessage("");
    try {
      const response = await authenticatedFetch(
        `/api/projects/${project.id}/integrations/github/repositories/${repo.id}/sync`,
        { method: "POST" },
      );
      const data = await response.json().catch(() => ({}));
      if (!response.ok) {
        throw new Error(data.detail || `Failed to synchronize ${repo.repository_full_name}.`);
      }
      const run = data.run as { status?: string; imported_count?: number; updated_count?: number; capped?: boolean } | undefined;
      if (run?.status === "partial" || run?.capped) {
        setStatusMessage(
          `Partial sync for ${repo.repository_full_name}: imported ${run?.imported_count ?? 0}, updated ${run?.updated_count ?? 0} (configured cap reached).`,
        );
      } else {
        setStatusMessage(
          `Synced ${repo.repository_full_name}: ${run?.imported_count ?? 0} imported, ${run?.updated_count ?? 0} updated.`,
        );
      }
      await loadIntegrations();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Repository synchronization failed.");
      await loadIntegrations();
    } finally {
      setBusyAction(null);
    }
  };

  const handleAssociateRepo = async (repo: GitHubRepositoryItem) => {
    if (!selectedConnectionId) return;
    setBusyAction(`link-${repo.github_repository_id}`);
    setError("");
    setStatusMessage("");
    try {
      const response = await authenticatedFetch(`/api/projects/${project.id}/integrations/github/repositories`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          integration_connection_id: selectedConnectionId,
          github_repository_id: repo.github_repository_id,
        }),
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) {
        throw new Error(data.detail || "Unable to connect repository.");
      }
      setConnectedRepos((current) => [data as ConnectedRepository, ...current]);
      setStatusMessage(`Connected ${repo.repository_full_name} to ${project.name}.`);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Unable to connect repository.");
    } finally {
      setBusyAction(null);
    }
  };
  const handleRemoveRepo = async (repoAssociation: ConnectedRepository) => {
    setBusyAction(`unlink-${repoAssociation.id}`);
    setError("");
    setStatusMessage("");
    try {
      const response = await authenticatedFetch(
        `/api/projects/${project.id}/integrations/github/repositories/${repoAssociation.id}`,
        { method: "DELETE" },
      );
      if (!response.ok) {
        const data = await response.json().catch(() => ({}));
        throw new Error(data.detail || "Unable to remove repository.");
      }
      setConnectedRepos((current) => current.filter((item) => item.id !== repoAssociation.id));
      setStatusMessage(`Removed ${repoAssociation.repository_full_name} from ${project.name}.`);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Unable to remove repository.");
    } finally {
      setBusyAction(null);
    }
  };

  const connectedRepoIds = new Set(connectedRepos.map((item) => item.github_repository_id));
  const filteredAvailableRepos = availableRepos.filter((repo) =>
    repo.repository_full_name.toLowerCase().includes(repoSearch.toLowerCase()),
  );
  const activeConnection = connections.find((item) => item.id === selectedConnectionId) || null;

  return (
    <div className="integrations-stack">
      <section className="operations-panel">
        <div className="operations-panel-header">
          <div>
            <h2>GitHub Integration</h2>
            <p className="integrations-subtitle">
              Connect a GitHub account or organization and link repositories to this project.
            </p>
          </div>
          <button
            className="operations-primary integrations-connect-btn"
            onClick={() => void handleConnectGitHub()}
            disabled={busyAction === "install" || busyAction === "callback"}
          >
            <Link2 size={15} />
            {busyAction === "install" ? "Redirecting…" : connections.length ? "Add / Configure GitHub" : "Connect GitHub"}
          </button>
        </div>

        {statusMessage && <div className="integrations-banner integrations-banner--success">{statusMessage}</div>}
        {error && <div className="operations-error integrations-banner">{error}</div>}

        {loading ? (
          <p className="operations-empty">Loading GitHub connections…</p>
        ) : connections.length === 0 ? (
          <p className="operations-empty">No GitHub installation connected to this organization yet.</p>
        ) : (
          <div className="integrations-connections">
            {connections.map((conn) => (
              <div
                key={conn.id}
                className={`integrations-connection-card ${conn.id === selectedConnectionId ? "active" : ""}`}
              >
                <button
                  type="button"
                  className="integrations-connection-select"
                  onClick={() => setSelectedConnectionId(conn.id)}
                >
                  <div>
                    <strong>{conn.display_name || `Installation ${conn.external_account_id}`}</strong>
                    <small>
                      {conn.external_account_type || "GitHub"} · Status: {conn.connection_status}
                    </small>
                  </div>
                  <span className="status status-done">{conn.connection_status}</span>
                </button>
                <button
                  type="button"
                  className="integrations-danger-btn"
                  onClick={() => void handleDisconnectGitHub(conn.id)}
                  disabled={busyAction === `disconnect-${conn.id}`}
                  title="Disconnect GitHub"
                >
                  <Unlink size={14} /> Disconnect
                </button>
              </div>
            ))}
          </div>
        )}
      </section>

      <section className="operations-panel">
        <h2>Connected Repositories ({connectedRepos.length})</h2>
        {connectedRepos.length === 0 ? (
          <p className="operations-empty">No repositories linked to this project yet. Connect a GitHub installation and select a repository below.</p>
        ) : (
          <div className="integrations-repo-list">
            {connectedRepos.map((repo) => {
              const isSyncing = busyAction === `sync-${repo.id}` || repo.sync_status === "running";
              const syncBadgeClass =
                repo.sync_status === "completed"
                  ? "status-done"
                  : repo.sync_status === "failed"
                    ? "status-blocked"
                    : repo.sync_status === "partial" || repo.sync_status === "running"
                      ? "status-in_progress"
                      : "";
              return (
                <div className="task-row integrations-repo-row integrations-repo-card" key={repo.id}>
                  <div className="integrations-repo-main">
                    <div className="integrations-repo-meta">
                      <GitBranch size={15} />
                      <div>
                        <strong>{repo.repository_full_name}</strong>
                        <small>
                          {repo.default_branch ? `Branch: ${repo.default_branch} · ` : ""}
                          Last sync:{" "}
                          {repo.last_successful_sync_at
                            ? new Date(repo.last_successful_sync_at).toLocaleString()
                            : "Never"}
                        </small>
                      </div>
                      <span className={`status ${syncBadgeClass}`}>{repo.sync_status || "idle"}</span>
                    </div>
                    <div className="integrations-sync-counts">
                      <span>Issues: <strong>{repo.issue_count ?? 0}</strong></span>
                      <span>PRs: <strong>{repo.pull_request_count ?? 0}</strong></span>
                      <span>Commits: <strong>{repo.commit_count ?? 0}</strong></span>
                      <span>Reviews: <strong>{repo.review_count ?? 0}</strong></span>
                    </div>
                    {repo.last_error_summary && (
                      <p className="integrations-sync-error">{repo.last_error_summary}</p>
                    )}
                  </div>
                  <div className="integrations-repo-actions">
                    <button
                      type="button"
                      className="integrations-link-btn"
                      onClick={() => void handleSyncRepo(repo)}
                      disabled={isSyncing || busyAction !== null}
                    >
                      <RefreshCw size={14} className={isSyncing ? "spin-icon" : ""} />
                      {isSyncing ? "Syncing…" : "Sync now"}
                    </button>
                    <button
                      type="button"
                      className="integrations-danger-btn"
                      onClick={() => void handleRemoveRepo(repo)}
                      disabled={busyAction === `unlink-${repo.id}` || isSyncing}
                    >
                      <Trash2 size={14} /> Remove
                    </button>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </section>

      {activeConnection && (
        <section className="operations-panel">
          <div className="operations-panel-header">
            <h2>Available Repositories ({activeConnection.display_name})</h2>
          </div>
          <div className="projects-toolbar integrations-search">
            <label>
              <Search size={15} />
              <input
                value={repoSearch}
                onChange={(event) => setRepoSearch(event.target.value)}
                placeholder="Search repositories"
              />
            </label>
          </div>
          {loadingRepos ? (
            <p className="operations-empty">Loading repositories from GitHub…</p>
          ) : filteredAvailableRepos.length === 0 ? (
            <p className="operations-empty">No matching repositories found for this installation.</p>
          ) : (
            <div className="integrations-repo-list">
              {filteredAvailableRepos.map((repo) => {
                const alreadyConnected = connectedRepoIds.has(repo.github_repository_id);
                return (
                  <div className="task-row integrations-repo-row" key={repo.github_repository_id}>
                    <div className="integrations-repo-meta">
                      <GitBranch size={15} />
                      <div>
                        <strong>{repo.repository_full_name}</strong>
                        <small>
                          {repo.private ? "Private" : "Public"}
                          {repo.default_branch ? ` · ${repo.default_branch}` : ""}
                        </small>
                      </div>
                    </div>
                    <button
                      type="button"
                      className="integrations-link-btn"
                      disabled={alreadyConnected || busyAction === `link-${repo.github_repository_id}`}
                      onClick={() => void handleAssociateRepo(repo)}
                    >
                      {alreadyConnected
                        ? "Connected"
                        : busyAction === `link-${repo.github_repository_id}`
                          ? "Connecting…"
                          : "Connect to project"}
                    </button>
                  </div>
                );
              })}
            </div>
          )}
        </section>
      )}
    </div>
  );
}
