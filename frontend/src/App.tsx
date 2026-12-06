import { useCallback, useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { GoogleLogin } from "@react-oauth/google";
import { AnimatePresence, motion } from "framer-motion";
import { useQuery } from "@tanstack/react-query";
import brandLogoUrl from "./assets/pagetrail-icon.png";
import Aurora from "./Aurora";
import Landing from "./Landing";
import Projects from "./Projects";
import Overview from "./Overview";
import GitHubSetup from "./GitHubSetup";
import { ThemeSelector } from "./ThemeContext";
import { fetchJson, getErrorMessage } from "./apiQuery";
import { queryClient, queryTimes } from "./queryClient";
import { queryKeys } from "./queryKeys";
import {
  ArrowUp,
  ChevronDown,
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

type Conversation = { thread_id: string; name: string; updated_at?: string };
type ChatMessage = { role: "user" | "assistant"; content: string };
type UploadedDoc = {
  filename: string;
  num_chunks?: number;
  size?: number;
};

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
  { title: "Ask my documents", text: "What are the key points in the documents I uploaded?" },
  { title: "Find an answer", text: "Search my files and explain the answer with the source." },
  { title: "Search the web", text: "Look up the latest information about a topic." },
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
  return (
    <main className="login-page">
      <Aurora className="auth-aurora" />
      <section className="auth-shell" aria-labelledby="login-title">
        <aside className="auth-story">
          <a className="auth-brand" href="/" aria-label="Pagetrail home">
            <span className="brand-mark"><BrandLogo size={18} /></span>
            <span>Pagetrail</span>
          </a>
          <div className="auth-story-copy">
            <p>AI project operations</p>
            <h1>Knowledge becomes action.</h1>
            <span>Projects, documents and team context in one clear workspace.</span>
          </div>
          <div className="auth-network" aria-hidden="true">
            <span className="auth-node auth-node-a">Brief</span>
            <span className="auth-node auth-node-b">Tasks</span>
            <span className="auth-node auth-node-c">Notes</span>
          </div>
        </aside>
        <div className="login-card">
          <div className="login-heading">
            <AnimatePresence mode="wait" initial={false}>
              <motion.div
                key={isRegisterMode ? "register" : "login"}
                initial={{ opacity: 0, y: 10 }}
                animate={{ opacity: 1, y: 0 }}
                exit={{ opacity: 0, y: -8 }}
                transition={{ duration: 0.32, ease: [0.22, 1, 0.36, 1] }}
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
  const [messages, setMessages] = useState<ChatMessage[]>([]);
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

  const [model, setModel] = useState("gemini-3.1-flash-lite");
  const [error, setError] = useState("");
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [isRegisterMode, setIsRegisterMode] = useState(false);

  const [pendingFiles, setPendingFiles] = useState<File[]>([]);
  const [uploadingFiles, setUploadingFiles] = useState(false);
  const [uploadedDocuments, setUploadedDocuments] = useState<UploadedDoc[]>([]);

  const [openMenuId, setOpenMenuId] = useState<string | null>(null);
  const [accountMenuOpen, setAccountMenuOpen] = useState(false);
  const bottomRef = useRef<HTMLDivElement>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  const logoutInProgressRef = useRef(false);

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
  const historyQuery = useQuery({
    queryKey: queryKeys.conversationHistory(querySessionId ?? "inactive", threadId ?? "none"),
    queryFn: ({ signal }) =>
      fetchJson<ChatMessage[]>(
        authenticatedFetch,
        `/api/conversations/${threadId}/messages`,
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
    if (historyQuery.data !== undefined) setMessages(historyQuery.data);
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

  const handleAuthSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setError("");
    setIsSubmitting(true);

    const target = e.currentTarget as HTMLFormElement;
    const userVal = (target.elements.namedItem("username") as HTMLInputElement).value.trim();
    const password = (target.elements.namedItem("password") as HTMLInputElement).value;
    const registering = route === "signup" || isRegisterMode;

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

      await completeLogin(await tokenResponse.json(), userVal);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Authentication failed.");
    } finally {
      setIsSubmitting(false);
    }
  };

  const completeLogin = (data: { access_token?: string }, signedInUsername: string) => {
    if (!data.access_token) {
      throw new Error("Authentication failed. Please try again.");
    }
    queryClient.clear();
    logoutInProgressRef.current = false;
    setQuerySessionId(crypto.randomUUID());
    localStorage.setItem("access_token", data.access_token);
    localStorage.setItem("username", signedInUsername);
    setUsername(signedInUsername);
    setIsLoggedIn(true);
    setIsRegisterMode(false);
    navigate(protectedRedirect());
  };

  const handleGoogleSuccess = async (credential: string) => {
    setError("");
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
      const profileResponse = await fetch("/api/auth/me", {
        headers: { Authorization: `Bearer ${data.access_token}` },
      });
      if (!profileResponse.ok) {
        const profileError = await profileResponse.json().catch(() => ({}));
        throw new Error(
          publicErrorMessage(profileError.detail, "Google Sign-In failed."),
        );
      }
      const profile = await profileResponse.json();
      await completeLogin(data, profile.username);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Google Sign-In failed.");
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
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, loading]);

  function selectConversation(id: string) {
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
    if (!window.confirm(`Delete "${conversation.name}"? This cannot be undone.`)) return;
    const response = await authenticatedFetch(`/api/conversations/${conversation.thread_id}`, { method: "DELETE" });
    if (!response.ok) {
      setError("Unable to delete this conversation.");
      return;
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
  }

  async function newChat() {
    const response = await authenticatedFetch("/api/conversations", { method: "POST" });
    if (!response.ok) return;
    const conversation: Conversation = await response.json();
    updateConversations((current) => [
      conversation,
      ...current.filter((item) => item.thread_id !== conversation.thread_id),
    ]);
    setThreadId(conversation.thread_id);
    setMessages([]);
    setUploadedDocuments([]);
    setPendingFiles([]);
    setError("");
    if (window.innerWidth <= 720) {
      closeSidebar();
    }
  }

  function handleFileSelection(event: React.ChangeEvent<HTMLInputElement>) {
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
    setPendingFiles((prev) => prev.filter((_, idx) => idx !== indexToRemove));
    if (fileRef.current) fileRef.current.value = "";
  }

  function handleClearPendingFiles() {
    setPendingFiles([]);
    if (fileRef.current) fileRef.current.value = "";
  }

  async function handleUploadFiles() {
    if (!pendingFiles.length || uploadingFiles) return;
    setError("");

    let activeThread = threadId;
    if (!activeThread) {
      const response = await authenticatedFetch("/api/conversations", { method: "POST" });
      if (!response.ok) {
        setError("Could not create conversation for upload.");
        return;
      }
      const conversation: Conversation = await response.json();
      activeThread = conversation.thread_id;
      setThreadId(activeThread);
      updateConversations((current) => [
        conversation,
        ...current.filter((item) => item.thread_id !== conversation.thread_id),
      ]);
    }

    setUploadingFiles(true);
    const successfullyUploaded: UploadedDoc[] = [];
    const failedFileNames: string[] = [];

    for (const file of pendingFiles) {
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

    setUploadingFiles(false);
    if (fileRef.current) fileRef.current.value = "";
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
    if (!trimmed || loading || uploadingFiles) return;

    let activeThread = threadId;
    if (!activeThread) {
      const response = await authenticatedFetch("/api/conversations", { method: "POST" });
      if (!response.ok) return;
      const conversation: Conversation = await response.json();
      activeThread = conversation.thread_id;
      if (querySessionId) {
        queryClient.setQueryData<ChatMessage[]>(
          queryKeys.conversationHistory(querySessionId, activeThread),
          [],
        );
      }
      setThreadId(activeThread);
      updateConversations((current) => [
        conversation,
        ...current.filter((item) => item.thread_id !== conversation.thread_id),
      ]);
    }

    setError("");
    setInput("");
    setMessages((current) => [...current, { role: "user", content: trimmed }]);
    setLoading(true);

    try {
      const response = await authenticatedFetch("/api/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ thread_id: activeThread, message: trimmed, model }),
      });
      const data = await response.json();
      if (!response.ok) {
        throw new Error(publicErrorMessage(data.detail, "Something went wrong."));
      }
      setMessages((current) => [...current, data]);
      updateConversations((current) =>
        current.map((conversation) =>
          conversation.thread_id === activeThread
            ? { ...conversation, name: trimmed.slice(0, 48), updated_at: new Date().toISOString() }
            : conversation,
        ),
      );
      if (querySessionId) {
        await queryClient.invalidateQueries({
          queryKey: queryKeys.conversationHistory(querySessionId, activeThread),
        });
      }
    } catch (submitError) {
      setError(submitError instanceof Error ? submitError.message : "Unable to send message.");
    } finally {
      setLoading(false);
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
    return <main aria-busy="true">Checking authentication…</main>;
  }

  if (route === "github-setup") {
    if (!isLoggedIn || !querySessionId) {
      return <main aria-busy="true">Checking authentication…</main>;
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
      return <main aria-busy="true">Checking authentication…</main>;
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
      return <main aria-busy="true">Checking authentication…</main>;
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
            <button className="brand" onClick={newChat} aria-label="Start a new chat">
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
          <nav className="workspace-navigation" aria-label="Workspace navigation">
            <button onClick={() => navigate("/overview")}>
              <LayoutDashboard size={16} /> Overview
            </button>
            <button onClick={() => navigate("/projects")}>
              <FolderKanban size={16} /> Projects
            </button>
            <button onClick={() => navigate("/app")}>
              <MessageSquare size={16} /> AI Assistant
            </button>
          </nav>
          <button className="new-chat" onClick={newChat}>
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
                <button className="history-select" onClick={() => selectConversation(conversation.thread_id)}>
                  <MessageSquare size={15} /><span>{conversation.name}</span>
                </button>
                <button
                  className="history-menu-button"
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
            <button className="model-picker" onClick={() => setModel(model === "gemini-3.1-flash-lite" ? "gemini-2.5-flash" : "gemini-3.1-flash-lite")}>
              <span className="status-dot" /> {model === "gemini-3.1-flash-lite" ? "Gemini Flash Lite" : "Gemini Flash"} <ChevronDown size={15} />
            </button>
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
          {messages.length === 0 ? (
            <div className="welcome">
              <div className="welcome-orb"><FileText size={29} /></div>
              <p className="welcome-eyebrow">Your documents, connected</p>
              <h1>What would you like to find?</h1>
              <p>Ask your files, search the web, and keep a clear trail back to the source.</p>
              <div className="prompt-grid">{starterPrompts.map((prompt) => <button key={prompt.title} className="prompt-card" onClick={() => setInput(prompt.text)}><span>{prompt.title}</span><small>{prompt.text}</small><ArrowUp size={15} /></button>)}</div>
            </div>
          ) : (
            <div className="message-list">
              {messages.map((message, index) => <Message key={`${message.role}-${index}`} message={message} />)}
              {loading && <div className="message-row assistant"><div className="assistant-avatar"><BrandLogo size={15} /></div><div className="typing"><i /><i /><i /></div></div>}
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
                onClick={() => fileRef.current?.click()}
                aria-label="Attach documents"
                title="Attach documents"
              >
                <Paperclip size={19} />
              </button>
              <input
                value={input}
                onChange={(event) => setInput(event.target.value)}
                placeholder="Ask your documents or search the web..."
                aria-label="Ask your documents or search the web"
              />
              <button
                type="submit"
                className={`send-button ${input.trim() ? "send-button--ready" : ""}`}
                aria-label="Send message"
                disabled={!input.trim() || loading || uploadingFiles}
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

function Message({ message }: { message: ChatMessage }) {
  const isUser = message.role === "user";
  return (
    <div className={`message-row ${isUser ? "user" : "assistant"}`}>
      {isUser ? <div className="avatar message-avatar">s</div> : <div className="assistant-avatar"><BrandLogo size={15} /></div>}
      <div className="message-content">
        <div className="message-role">{isUser ? "You" : "Pagetrail"}</div>
        {isUser ? <div className="message-text">{message.content}</div> : <AssistantText content={message.content} />}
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
