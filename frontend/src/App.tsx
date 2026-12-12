import { useCallback, useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { GoogleLogin } from "@react-oauth/google";
import { AnimatePresence, motion, useReducedMotion } from "framer-motion";
import { useQuery } from "@tanstack/react-query";
import brandLogoUrl from "./assets/pagetrail-icon.png";
import Landing from "./Landing";
import Projects from "./Projects";
import Overview from "./Overview";
import GitHubSetup from "./GitHubSetup";
import Aurora from "./Aurora";
import BranchedMenu from "./components/BranchedMenu";
import GlideSelect from "./components/GlideSelect";
import LatticeLoader, { type LatticeStatusKind } from "./components/LatticeLoader";
import AuthLoadingScreen from "./components/AuthLoadingScreen";
import { ThemeSelector } from "./ThemeContext";
import { fetchJson, getErrorMessage } from "./apiQuery";
import { queryClient, queryTimes } from "./queryClient";
import { queryKeys } from "./queryKeys";
import {
  ArrowUp,
  Copy,
  FileText,
  FolderKanban,
  LogOut,
  LayoutDashboard,
  MessageSquare,
  MoreHorizontal,
  PanelLeftClose,
  PanelLeftOpen,
  Paperclip,
  Plus,
  Search,
  ThumbsDown,
  ThumbsUp,
  X,
} from "lucide-react";

type Conversation = {
  thread_id: string;
  name: string;
  updated_at?: string;
  context_type?: "personal" | "project" | "repository";
  project_id?: number | null;
  repository_id?: number | null;
  repository_full_name?: string | null;
};
type MessageSource = {
  type?: string;
  label: string;
  url?: string | null;
  source_id?: string | null;
  commit_sha?: string | null;
};
type MessageMetadata = {
  workflow_type?: string;
  read_only?: boolean;
  run_id?: number;
  streaming?: boolean;
  policy_name?: string;
  preferred_model?: string;
  attempted_models?: string[];
  requested_model?: string;
  model_used?: string;
  model_display_name?: string;
  provider_used?: string;
  fallback_used?: boolean;
  attempt_count?: number;
  failure_category?: string | null;
  routing_duration_ms?: number;
  request_id?: string;
  sources?: MessageSource[];
};
type LiveAgentStatus = {
  stage: string;
  detail: string;
  modelDisplayName?: string;
  statusKind: LatticeStatusKind;
};
type ChatMessage = {
  id?: number;
  role: "user" | "assistant";
  content: string;
  metadata?: MessageMetadata;
};
const HISTORY_PAGE_SIZE = 100;
type AssistantProject = { id: number; name: string };
type AssistantRepository = { id: number; repository_full_name: string };
type UploadedDoc = {
  filename: string;
  num_chunks?: number;
  size?: number;
};

type AuthTransitionState =
  | { phase: "idle" }
  | { phase: "authenticating" | "preparing"; message: string; detail: string }
  | { phase: "error"; message: string; error: string; canRetryProfile: boolean };

type AppRoute = "landing" | "login" | "signup" | "app" | "overview" | "projects" | "github-setup" | "not-found";

function routeForPath(pathname: string): AppRoute {
  if (pathname === "/") return "landing";
  if (pathname === "/login") return "login";
  if (pathname === "/signup") return "signup";
  if (pathname === "/overview") return "overview";
  if (pathname === "/app" || pathname.startsWith("/chat/")) return "app";
  if (pathname === "/projects" || pathname.startsWith("/projects/")) return "projects";
  if (pathname === "/github/setup") return "github-setup";
  return "not-found";
}

function protectedRedirect(): string {
  const redirect = new URLSearchParams(window.location.search).get("redirect");
  if (!redirect || !redirect.startsWith("/") || redirect.startsWith("//") || redirect.startsWith("/\\")) {
    return "/overview";
  }
  try {
    const parsed = new URL(redirect, window.location.origin);
    if (parsed.origin !== window.location.origin) {
      return "/overview";
    }
    const targetRoute = routeForPath(parsed.pathname);
    if (
      targetRoute === "app" ||
      targetRoute === "overview" ||
      targetRoute === "projects" ||
      targetRoute === "github-setup"
    ) {
      return `${parsed.pathname}${parsed.search}`;
    }
  } catch {
    return "/overview";
  }
  return "/overview";
}

function formatFileSize(bytes?: number): string {
  if (bytes === undefined || bytes === null || isNaN(bytes)) return "";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function publicErrorMessage(detail: unknown, fallback: string): string {
  const text = typeof detail === "string"
    ? detail
    : Array.isArray(detail) && detail[0] && typeof detail[0].msg === "string"
      ? detail[0].msg
      : fallback;
  if (text.includes("String should match pattern")) {
    return "Username can only contain letters, numbers, dots (.), underscores (_), and hyphens (-).";
  }
  if (
    /postgresql:\/\/|postgres:\/\/|DATABASE_|password|sslmode|supabase\.com:\d+/i.test(text)
  ) {
    return fallback;
  }
  return text;
}

const starterPrompts = [
  { icon: FileText, title: "Ask about uploaded files", text: "What are the key points in the documents I uploaded?" },
  { icon: MessageSquare, title: "Explore a question", text: "Explain this topic and include useful sources." },
  { icon: Search, title: "Search the web", text: "Look up the latest information about a topic." },
];

function BrandLogo({ size = 20 }: { size?: number }) {
  return (
    <img
      className="brand-logo-image"
      src={brandLogoUrl}
      width={size}
      height={size}
      alt=""
      aria-hidden="true"
    />
  );
}

function renderInline(text: string, keyPrefix: string): ReactNode[] {
  const nodes: ReactNode[] = [];
  const pattern = /(\*\*[^*]+?\*\*|`[^`]+`)/g;
  let last = 0;
  let match: RegExpExecArray | null;
  let index = 0;
  while ((match = pattern.exec(text)) !== null) {
    if (match.index > last) {
      nodes.push(text.slice(last, match.index));
    }
    const token = match[0];
    if (token.startsWith("**")) {
      nodes.push(<strong key={`${keyPrefix}-b-${index}`}>{token.slice(2, -2)}</strong>);
    } else {
      nodes.push(<code key={`${keyPrefix}-c-${index}`}>{token.slice(1, -1)}</code>);
    }
    last = match.index + token.length;
    index += 1;
  }
  if (last < text.length) {
    nodes.push(text.slice(last));
  }
  return nodes;
}

function AssistantText({ content }: { content: string }) {
  const blocks = content.split(/```/);
  const elements: ReactNode[] = [];

  blocks.forEach((block, index) => {
    if (index % 2 === 1) {
      const newline = block.indexOf("\n");
      const code = newline === -1 ? block : block.slice(newline + 1);
      elements.push(
        <pre key={`code-${index}`} className="message-code">
          <code>{code.replace(/\n$/, "")}</code>
        </pre>,
      );
      return;
    }

    let listItems: string[] = [];
    const flushList = () => {
      if (!listItems.length) return;
      const items = listItems;
      listItems = [];
      elements.push(
        <ul key={`ul-${index}-${elements.length}`} className="message-list-items">
          {items.map((item, itemIndex) => (
            <li key={itemIndex}>{renderInline(item, `li-${index}-${itemIndex}`)}</li>
          ))}
        </ul>,
      );
    };

    block.split("\n").forEach((line, lineIndex) => {
      const bullet = line.match(/^\s*[-*]\s+(.*)$/);
      if (bullet) {
        listItems.push(bullet[1]);
        return;
      }
      flushList();
      const heading = line.match(/^(#{1,3})\s+(.*)$/);
      if (heading) {
        const Tag = (`h${heading[1].length}` as "h1" | "h2" | "h3");
        elements.push(
          <Tag key={`h-${index}-${lineIndex}`} className="message-heading">
            {renderInline(heading[2], `h-${index}-${lineIndex}`)}
          </Tag>,
        );
        return;
      }
      if (!line.trim()) return;
      elements.push(
        <p key={`p-${index}-${lineIndex}`}>{renderInline(line, `p-${index}-${lineIndex}`)}</p>,
      );
    });
    flushList();
  });

  return <div className="message-text message-text--rich">{elements}</div>;
}

type AuthPageProps = {
  error: string;
  isSubmitting: boolean;
  isRegisterMode: boolean;
  onModeChange: (isRegisterMode: boolean) => void;
  onSubmit: (event: FormEvent<HTMLFormElement>) => void;
  onGoogleSuccess: (credential: string) => void;
  onGoogleError: () => void;
};

function AuthPage({
  error,
  isSubmitting,
  isRegisterMode,
  onModeChange,
  onSubmit,
  onGoogleSuccess,
  onGoogleError,
}: AuthPageProps) {
  const [showPassword, setShowPassword] = useState(false);
  const reduceMotion = useReducedMotion();
  return (
    <main className="login-page">
      <Aurora
        className="auth-aurora"
        colorStops={["#f07836", "#d95b1e", "#f5a572"]}
        amplitude={1}
        blend={0.5}
        height={0.45}
        speed={1}
        glow={0.6}
      />
      <section className="auth-shell" aria-labelledby="login-title">
        <aside className="auth-story">
          <a className="auth-brand" href="/" aria-label="Pagetrail home">
            <span className="brand-mark"><BrandLogo size={18} /></span>
            <span>Pagetrail</span>
          </a>
          <div className="auth-story-copy">
            <p>AI engineering workspace</p>
            <h1>Engineering work, in clearer view.</h1>
            <span>Projects, tasks, team notes and document-aware conversations in one workspace.</span>
          </div>
        </aside>
        <div className="login-card">
          <div className="auth-card-tools"><ThemeSelector /></div>
          <div className="login-heading">
            <AnimatePresence mode="wait" initial={false}>
              <motion.div
                key={isRegisterMode ? "register" : "login"}
                initial={reduceMotion ? false : { opacity: 0, y: 10 }}
                animate={{ opacity: 1, y: 0 }}
                exit={reduceMotion ? undefined : { opacity: 0, y: -8 }}
                transition={{ duration: reduceMotion ? 0 : 0.32, ease: [0.22, 1, 0.36, 1] }}
              >
                <p className="login-eyebrow">{isRegisterMode ? "Start creating" : "Welcome back"}</p>
                <h1 id="login-title">{isRegisterMode ? "Create your workspace" : "Continue to Pagetrail"}</h1>
                <p>{isRegisterMode
                  ? "Create an account to start organising projects."
                  : "Sign in to continue your projects and conversations."}</p>
              </motion.div>
            </AnimatePresence>
          </div>
          <form className="auth-form" onSubmit={onSubmit}>
            <label className="auth-field">
              <span>Username</span>
              <span className="auth-input-wrap">
                <input type="text" name="username" autoComplete="username" required minLength={3} maxLength={255} pattern="[A-Za-z0-9_.-]+" placeholder="alex.smith" title="Letters, numbers, dots, underscores, and hyphens only" />
              </span>
            </label>
            <label className="auth-field">
              <span>Password</span>
              <span className="auth-input-wrap">
                <input type={showPassword ? "text" : "password"} name="password" autoComplete={isRegisterMode ? "new-password" : "current-password"} required minLength={8} maxLength={128} placeholder="At least 8 characters" />
                <button type="button" className="password-toggle" onClick={() => setShowPassword((current) => !current)} aria-label={showPassword ? "Hide password" : "Show password"}>
                  {showPassword ? "Hide" : "Show"}
                </button>
              </span>
            </label>
            {error && <p className="auth-error" role="alert">{error}</p>}
            <button className="login-button" type="submit" disabled={isSubmitting}>
              <span>{isSubmitting ? "Please wait…" : isRegisterMode ? "Create account" : "Continue to Pagetrail"}</span>
              <ArrowUp size={17} />
            </button>
          </form>
          <div className="google-login-divider"><span>or</span></div>
          <div className="google-login">
            <GoogleLogin
              onSuccess={(response) => {
                if (response.credential) {
                  onGoogleSuccess(response.credential);
                } else {
                  onGoogleError();
                }
              }}
              onError={onGoogleError}
              useOneTap={false}
            />
          </div>
          <p className="auth-switch">
            {isRegisterMode ? "Already have an account?" : "New to Pagetrail?"}
            <button type="button" onClick={() => onModeChange(!isRegisterMode)}>
              {isRegisterMode ? "Log in" : "Create an account"}
            </button>
          </p>
          <p className="login-note">Private by design. Your conversations and documents belong to you.</p>
        </div>
      </section>
    </main>
  );
}

function App() {
  const [isLoggedIn, setIsLoggedIn] = useState<boolean>(() => {
    return !!localStorage.getItem("access_token");
  });
  const [querySessionId, setQuerySessionId] = useState<string | null>(() =>
    localStorage.getItem("access_token") ? crypto.randomUUID() : null,
  );
  const [locationPath, setLocationPath] = useState<string>(() => window.location.pathname);
  const [route, setRoute] = useState<AppRoute>(() => {
    const path = window.location.pathname;
    if (
      path === "/" &&
      new URLSearchParams(window.location.search).has("conversation") &&
      localStorage.getItem("access_token")
    ) {
      return "app";
    }
    if (path === "/" && localStorage.getItem("access_token")) {
      return "overview";
    }
    return routeForPath(path);
  });

  const [username, setUsername] = useState<string>(() => {
    return localStorage.getItem("username") || "GUEST";
  });

  const [threadId, setThreadId] = useState<string | null>(null);
  const [nextChatProjectId, setNextChatProjectId] = useState<number | null>(null);
  const [nextChatRepositoryId, setNextChatRepositoryId] = useState<number | null>(null);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [hasOlderHistory, setHasOlderHistory] = useState(false);
  const [loadingOlderHistory, setLoadingOlderHistory] = useState(false);
  const [input, setInput] = useState(() => {
    if (window.location.pathname === "/app") {
      return new URLSearchParams(window.location.search).get("prompt") || "";
    }
    return "";
  });
  const [loading, setLoading] = useState(false);

  const [sidebarOpen, setSidebarOpen] = useState<boolean>(() => {
    const saved = localStorage.getItem("sidebar_open");
    if (saved !== null) return saved === "true";
    return typeof window !== "undefined" ? window.innerWidth > 720 : true;
  });

  const [error, setError] = useState("");
  const [liveAgentStatus, setLiveAgentStatus] = useState<LiveAgentStatus | null>(null);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [isRegisterMode, setIsRegisterMode] = useState(false);
  const [authTransition, setAuthTransition] = useState<AuthTransitionState>({ phase: "idle" });
  const authInFlightRef = useRef(false);

  const [pendingFiles, setPendingFiles] = useState<File[]>([]);
  const [uploadingFiles, setUploadingFiles] = useState(false);
  const [uploadedDocuments, setUploadedDocuments] = useState<UploadedDoc[]>([]);

  const [openMenuId, setOpenMenuId] = useState<string | null>(null);
  const [accountMenuOpen, setAccountMenuOpen] = useState(false);
  const bottomRef = useRef<HTMLDivElement>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  const composerTextareaRef = useRef<HTMLTextAreaElement>(null);
  const logoutInProgressRef = useRef(false);
  const submitInFlightRef = useRef(false);
  const uploadInFlightRef = useRef(false);
  const streamAbortRef = useRef<AbortController | null>(null);
  const messageListRef = useRef<HTMLDivElement>(null);
  const isNearBottomRef = useRef(true);
  const olderHistoryInFlightRef = useRef(false);

  useEffect(() => {
    return () => {
      streamAbortRef.current?.abort();
    };
  }, []);

  const toggleSidebar = () => {
    setSidebarOpen((prev) => {
      const next = !prev;
      localStorage.setItem("sidebar_open", String(next));
      return next;
    });
  };

  const closeSidebar = () => {
    setSidebarOpen(false);
    localStorage.setItem("sidebar_open", "false");
  };

  const navigate = useCallback((path: string) => {
    window.history.pushState(null, "", path);
    const nextPathname = window.location.pathname;
    setLocationPath(nextPathname);
    setRoute(routeForPath(nextPathname));
    window.scrollTo({ top: 0, left: 0, behavior: "auto" });
  }, []);

  const handleLogout = useCallback(() => {
    if (logoutInProgressRef.current) return;
    logoutInProgressRef.current = true;
    queryClient.clear();
    localStorage.removeItem("access_token");
    setQuerySessionId(null);
    setIsLoggedIn(false);
    navigate("/");
    setMessages([]);
    setThreadId(null);
    setNextChatProjectId(null);
    setNextChatRepositoryId(null);
    setUploadedDocuments([]);
    setPendingFiles([]);
    setAccountMenuOpen(false);
  }, [navigate]);

  const enterApp = () => {
    navigate(isLoggedIn ? "/overview" : "/login");
  };

  const authenticatedFetch = useCallback(async (input: RequestInfo | URL, init: RequestInit = {}) => {
    const headers = new Headers(init.headers);
    const token = localStorage.getItem("access_token");
    if (token) headers.set("Authorization", `Bearer ${token}`);
    const response = await fetch(input, { ...init, headers });
    if (response.status === 401 && token) handleLogout();
    return response;
  }, [handleLogout]);

  const conversationsQuery = useQuery({
    queryKey: queryKeys.conversations(querySessionId ?? "inactive"),
    queryFn: ({ signal }) =>
      fetchJson<Conversation[]>(
        authenticatedFetch,
        "/api/conversations",
        signal,
        "Unable to load conversations.",
      ),
    enabled: isLoggedIn && querySessionId !== null,
    staleTime: queryTimes.conversationList,
  });
  const conversations = conversationsQuery.data ?? [];
  const assistantProjectsQuery = useQuery({
    queryKey: queryKeys.projectList(querySessionId ?? "inactive"),
    queryFn: ({ signal }) =>
      fetchJson<AssistantProject[]>(
        authenticatedFetch,
        "/api/projects?limit=200",
        signal,
        "Unable to load projects for assistant context.",
      ),
    enabled: isLoggedIn && route === "app" && querySessionId !== null,
    staleTime: queryTimes.projectList,
  });
  const assistantRepositoriesQuery = useQuery({
    queryKey: queryKeys.githubProjectRepositories(
      querySessionId ?? "inactive",
      nextChatProjectId ?? 0,
    ),
    queryFn: ({ signal }) => {
      if (nextChatProjectId === null) {
        throw new Error("Choose a project before loading its repositories.");
      }
      return fetchJson<AssistantRepository[]>(
        authenticatedFetch,
        `/api/projects/${nextChatProjectId}/integrations/github/repositories`,
        signal,
        "Unable to load linked repositories.",
      );
    },
    enabled: isLoggedIn && route === "app" && querySessionId !== null && nextChatProjectId !== null,
    staleTime: queryTimes.githubMetadata,
  });
  const activeConversation = conversations.find(
    (conversation) => conversation.thread_id === threadId,
  );
  const historyQuery = useQuery({
    queryKey: queryKeys.conversationHistory(querySessionId ?? "inactive", threadId ?? "none"),
    queryFn: ({ signal }) =>
      fetchJson<ChatMessage[]>(
        authenticatedFetch,
        `/api/conversations/${threadId}/messages?limit=${HISTORY_PAGE_SIZE}`,
        signal,
        "Unable to load conversation history.",
      ),
    enabled: isLoggedIn && route === "app" && querySessionId !== null && threadId !== null,
    staleTime: queryTimes.conversationHistory,
  });
  const attachmentsQuery = useQuery({
    queryKey: queryKeys.conversationAttachments(querySessionId ?? "inactive", threadId ?? "none"),
    queryFn: ({ signal }) =>
      fetchJson<UploadedDoc[]>(
        authenticatedFetch,
        `/api/conversations/${threadId}/files`,
        signal,
        "Unable to load conversation attachments.",
      ),
    enabled: isLoggedIn && route === "app" && querySessionId !== null && threadId !== null,
    staleTime: queryTimes.conversationAttachments,
  });

  useEffect(() => {
    if (historyQuery.data !== undefined && !submitInFlightRef.current) {
      setMessages(historyQuery.data);
      setHasOlderHistory(historyQuery.data.length >= HISTORY_PAGE_SIZE);
    }
  }, [historyQuery.data]);

  useEffect(() => {
    if (attachmentsQuery.data !== undefined) setUploadedDocuments(attachmentsQuery.data);
  }, [attachmentsQuery.data]);

  useEffect(() => {
    if (historyQuery.error) {
      setError(getErrorMessage(historyQuery.error, "Unable to load conversation history."));
    } else if (attachmentsQuery.error) {
      setError(getErrorMessage(attachmentsQuery.error, "Unable to load conversation attachments."));
    } else if (conversationsQuery.error) {
      setError(getErrorMessage(conversationsQuery.error, "Unable to load conversations."));
    }
  }, [attachmentsQuery.error, conversationsQuery.error, historyQuery.error]);

  useEffect(() => {
    const handleStorageChange = (event: StorageEvent) => {
      if (event.key !== "access_token") return;
      queryClient.clear();
      setMessages([]);
      setThreadId(null);
      setNextChatProjectId(null);
      setNextChatRepositoryId(null);
      setUploadedDocuments([]);
      setPendingFiles([]);
      logoutInProgressRef.current = !event.newValue;
      setQuerySessionId(event.newValue ? crypto.randomUUID() : null);
      setIsLoggedIn(Boolean(event.newValue));
      setUsername(localStorage.getItem("username") || "GUEST");
      if (!event.newValue) navigate("/");
    };
    window.addEventListener("storage", handleStorageChange);
    return () => window.removeEventListener("storage", handleStorageChange);
  }, [navigate]);

  const updateConversations = (update: (items: Conversation[]) => Conversation[]) => {
    if (!querySessionId) return;
    queryClient.setQueryData<Conversation[]>(
      queryKeys.conversations(querySessionId),
      (current) => update(current ?? []),
    );
  };

  const createConversationForScope = async (): Promise<Conversation | null> => {
    const payload = nextChatRepositoryId !== null && nextChatProjectId !== null
      ? {
        context_type: "repository",
        project_id: nextChatProjectId,
        repository_id: nextChatRepositoryId,
      }
      : nextChatProjectId !== null
        ? { context_type: "project", project_id: nextChatProjectId }
        : { context_type: "personal" };

    try {
      const response = await authenticatedFetch("/api/conversations", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) {
        throw new Error(publicErrorMessage(data.detail, "Unable to create a conversation."));
      }

      const conversation = data as Conversation;
      updateConversations((current) => [
        conversation,
        ...current.filter((item) => item.thread_id !== conversation.thread_id),
      ]);
      return conversation;
    } catch (createError) {
      setError(
        createError instanceof Error
          ? createError.message
          : "Unable to create a conversation.",
      );
      return null;
    }
  };

  const initializeAuthenticatedSession = useCallback(
    async (accessToken: string, fallbackUsername?: string) => {
      setAuthTransition({
        phase: "preparing",
        message: "Preparing your workspace...",
        detail: "Loading your profile and conversations...",
      });

      let profileUsername = fallbackUsername || "";
      try {
        const profileResponse = await fetch("/api/auth/me", {
          headers: { Authorization: `Bearer ${accessToken}` },
        });
        if (profileResponse.status === 401 || profileResponse.status === 403) {
          localStorage.removeItem("access_token");
          setAuthTransition({
            phase: "error",
            message: "Session expired",
            error: "Your authentication token is invalid or expired. Please sign in again.",
            canRetryProfile: false,
          });
          return;
        }
        if (!profileResponse.ok) {
          const profileError = await profileResponse.json().catch(() => ({}));
          setAuthTransition({
            phase: "error",
            message: "Unable to load your workspace",
            error: publicErrorMessage(
              profileError.detail,
              "Unable to load your profile right now. Your session is still active—please try again.",
            ),
            canRetryProfile: true,
          });
          return;
        }
        const profile = await profileResponse.json().catch(() => ({}));
        if (profile && typeof profile.username === "string" && profile.username) {
          profileUsername = profile.username;
        }
      } catch {
        setAuthTransition({
          phase: "error",
          message: "Unable to reach Pagetrail",
          error: "A network error occurred while loading your profile. Please check your connection and try again.",
          canRetryProfile: true,
        });
        return;
      }

      const resolvedUsername = profileUsername || localStorage.getItem("username") || "GUEST";
      const nextSessionId = crypto.randomUUID();

      queryClient.clear();
      logoutInProgressRef.current = false;
      localStorage.setItem("access_token", accessToken);
      localStorage.setItem("username", resolvedUsername);

      await queryClient
        .prefetchQuery({
          queryKey: queryKeys.conversations(nextSessionId),
          queryFn: ({ signal }) =>
            fetchJson<Conversation[]>(
              (input, init = {}) => {
                const headers = new Headers(init.headers);
                headers.set("Authorization", `Bearer ${accessToken}`);
                return fetch(input, { ...init, headers });
              },
              "/api/conversations",
              signal,
              "Unable to load conversations.",
            ),
        })
        .catch(() => undefined);

      setQuerySessionId(nextSessionId);
      setUsername(resolvedUsername);
      setIsLoggedIn(true);
      setIsRegisterMode(false);
      setAuthTransition({ phase: "idle" });
      navigate(protectedRedirect());
    },
    [navigate],
  );

  const handleAuthSubmit = async (e: FormEvent) => {
    e.preventDefault();
    if (authInFlightRef.current) return;
    authInFlightRef.current = true;
    setError("");
    setIsSubmitting(true);

    const target = e.currentTarget as HTMLFormElement;
    const userVal = (target.elements.namedItem("username") as HTMLInputElement).value.trim();
    const password = (target.elements.namedItem("password") as HTMLInputElement).value;
    const registering = route === "signup" || isRegisterMode;

    setAuthTransition({
      phase: "authenticating",
      message: registering ? "Creating your account..." : "Signing you in...",
      detail: "Verifying your credentials...",
    });

    try {
      if (registering) {
        const registrationResponse = await fetch("/api/auth/register", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ username: userVal, password }),
        });

        if (!registrationResponse.ok) {
          const errorData = await registrationResponse.json().catch(() => ({}));
          throw new Error(
            publicErrorMessage(
              errorData.detail,
              "Registration failed. Username might be taken.",
            ),
          );
        }
      }

      const formData = new URLSearchParams({ username: userVal, password });
      const tokenResponse = await fetch("/api/auth/login", {
        method: "POST",
        headers: { "Content-Type": "application/x-www-form-urlencoded" },
        body: formData,
      });

      if (!tokenResponse.ok) {
        const errorData = await tokenResponse.json().catch(() => ({}));
        throw new Error(
          publicErrorMessage(errorData.detail, "Invalid username or password."),
        );
      }

      const tokenData = (await tokenResponse.json()) as { access_token?: string };
      if (!tokenData.access_token) {
        throw new Error("Authentication failed. Please try again.");
      }
      localStorage.setItem("access_token", tokenData.access_token);
      localStorage.setItem("username", userVal);
      await initializeAuthenticatedSession(tokenData.access_token, userVal);
    } catch (err) {
      setAuthTransition({ phase: "idle" });
      setError(err instanceof Error ? err.message : "Authentication failed.");
    } finally {
      authInFlightRef.current = false;
      setIsSubmitting(false);
    }
  };

  const handleGoogleSuccess = async (credential: string) => {
    if (authInFlightRef.current) return;
    authInFlightRef.current = true;
    setError("");
    setIsSubmitting(true);
    setAuthTransition({
      phase: "authenticating",
      message: "Signing you in...",
      detail: "Verifying your Google account...",
    });

    try {
      const response = await fetch("/api/auth/google", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ credential }),
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) {
        throw new Error(publicErrorMessage(data.detail, "Google Sign-In failed."));
      }
      if (!data.access_token) {
        throw new Error("Google Sign-In failed. Please try again.");
      }
      localStorage.setItem("access_token", data.access_token);
      await initializeAuthenticatedSession(data.access_token);
    } catch (err) {
      setAuthTransition({ phase: "idle" });
      setError(err instanceof Error ? err.message : "Google Sign-In failed.");
    } finally {
      authInFlightRef.current = false;
      setIsSubmitting(false);
    }
  };

  const handleRetryWorkspaceInit = async () => {
    if (authInFlightRef.current) return;
    const token = localStorage.getItem("access_token");
    if (!token) {
      setAuthTransition({ phase: "idle" });
      return;
    }
    authInFlightRef.current = true;
    try {
      await initializeAuthenticatedSession(token);
    } finally {
      authInFlightRef.current = false;
    }
  };

  const handleReturnToLogin = () => {
    setAuthTransition({ phase: "idle" });
    setError("");
    if (route !== "login" && route !== "signup") {
      navigate("/login");
    }
  };

  useEffect(() => {
    const handlePopState = () => {
      const nextPathname = window.location.pathname;
      const nextRoute = routeForPath(nextPathname);
      setLocationPath(nextPathname);
      setRoute(nextRoute);
      window.requestAnimationFrame(() => {
        const hash = window.location.hash.slice(1);
        if (hash) {
          document.getElementById(hash)?.scrollIntoView({ block: "start", behavior: "auto" });
        } else {
          window.scrollTo({ top: 0, left: 0, behavior: "auto" });
        }
      });
    };
    window.addEventListener("popstate", handlePopState);
    return () => window.removeEventListener("popstate", handlePopState);
  }, []);

  useEffect(() => {
    const isPublicRoute = route === "landing" || route === "login" || route === "signup" || route === "github-setup" || route === "not-found";
    document.documentElement.classList.toggle("public-route", isPublicRoute);
    document.body.classList.toggle("public-route", isPublicRoute);
  }, [route]);

  useEffect(() => {
    if (route !== "app") return;
    const prompt = new URLSearchParams(window.location.search).get("prompt");
    if (prompt) setInput(prompt);
  }, [route]);

  useEffect(() => {
    if (!isLoggedIn || !querySessionId) return;
    const sharedThreadId = new URLSearchParams(window.location.search).get("conversation");
    if (sharedThreadId && conversations.some((conversation) => conversation.thread_id === sharedThreadId)) {
      void selectConversation(sharedThreadId);
    }
  }, [conversations, isLoggedIn, querySessionId]);

  useEffect(() => {
    if ((route === "app" || route === "overview" || route === "projects" || route === "github-setup") && !isLoggedIn) {
      navigate(`/login?redirect=${encodeURIComponent(`${window.location.pathname}${window.location.search}`)}`);
    }
  }, [route, isLoggedIn, navigate]);

  useEffect(() => {
    const el = composerTextareaRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 180)}px`;
  }, [input]);

  const lastScrolledThreadRef = useRef<string | null>(null);

  useEffect(() => {
    if (!bottomRef.current) return;
    const isThreadSwitch = lastScrolledThreadRef.current !== threadId;
    lastScrolledThreadRef.current = threadId;
    if (!isThreadSwitch && !isNearBottomRef.current) return;
    const reduceMotion = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
    bottomRef.current.scrollIntoView({
      behavior: isThreadSwitch || reduceMotion ? "auto" : "smooth",
      block: "end",
    });
  }, [messages, loading, threadId]);

  const activeProject = activeConversation?.project_id
    ? assistantProjectsQuery.data?.find((project) => project.id === activeConversation.project_id)
    : undefined;
  const currentContextLabel = !threadId
    ? nextChatProjectId === null
      ? "Personal (new chat)"
      : nextChatRepositoryId === null
        ? `Project: ${assistantProjectsQuery.data?.find((p) => p.id === nextChatProjectId)?.name || `#${nextChatProjectId}`} (new chat)`
        : `Project + Repository: ${assistantRepositoriesQuery.data?.find((r) => r.id === nextChatRepositoryId)?.repository_full_name || `#${nextChatRepositoryId}`} (new chat)`
    : !activeConversation
      ? "Loading conversation context"
      : activeConversation.context_type === "repository"
        ? `Project + Repository: ${activeProject?.name ? `${activeProject.name} / ` : ""}${activeConversation.repository_full_name || "Linked repository"}`
        : activeConversation.context_type === "project"
          ? `Project: ${activeProject?.name || "Project workspace"}`
          : "Personal";

  function selectConversation(id: string) {
    if (submitInFlightRef.current || uploadInFlightRef.current || olderHistoryInFlightRef.current) return;
    setThreadId(id);
    if (window.innerWidth <= 720) {
      closeSidebar();
    }
    setError("");
    setOpenMenuId(null);
    setPendingFiles([]);
    setMessages([]);
    setUploadedDocuments([]);
  }

  async function loadOlderHistory() {
    if (
      !threadId ||
      !querySessionId ||
      !messages.length ||
      !messages[0].id ||
      olderHistoryInFlightRef.current ||
      !hasOlderHistory
    ) return;

    const requestedThreadId = threadId;
    const requestedSessionId = querySessionId;
    const oldestMessageId = messages[0].id;
    const historyKey = queryKeys.conversationHistory(requestedSessionId, requestedThreadId);
    const listElement = messageListRef.current;
    const previousScrollHeight = listElement?.scrollHeight ?? 0;
    const previousScrollTop = listElement?.scrollTop ?? 0;

    olderHistoryInFlightRef.current = true;
    setLoadingOlderHistory(true);
    try {
      const response = await authenticatedFetch(
        `/api/conversations/${requestedThreadId}/messages?limit=${HISTORY_PAGE_SIZE}&before_id=${oldestMessageId}`,
      );
      const payload = await response.json().catch(() => ({}));
      if (!response.ok) {
        throw new Error(
          publicErrorMessage(payload.detail, "Unable to load older messages."),
        );
      }
      if (!Array.isArray(payload)) {
        throw new Error("The server returned an invalid conversation history page.");
      }

      const olderMessages = payload as ChatMessage[];
      const currentCached = queryClient.getQueryData<ChatMessage[]>(historyKey) ?? [];
      const knownIds = new Set(
        currentCached
          .map((message) => message.id)
          .filter((id): id is number => typeof id === "number"),
      );
      const uniqueOlderMessages = olderMessages.filter(
        (message) => message.id === undefined || !knownIds.has(message.id),
      );
      const mergedMessages = [...uniqueOlderMessages, ...currentCached];

      queryClient.setQueryData<ChatMessage[]>(historyKey, mergedMessages);
      if (threadId === requestedThreadId && querySessionId === requestedSessionId) {
        setMessages(mergedMessages);
      }
      setHasOlderHistory(olderMessages.length === HISTORY_PAGE_SIZE);

      window.requestAnimationFrame(() => {
        window.requestAnimationFrame(() => {
          if (!listElement || !listElement.isConnected) return;
          listElement.scrollTop =
            previousScrollTop + (listElement.scrollHeight - previousScrollHeight);
        });
      });
    } catch (historyError) {
      setError(
        historyError instanceof Error
          ? historyError.message
          : "Unable to load older messages.",
      );
    } finally {
      olderHistoryInFlightRef.current = false;
      setLoadingOlderHistory(false);
    }
  }

  async function shareConversation(conversation: Conversation) {
    const shareUrl = `${window.location.origin}/?conversation=${encodeURIComponent(conversation.thread_id)}`;
    try {
      await navigator.clipboard.writeText(shareUrl);
      setError(`Share link copied for "${conversation.name}".`);
    } catch {
      setError("Could not copy the share link. Please copy the page URL manually.");
    }
    setOpenMenuId(null);
  }

  async function removeConversation(conversation: Conversation) {
    if (submitInFlightRef.current || uploadInFlightRef.current || olderHistoryInFlightRef.current) return;
    if (!window.confirm(`Delete "${conversation.name}"? This cannot be undone.`)) return;

    try {
      const response = await authenticatedFetch(`/api/conversations/${conversation.thread_id}`, {
        method: "DELETE",
      });
      if (!response.ok) {
        const data = await response.json().catch(() => ({}));
        const fallback = response.status >= 500
          ? `The server could not delete this conversation (HTTP ${response.status}). Check the backend logs.`
          : response.status === 404
            ? "This conversation no longer exists or is not accessible."
            : `Unable to delete this conversation (HTTP ${response.status}).`;
        throw new Error(publicErrorMessage(data.detail, fallback));
      }

      updateConversations((current) =>
        current.filter((item) => item.thread_id !== conversation.thread_id),
      );
      if (querySessionId) {
        queryClient.removeQueries({
          queryKey: queryKeys.conversationHistory(querySessionId, conversation.thread_id),
        });
        queryClient.removeQueries({
          queryKey: queryKeys.conversationAttachments(querySessionId, conversation.thread_id),
        });
      }
      if (threadId === conversation.thread_id) {
        setThreadId(null);
        setMessages([]);
        setUploadedDocuments([]);
        setPendingFiles([]);
      }
      setOpenMenuId(null);
    } catch (deleteError) {
      setError(
        deleteError instanceof Error
          ? deleteError.message
          : "Unable to delete this conversation. Please retry.",
      );
    }
  }

  function newChat() {
    if (submitInFlightRef.current || uploadInFlightRef.current || olderHistoryInFlightRef.current) return;
    // A new chat is a local draft. Persist it only when the first message or
    // attachment is submitted, avoiding empty conversation rows on every click.
    setThreadId(null);
    setMessages([]);
    setUploadedDocuments([]);
    setPendingFiles([]);
    setError("");
    if (window.innerWidth <= 720) {
      closeSidebar();
    }
  }

  function handleFileSelection(event: React.ChangeEvent<HTMLInputElement>) {
    if (submitInFlightRef.current || uploadInFlightRef.current) return;
    const selectedFiles = Array.from(event.target.files || []);
    if (!selectedFiles.length) return;

    const validExtensions = [".pdf", ".docx", ".txt", ".md"];
    const validFiles: File[] = [];
    const errors: string[] = [];

    for (const file of selectedFiles) {
      const ext = file.name.slice(file.name.lastIndexOf(".")).toLowerCase();
      if (!validExtensions.includes(ext)) {
        errors.push(`"${file.name}" has an unsupported format. Supported: .pdf, .docx, .txt, .md`);
        continue;
      }
      if (file.size > 10 * 1024 * 1024) {
        errors.push(`"${file.name}" exceeds the 10 MB size limit.`);
        continue;
      }
      if (pendingFiles.some((f) => f.name === file.name && f.size === file.size)) {
        continue;
      }
      validFiles.push(file);
    }

    if (errors.length > 0) {
      setError(errors.join(" "));
    } else {
      setError("");
    }

    if (validFiles.length > 0) {
      setPendingFiles((prev) => [...prev, ...validFiles]);
    }

    if (fileRef.current) {
      fileRef.current.value = "";
    }
  }

  function handleRemovePendingFile(indexToRemove: number) {
    if (submitInFlightRef.current || uploadInFlightRef.current) return;
    setPendingFiles((prev) => prev.filter((_, idx) => idx !== indexToRemove));
    if (fileRef.current) fileRef.current.value = "";
  }

  function handleClearPendingFiles() {
    if (submitInFlightRef.current || uploadInFlightRef.current) return;
    setPendingFiles([]);
    if (fileRef.current) fileRef.current.value = "";
  }

  async function handleUploadFiles() {
    if (
      !pendingFiles.length ||
      uploadInFlightRef.current ||
      submitInFlightRef.current
    ) return;

    uploadInFlightRef.current = true;
    setUploadingFiles(true);
    setError("");

    try {
      let activeThread = threadId;
      if (!activeThread) {
        const conversation = await createConversationForScope();
        if (!conversation) return;
        activeThread = conversation.thread_id;
        setThreadId(activeThread);
      }

      const filesToUpload = [...pendingFiles];
      const successfullyUploaded: UploadedDoc[] = [];
      const failedFileNames: string[] = [];

      for (const file of filesToUpload) {
        const form = new FormData();
        form.append("file", file);
        try {
          const response = await authenticatedFetch(`/api/conversations/${activeThread}/files`, {
            method: "POST",
            body: form,
          });

          if (!response.ok) {
            const errorData = await response.json().catch(() => ({}));
            throw new Error(
              publicErrorMessage(
                errorData.detail,
                `Failed to upload "${file.name}".`,
              ),
            );
          }

          const data = await response.json();
          successfullyUploaded.push({
            filename: data.filename || file.name,
            num_chunks: data.num_chunks,
            size: file.size,
          });
        } catch (uploadError) {
          failedFileNames.push(file.name);
          setError(uploadError instanceof Error ? uploadError.message : `Failed to upload "${file.name}".`);
        }
      }

      if (successfullyUploaded.length > 0) {
        setUploadedDocuments((prev) => {
          const existingSet = new Set(prev.map((d) => d.filename));
          const newlyAdded = successfullyUploaded.filter((d) => !existingSet.has(d.filename));
          return [...prev, ...newlyAdded];
        });
        if (querySessionId) {
          await queryClient.invalidateQueries({
            queryKey: queryKeys.conversationAttachments(querySessionId, activeThread),
          });
        }
      }

      if (failedFileNames.length === 0) {
        setPendingFiles([]);
      } else {
        setPendingFiles((prev) => prev.filter((f) => failedFileNames.includes(f.name)));
      }
    } catch (uploadError) {
      setError(uploadError instanceof Error ? uploadError.message : "Unable to upload files.");
    } finally {
      uploadInFlightRef.current = false;
      setUploadingFiles(false);
      if (fileRef.current) fileRef.current.value = "";
    }
  }

  async function handleRemoveUploadedDocument(filename: string) {
    if (!threadId) return;
    try {
      const response = await authenticatedFetch(
        `/api/conversations/${threadId}/files/${encodeURIComponent(filename)}`,
        { method: "DELETE" },
      );
      if (response.ok) {
        setUploadedDocuments((prev) => prev.filter((d) => d.filename !== filename));
        if (querySessionId) {
          await queryClient.invalidateQueries({
            queryKey: queryKeys.conversationAttachments(querySessionId, threadId),
          });
        }
      } else {
        setError(`Unable to remove "${filename}".`);
      }
    } catch {
      setError(`Unable to remove "${filename}".`);
    }
  }

  async function submitMessage(event?: FormEvent) {
    event?.preventDefault();
    const trimmed = input.trim();
    if (
      !trimmed ||
      submitInFlightRef.current ||
      uploadInFlightRef.current ||
      loading ||
      uploadingFiles ||
      (threadId !== null && historyQuery.isFetching)
    ) return;

    // React state updates are asynchronous. Lock synchronously so repeated
    // Enter presses/clicks cannot create multiple conversations while awaiting
    // POST /api/conversations.
    submitInFlightRef.current = true;
    setLoading(true);

    let activeThread = threadId;
    let historyKey: ReturnType<typeof queryKeys.conversationHistory> | null = null;
    try {
      if (!activeThread) {
        const conversation = await createConversationForScope();
        if (!conversation) return;
        activeThread = conversation.thread_id;
        if (querySessionId) {
          historyKey = queryKeys.conversationHistory(querySessionId, activeThread);
          queryClient.setQueryData<ChatMessage[]>(historyKey, []);
        }
        setThreadId(activeThread);
      } else if (querySessionId) {
        historyKey = queryKeys.conversationHistory(querySessionId, activeThread);
      }

      setError("");
      setInput("");
      setLiveAgentStatus({
        stage: "understanding",
        detail: "Understanding your request...",
        statusKind: "thinking",
      });
      const userMessage: ChatMessage = { role: "user", content: trimmed };
      const placeholderAssistant: ChatMessage = {
        role: "assistant",
        content: "",
        metadata: { streaming: true },
      };
      setMessages((current) => [...current, userMessage, placeholderAssistant]);

      const abortController = new AbortController();
      streamAbortRef.current = abortController;

      const response = await authenticatedFetch("/api/chat/stream", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Accept: "text/event-stream",
        },
        body: JSON.stringify({ thread_id: activeThread, message: trimmed }),
        signal: abortController.signal,
      });

      if (!response.ok) {
        const data = await response.json().catch(() => ({}));
        throw new Error(publicErrorMessage(data.detail, "Something went wrong."));
      }
      if (!response.body) {
        throw new Error("Streaming response body is unavailable.");
      }

      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      let finalAssistantMessage: ChatMessage | null = null;
      let streamErrorMessage: string | null = null;

      const processSseFrame = (rawFrame: string) => {
        const lines = rawFrame.split(/\r?\n/);
        let eventName = "message";
        const dataLines: string[] = [];
        for (const line of lines) {
          if (line.startsWith("event:")) {
            eventName = line.slice(6).trim();
          } else if (line.startsWith("data:")) {
            dataLines.push(line.slice(5).trimStart());
          }
        }
        if (!dataLines.length) return;
        const payloadText = dataLines.join("\n");
        let payload: Record<string, unknown> = {};
        try {
          payload = JSON.parse(payloadText) as Record<string, unknown>;
        } catch {
          return;
        }

        if (eventName === "meta") {
          setMessages((current) => {
            if (!current.length) return current;
            const next = [...current];
            const last = next[next.length - 1];
            if (last?.role === "assistant") {
              next[next.length - 1] = {
                ...last,
                metadata: {
                  ...(last.metadata ?? {}),
                  workflow_type: typeof payload.workflow_type === "string" ? payload.workflow_type : undefined,
                  read_only: typeof payload.read_only === "boolean" ? payload.read_only : undefined,
                  run_id: typeof payload.run_id === "number" ? payload.run_id : undefined,
                  streaming: true,
                },
              };
            }
            return next;
          });
        } else if (eventName === "status") {
          const messageText = typeof payload.message === "string" ? payload.message : "";
          const stageName = typeof payload.stage === "string" ? payload.stage : "thinking";
          if (messageText) {
            setLiveAgentStatus((current) => ({
              stage: stageName,
              detail: messageText,
              modelDisplayName: current?.modelDisplayName,
              statusKind: current?.statusKind ?? "thinking",
            }));
          }
        } else if (eventName === "model_attempt") {
          const displayName =
            typeof payload.display_name === "string"
              ? payload.display_name
              : typeof payload.model === "string"
                ? payload.model
                : undefined;
          if (displayName) {
            setLiveAgentStatus({
              stage: "model_attempt",
              detail: `Trying ${displayName}...`,
              modelDisplayName: displayName,
              statusKind: "attempt",
            });
          }
        } else if (eventName === "model_fallback") {
          const nextName =
            typeof payload.next_display_name === "string"
              ? payload.next_display_name
              : typeof payload.next_model === "string"
                ? payload.next_model
                : undefined;
          const fallbackMsg =
            typeof payload.message === "string"
              ? payload.message
              : nextName
                ? `Switching to ${nextName}...`
                : "Switching to fallback model...";
          setLiveAgentStatus({
            stage: "model_fallback",
            detail: fallbackMsg,
            modelDisplayName: nextName,
            statusKind: "fallback",
          });
        } else if (eventName === "model_selected") {
          const displayName =
            typeof payload.display_name === "string"
              ? payload.display_name
              : typeof payload.actual_model === "string"
                ? payload.actual_model
                : undefined;
          if (displayName) {
            setLiveAgentStatus({
              stage: "generating",
              detail: `Generating your response with ${displayName}...`,
              modelDisplayName: displayName,
              statusKind: "generating",
            });
          }
        } else if (eventName === "delta") {
          const deltaText = typeof payload.text === "string" ? payload.text : "";
          if (!deltaText) return;
          setMessages((current) => {
            if (!current.length) return current;
            const next = [...current];
            const last = next[next.length - 1];
            if (last?.role === "assistant") {
              next[next.length - 1] = {
                ...last,
                content: `${last.content}${deltaText}`,
              };
            }
            return next;
          });
        } else if (eventName === "done") {
          finalAssistantMessage = {
            role: "assistant",
            content: typeof payload.content === "string" ? payload.content : "",
            metadata: (payload.metadata as MessageMetadata | undefined) ?? {},
          };
        } else if (eventName === "error") {
          streamErrorMessage = publicErrorMessage(payload.detail, "Unable to generate a response. Please try again.");
        }
      };

      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const frames = buffer.split(/\r?\n\r?\n/);
        buffer = frames.pop() ?? "";
        for (const frame of frames) {
          if (frame.trim()) processSseFrame(frame);
        }
      }
      if (buffer.trim()) {
        processSseFrame(buffer);
      }

      if (streamErrorMessage) {
        throw new Error(streamErrorMessage);
      }
      if (!finalAssistantMessage) {
        throw new Error("The response stream ended unexpectedly. Please try again.");
      }

      const confirmedAssistant = finalAssistantMessage;
      setMessages((current) => {
        if (!current.length) return [userMessage, confirmedAssistant];
        const next = [...current];
        next[next.length - 1] = confirmedAssistant;
        return next;
      });
      if (historyKey) {
        queryClient.setQueryData<ChatMessage[]>(
          historyKey,
          (current) => [...(current ?? []), userMessage, confirmedAssistant],
        );
      }
      updateConversations((current) =>
        current.map((conversation) =>
          conversation.thread_id === activeThread
            ? { ...conversation, name: trimmed.slice(0, 48), updated_at: new Date().toISOString() }
            : conversation,
        ),
      );
    } catch (submitError) {
      setMessages((current) => {
        if (current.length >= 2 && current[current.length - 1]?.role === "assistant" && current[current.length - 2]?.role === "user") {
          return current.slice(0, -2);
        }
        return current;
      });
      setInput((current) => current || trimmed);
      if (!(submitError instanceof DOMException && submitError.name === "AbortError")) {
        setError(submitError instanceof Error ? submitError.message : "Unable to send message.");
      }
    } finally {
      streamAbortRef.current = null;
      submitInFlightRef.current = false;
      setLoading(false);
      setLiveAgentStatus(null);
    }
  }

  if (route === "landing") {
    return (
      <Landing
        onEnterApp={enterApp}
        onLogin={() => navigate("/login")}
        onSignup={() => navigate("/signup")}
      />
    );
  }

  if (route === "login" || route === "signup") {
    if (authTransition.phase !== "idle") {
      return (
        <AuthLoadingScreen
          phase={authTransition.phase}
          message={authTransition.message}
          detail={authTransition.phase === "error" ? undefined : authTransition.detail}
          error={authTransition.phase === "error" ? authTransition.error : undefined}
          canRetry={authTransition.phase === "error" ? authTransition.canRetryProfile : false}
          onRetry={handleRetryWorkspaceInit}
          onReturnToLogin={handleReturnToLogin}
        />
      );
    }
    return (
      <AuthPage
        error={error}
        isSubmitting={isSubmitting}
        isRegisterMode={route === "signup" || isRegisterMode}
        onModeChange={(registerMode) => {
          setIsRegisterMode(registerMode);
          setError("");
          navigate(registerMode ? "/signup" : "/login");
        }}
        onSubmit={handleAuthSubmit}
        onGoogleSuccess={handleGoogleSuccess}
        onGoogleError={() => setError("Google Sign-In failed. Please try again.")}
      />
    );
  }

  if (route === "app" && !isLoggedIn) {
    return (
      <AuthLoadingScreen
        phase="authenticating"
        message="Checking authentication..."
        detail="Verifying your session..."
      />
    );
  }

  if (route === "github-setup") {
    if (!isLoggedIn || !querySessionId) {
      return (
        <AuthLoadingScreen
          phase="authenticating"
          message="Checking authentication..."
          detail="Verifying your session..."
        />
      );
    }
    return (
      <GitHubSetup
        authenticatedFetch={authenticatedFetch}
        navigate={navigate}
        sessionId={querySessionId}
      />
    );
  }

  if (route === "projects") {
    if (!isLoggedIn || !querySessionId) {
      navigate(`/login?redirect=${encodeURIComponent(window.location.pathname)}`);
      return (
        <AuthLoadingScreen
          phase="authenticating"
          message="Checking authentication..."
          detail="Verifying your session..."
        />
      );
    }
    return (
      <Projects
        key={locationPath}
        authenticatedFetch={authenticatedFetch}
        navigate={navigate}
        username={username}
        sessionId={querySessionId}
      />
    );
  }

  if (route === "overview") {
    if (!isLoggedIn || !querySessionId) {
      navigate(`/login?redirect=${encodeURIComponent(window.location.pathname)}`);
      return (
        <AuthLoadingScreen
          phase="authenticating"
          message="Checking authentication..."
          detail="Verifying your session..."
        />
      );
    }
    return (
      <Overview
        authenticatedFetch={authenticatedFetch}
        navigate={navigate}
        username={username}
        sessionId={querySessionId}
        onLogout={handleLogout}
      />
    );
  }

  if (route === "not-found") {
    return (
      <main className="login-page">
        <section className="login-card">
          <div className="login-brand">
            <span className="brand-mark"><BrandLogo size={18} /></span>
            <span>Pagetrail</span>
          </div>
          <div className="login-heading">
            <p className="login-eyebrow">Page not found</p>
            <h1>That trail ends here.</h1>
            <p>The page you requested does not exist.</p>
          </div>
          <button className="login-button" type="button" onClick={() => navigate("/")}>
            <span>Back to Pagetrail</span>
            <ArrowUp size={17} />
          </button>
        </section>
      </main>
    );
  }

  return (
    <div className="app-shell">
      <aside className={`sidebar ${sidebarOpen ? "sidebar--open" : "sidebar--closed"}`}>
        <div className="sidebar-header">
          <div className="sidebar-top">
            <button className="brand" onClick={newChat} aria-label="Start a new chat" disabled={loading || uploadingFiles}>
              <span className="brand-mark"><BrandLogo size={18} /></span>
              <span>Pagetrail</span>
            </button>
            <button
              className="icon-button sidebar-close"
              onClick={closeSidebar}
              aria-label="Hide sidebar"
              title="Hide sidebar"
            >
              <PanelLeftClose size={18} />
            </button>
          </div>
          <BranchedMenu
            className="workspace-navigation"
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
            activeValue={route === "app" ? "assistant" : route}
            onSelect={(value) => navigate(value === "assistant" ? "/app" : `/${value}`)}
          />
          <button className="new-chat" onClick={newChat} disabled={loading || uploadingFiles}>
            <Plus size={17} /> New chat <span className="shortcut">Ctrl K</span>
          </button>
          <div className="sidebar-search">
            <Search size={16} />
            <input placeholder="Search chats" />
          </div>
        </div>

        <div className="sidebar-scroll-area">
          <div className="history-heading">Conversations <MoreHorizontal size={17} /></div>
          <nav className="history-list">
            {conversations.length === 0 && <p className="empty-history">Your recent conversations will appear here.</p>}
            {conversations.map((conversation) => (
              <div key={conversation.thread_id} className={`history-item ${conversation.thread_id === threadId ? "active" : ""}`}>
                <button className="history-select" onClick={() => selectConversation(conversation.thread_id)} disabled={loading || uploadingFiles}>
                  <MessageSquare size={15} /><span>{conversation.name}</span>
                </button>
                <button
                  className="history-menu-button"
                  disabled={loading || uploadingFiles}
                  aria-label={`Actions for ${conversation.name}`}
                  aria-expanded={openMenuId === conversation.thread_id}
                  onClick={(event) => {
                    event.stopPropagation();
                    setOpenMenuId((current) => current === conversation.thread_id ? null : conversation.thread_id);
                  }}
                >
                  <MoreHorizontal size={17} />
                </button>
                {openMenuId === conversation.thread_id && (
                  <div className="history-menu">
                    <button onClick={() => shareConversation(conversation)}><Copy size={14} /> Share</button>
                    <button className="danger" onClick={() => removeConversation(conversation)}><X size={14} /> Delete</button>
                  </div>
                )}
              </div>
            ))}
          </nav>

          {uploadedDocuments.length > 0 && (
            <div className="sidebar-documents">
              <div className="history-heading">Documents ({uploadedDocuments.length})</div>
              <div className="sidebar-doc-list">
                {uploadedDocuments.map((doc, idx) => (
                  <div key={idx} className="sidebar-doc-item" title={doc.filename}>
                    <FileText size={14} />
                    <span>{doc.filename}</span>
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>

        <div className="sidebar-footer">
          <div className="account-menu-wrap">
            <button
              className="account-card"
              aria-label="Open account menu"
              aria-expanded={accountMenuOpen}
              aria-haspopup="menu"
              onClick={() => setAccountMenuOpen((current) => !current)}
            >
              <span className="avatar">{username?.trim() ? username.trim().charAt(0).toUpperCase() : "?"}</span>
              <span><strong>{username}</strong><small>Free plan</small></span>
              <MoreHorizontal size={17} />
            </button>
            {accountMenuOpen && (
              <div className="account-menu" role="menu">
                <button
                  className="danger"
                  role="menuitem"
                  onClick={handleLogout}
                >
                  <LogOut size={14} /> Sign out
                </button>
              </div>
            )}
          </div>
        </div>
      </aside>

      {sidebarOpen && <button className="sidebar-backdrop" onClick={closeSidebar} aria-label="Close sidebar" />}

      <main className="main-panel">
        <header className="topbar">
          <div className="topbar-left">
            <button
              className="icon-button sidebar-toggle"
              onClick={toggleSidebar}
              aria-label={sidebarOpen ? "Hide sidebar" : "Show sidebar"}
              title={sidebarOpen ? "Hide sidebar" : "Show sidebar"}
            >
              {sidebarOpen ? <PanelLeftClose size={19} /> : <PanelLeftOpen size={19} />}
            </button>
            <div
              className="assistant-workflow-label"
              title="Pagetrail automatically selects the best available model and handles failover."
              aria-label="Automatic model routing"
            >
              <span className="status-dot" aria-hidden="true" />{" "}
              {liveAgentStatus?.modelDisplayName
                ? `Auto · ${liveAgentStatus.modelDisplayName}`
                : "Auto · Pagetrail Routing"}
            </div>
          </div>
          <div className="topbar-actions">
            <ThemeSelector />
            <button className="icon-button" aria-label="Share chat"><MoreHorizontal size={19} /></button>
            <span className="avatar small" aria-hidden="true">
              {username?.trim() ? username.trim().charAt(0).toUpperCase() : "?"}
            </span>
          </div>
        </header>

        <section className={`chat-stage ${messages.length ? "chat-stage--active" : ""}`}>
          <div className="assistant-context-bar">
            <div className="assistant-current-context">
              <span>Current chat</span>
              <strong>{currentContextLabel}</strong>
            </div>
            <div className="assistant-next-context">
              <span className="assistant-context-label">New chat context</span>
              <GlideSelect
                className="assistant-scope-select"
                ariaLabel="New chat project context"
                disabled={loading || uploadingFiles}
                value={nextChatProjectId === null ? "personal" : String(nextChatProjectId)}
                options={[
                  { value: "personal", label: "Personal context" },
                  ...(assistantProjectsQuery.data ?? []).map((project) => ({
                    value: String(project.id),
                    label: project.name,
                  })),
                ]}
                onChange={(value) => {
                  if (submitInFlightRef.current || uploadInFlightRef.current) return;
                  const nextProject = value === "personal" ? null : Number(value);
                  const hadPendingFiles = pendingFiles.length > 0;
                  setNextChatProjectId(nextProject);
                  setNextChatRepositoryId(null);
                  if (threadId !== null) {
                    setThreadId(null);
                    setMessages([]);
                    setUploadedDocuments([]);
                    setPendingFiles([]);
                    setError(
                      hadPendingFiles
                        ? "Switched to a new chat for the selected scope. Pending attachments were cleared; your draft message was kept."
                        : "",
                    );
                  }
                }}
                size="sm"
                menuWidth={240}
                placeholder="Personal"
              />
              {nextChatProjectId !== null && (
                <GlideSelect
                  className="assistant-scope-select"
                  ariaLabel="Repository for new chats"
                  disabled={loading || uploadingFiles || assistantRepositoriesQuery.isLoading}
                  value={nextChatRepositoryId === null ? "project-only" : String(nextChatRepositoryId)}
                  options={[
                    {
                      value: "project-only",
                      label:
                        !assistantRepositoriesQuery.isLoading &&
                          (assistantRepositoriesQuery.data ?? []).length === 0
                          ? "Project only (no linked repos)"
                          : "Project only",
                    },
                    ...(assistantRepositoriesQuery.data ?? []).map((repository) => ({
                      value: String(repository.id),
                      label: `Project + Repository: ${repository.repository_full_name}`,
                    })),
                  ]}
                  onChange={(value) => {
                    if (submitInFlightRef.current || uploadInFlightRef.current) return;
                    const hadPendingFiles = pendingFiles.length > 0;
                    setNextChatRepositoryId(value === "project-only" ? null : Number(value));
                    if (threadId !== null) {
                      setThreadId(null);
                      setMessages([]);
                      setUploadedDocuments([]);
                      setPendingFiles([]);
                      setError(
                        hadPendingFiles
                          ? "Switched to a new chat for the selected scope. Pending attachments were cleared; your draft message was kept."
                          : "",
                      );
                    }
                  }}
                  size="sm"
                  menuWidth={280}
                  placeholder="Project only"
                />
              )}
              <small>
                {nextChatProjectId === null
                  ? "Personal documents & memory."
                  : nextChatRepositoryId === null
                    ? "Project tasks, notes & documents."
                    : "Project + linked GitHub repository."}
              </small>
            </div>
            {assistantProjectsQuery.error && (
              <span className="assistant-context-error" role="status">
                {getErrorMessage(assistantProjectsQuery.error, "Unable to load projects.")}
              </span>
            )}
            {assistantRepositoriesQuery.error && (
              <span className="assistant-context-error" role="status">
                {getErrorMessage(assistantRepositoriesQuery.error, "Unable to load repositories.")}
              </span>
            )}
          </div>
          {messages.length === 0 ? (
            <div className="welcome">
              <div className="welcome-orb"><BrandLogo size={24} /></div>
              <p className="welcome-eyebrow">Pagetrail assistant</p>
              <h1>Start with a question or file.</h1>
              <p>Ask about documents uploaded to a conversation. Web search may be available depending on workspace configuration.</p>
              <p className="welcome-attachment-hint"><Paperclip size={14} aria-hidden="true" /> Add a PDF, DOCX, TXT, or Markdown file from the composer below.</p>
              <div className="prompt-grid">
                {starterPrompts.map(({ icon: Icon, title, text }) => (
                  <button key={title} className="prompt-card" onClick={() => setInput(text)}>
                    <Icon size={16} aria-hidden="true" />
                    <span>{title}</span>
                    <small>{text}</small>
                    <ArrowUp size={15} aria-hidden="true" />
                  </button>
                ))}
              </div>
            </div>
          ) : (
            <div
              ref={messageListRef}
              className="message-list"
              onScroll={() => {
                const el = messageListRef.current;
                if (!el) return;
                const distanceFromBottom = el.scrollHeight - el.scrollTop - el.clientHeight;
                isNearBottomRef.current = distanceFromBottom <= 120;
              }}
            >
              {hasOlderHistory && (
                <div className="history-load-older-wrap">
                  <button
                    type="button"
                    className="history-load-older"
                    onClick={loadOlderHistory}
                    disabled={loadingOlderHistory || loading || uploadingFiles}
                  >
                    {loadingOlderHistory ? "Loading older messages…" : "Load older messages"}
                  </button>
                </div>
              )}
              {messages.map((message, index) => (
                <Message
                  key={`${message.role}-${message.id ?? index}`}
                  message={message}
                  liveStatus={index === messages.length - 1 ? liveAgentStatus : null}
                />
              ))}
              {loading && !messages[messages.length - 1]?.metadata?.streaming && (
                <div className="message-row assistant">
                  <div className="assistant-avatar"><BrandLogo size={15} /></div>
                  <LatticeLoader
                    label="Pagetrail is thinking"
                    detail={liveAgentStatus?.detail}
                    modelBadge={liveAgentStatus?.modelDisplayName}
                    statusKind={liveAgentStatus?.statusKind}
                  />
                </div>
              )}
              <div ref={bottomRef} />
            </div>
          )}

          {error && <div className="error-banner">{error}</div>}

          {/* Uploaded Documents List */}
          {uploadedDocuments.length > 0 && (
            <div className="document-list-container" aria-label="Document list">
              <div className="document-list-header">
                <div className="document-list-title">
                  <FileText size={15} />
                  <span>Document list ({uploadedDocuments.length})</span>
                </div>
              </div>
              <div className="document-list" role="list">
                {uploadedDocuments.map((doc, idx) => (
                  <div key={`${doc.filename}-${idx}`} className="document-item" role="listitem">
                    <FileText size={15} className="document-icon" />
                    <span className="document-name" title={doc.filename}>{doc.filename}</span>
                    {doc.size ? (
                      <span className="document-meta">{formatFileSize(doc.size)}</span>
                    ) : doc.num_chunks ? (
                      <span className="document-meta">{doc.num_chunks} chunk{doc.num_chunks > 1 ? "s" : ""}</span>
                    ) : null}
                    <span className="document-badge">Indexed</span>
                    <button
                      type="button"
                      className="document-remove"
                      onClick={() => handleRemoveUploadedDocument(doc.filename)}
                      aria-label={`Remove document ${doc.filename}`}
                      title="Remove document"
                    >
                      <X size={13} />
                    </button>
                  </div>
                ))}
              </div>
            </div>
          )}

          {/* Pending Files Preview List */}
          {pendingFiles.length > 0 && (
            <div className="file-preview-card" aria-label="File preview list">
              <div className="file-preview-header">
                <div className="file-preview-title">
                  <Paperclip size={14} />
                  <span>Files ready to upload ({pendingFiles.length})</span>
                </div>
                <button
                  type="button"
                  className="file-preview-clear"
                  onClick={handleClearPendingFiles}
                  disabled={uploadingFiles}
                >
                  Clear all
                </button>
              </div>

              <div className="file-preview-list" role="list">
                {pendingFiles.map((file, index) => (
                  <div key={`${file.name}-${index}`} className="file-preview-item" role="listitem">
                    <div className="file-preview-info">
                      <FileText size={15} className="file-preview-icon" />
                      <span className="file-preview-name" title={file.name}>{file.name}</span>
                      <span className="file-preview-size">{formatFileSize(file.size)}</span>
                    </div>
                    <button
                      type="button"
                      className="file-preview-remove"
                      onClick={() => handleRemovePendingFile(index)}
                      disabled={uploadingFiles}
                      aria-label={`Remove ${file.name}`}
                      title="Remove file"
                    >
                      <X size={14} />
                    </button>
                  </div>
                ))}
              </div>

              <div className="file-preview-actions">
                <button
                  type="button"
                  className="upload-confirm-button"
                  onClick={handleUploadFiles}
                  disabled={uploadingFiles}
                >
                  {uploadingFiles ? (
                    <>
                      <span className="upload-spinner" />
                      <span>Uploading files...</span>
                    </>
                  ) : (
                    <>
                      <ArrowUp size={15} className="upload-icon" />
                      <span>Upload files</span>
                    </>
                  )}
                </button>
              </div>
            </div>
          )}

          <form className="composer-wrap" onSubmit={submitMessage}>
            <div className="composer">
              <input
                ref={fileRef}
                type="file"
                multiple
                accept=".pdf,.docx,.txt,.md"
                hidden
                onChange={handleFileSelection}
              />
              <button
                type="button"
                className="composer-button"
                disabled={loading || uploadingFiles}
                onClick={() => fileRef.current?.click()}
                aria-label="Attach documents"
                title="Attach documents"
              >
                <Paperclip size={19} />
              </button>
              <textarea
                ref={composerTextareaRef}
                className="composer-textarea"
                rows={1}
                value={input}
                onChange={(event) => setInput(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
                    event.preventDefault();
                    void submitMessage();
                  }
                }}
                placeholder="Ask your documents or search the web..."
                aria-label="Ask your documents or search the web"
              />
              <button
                type="submit"
                className={`send-button ${input.trim() ? "send-button--ready" : ""}`}
                aria-label="Send message"
                disabled={!input.trim() || loading || uploadingFiles || (threadId !== null && historyQuery.isFetching)}
              >
                <ArrowUp size={17} />
              </button>
            </div>
            <p className="composer-note">Pagetrail can search your files and the web. Check important information.</p>
          </form>
        </section>
      </main>
    </div>
  );
}

function Message({
  message,
  liveStatus,
}: {
  message: ChatMessage;
  liveStatus?: LiveAgentStatus | null;
}) {
  const isUser = message.role === "user";
  const modelLabel = message.metadata?.model_display_name || message.metadata?.model_used;
  const workflowLabel = message.metadata?.workflow_type === "code_review"
    ? "Code review"
    : message.metadata?.workflow_type === "ci_investigation"
      ? "CI investigation"
      : message.metadata?.workflow_type === "issue_triage"
        ? "Issue triage"
        : null;
  const sources = (message.metadata?.sources ?? []).map((source) => {
    const rawUrl = source.url || "";
    let safeHref: string | null = null;
    let isExternal = false;
    if (rawUrl.startsWith("/projects/")) {
      safeHref = rawUrl;
    } else if (rawUrl) {
      try {
        const parsed = new URL(rawUrl);
        if (parsed.protocol === "https:" && parsed.hostname === "github.com") {
          safeHref = rawUrl;
          isExternal = true;
        }
      } catch {
        safeHref = null;
      }
    }
    return {
      ...source,
      safeHref,
      isExternal,
    };
  });

  return (
    <div className={`message-row ${isUser ? "user" : "assistant"}`}>
      {isUser ? <div className="avatar message-avatar">s</div> : <div className="assistant-avatar"><BrandLogo size={15} /></div>}
      <div className="message-content">
        <div className="message-role">{isUser ? "You" : "Pagetrail"}</div>
        {isUser ? (
          <div className="message-text">{message.content}</div>
        ) : message.metadata?.streaming && !message.content ? (
          <LatticeLoader
            label="Pagetrail is thinking"
            detail={liveStatus?.detail || "Preparing response..."}
            modelBadge={liveStatus?.modelDisplayName}
            statusKind={liveStatus?.statusKind ?? "thinking"}
          />
        ) : (
          <AssistantText content={message.content} />
        )}
        {!isUser && (workflowLabel || sources.length > 0 || modelLabel) && (
          <div className="assistant-evidence">
            {workflowLabel && (
              <span className="assistant-workflow-label">Read-only · {workflowLabel}</span>
            )}
            {modelLabel && (
              <span
                className="assistant-workflow-label"
                title={`Policy: ${message.metadata?.policy_name || "pagetrail_default_v1"}${message.metadata?.provider_used ? ` (${message.metadata.provider_used}:${message.metadata?.model_used || modelLabel})` : ""}`}
              >
                {message.metadata?.fallback_used ? `Fallback · ${modelLabel}` : modelLabel}
              </span>
            )}
            {sources.map((source) => {
              const displayLabel = source.commit_sha
                ? `${source.label} (${source.commit_sha.slice(0, 7)})`
                : source.label;
              if (source.safeHref) {
                return (
                  <a
                    key={`${source.type || "src"}-${source.label}-${source.safeHref}`}
                    href={source.safeHref}
                    target={source.isExternal ? "_blank" : undefined}
                    rel={source.isExternal ? "noreferrer" : undefined}
                  >
                    {displayLabel}
                  </a>
                );
              }
              return (
                <span
                  key={`${source.type || "src"}-${source.label}-${source.source_id || ""}`}
                  className="assistant-workflow-label"
                >
                  {displayLabel}
                </span>
              );
            })}
          </div>
        )}
        {!isUser && (
          <div className="message-actions">
            <button aria-label="Copy response"><Copy size={14} /></button>
            <button aria-label="Good response"><ThumbsUp size={14} /></button>
            <button aria-label="Bad response"><ThumbsDown size={14} /></button>
          </div>
        )}
      </div>
    </div>
  );
}

export default App;
