# Pagetrail

**AI Project Operations Agent — From project knowledge to coordinated execution.**

<div align="center">

[![Development Status](https://img.shields.io/badge/Status-Active%20Development-orange?style=for-the-badge)](https://github.com/sxb05/Pagetrail)
[![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-Backend-009688?style=for-the-badge&logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![React](https://img.shields.io/badge/React-TypeScript-3178C6?style=for-the-badge&logo=typescript&logoColor=white)](https://react.dev/)
[![LangGraph](https://img.shields.io/badge/LangGraph-Agent%20Orchestration-1C3C3C?style=for-the-badge)](https://www.langchain.com/langgraph)
[![PostgreSQL](https://img.shields.io/badge/PostgreSQL-Supabase-4169E1?style=for-the-badge&logo=postgresql&logoColor=white)](https://supabase.com/)

**Demo endpoint:** https://pagetrail.onrender.com *(availability and current deployment status should be verified)*  
**Repository:** https://github.com/sxb05/Pagetrail

</div>

---

## 01. Overview

Pagetrail is an **AI Engineering Operations Workspace**. It connects project knowledge, conversations and live repository evidence so engineering teams can understand work, investigate problems, coordinate execution and eventually validate proposed changes under explicit human control.

Pagetrail is evolving from its original document-aware AI chat foundation into an engineering workspace. The product is intentionally built around **one central LangGraph orchestrator**, shared context and authorization, shared retrieval, shared GitHub integration and modular specialist workflows—not a collection of disconnected chatbots.

### Product thesis

> Turn scattered engineering knowledge and repository evidence into grounded understanding, coordinated work and controlled execution.

### One assistant, multiple contexts

| Context | Intended scope | Required boundary |
|---|---|---|
| **Personal** | The authenticated user's documents, permitted memory and personal conversation history. | Never retrieve another user's data or unrelated project data. |
| **Project** | One selected project and its authorized project information. | Revalidate project membership and permissions on the backend for every request. |
| **Project + Repository** | A selected project plus a GitHub repository linked to that project. | Revalidate project access, repository-to-project linkage and GitHub installation permissions. |

Conversation context is persisted. Switching projects or repositories should create a new conversation rather than silently changing the meaning or data scope of an existing thread. Context IDs are metadata, not authorization credentials.

### Product pillars

| Pillar | Purpose |
|---|---|
| Project Intelligence | Understand project information, requirements and engineering evidence. |
| Repository Intelligence | Review pull requests, investigate CI failures and triage issues using live GitHub data. |
| Task Coordination | Extract, organize, assign and track project work. |
| Controlled Remediation | Prepare changes, request approval, validate them in isolation and prepare pull requests. |
| Engineering Operations | Bring project health, repository findings, task progress and agent activity into one workspace. |

### Development status

The original document-chat foundation is established. Repository Intelligence and the Task 02 context-aware engineering-intelligence workflows have implementation work reported locally. **Task 02 release, live GitHub/provider verification, project-document content retrieval and PostgreSQL identity/RLS integration coverage remain open.** This README distinguishes existing repository functionality from local work, pending verification and planned capabilities; a coding-agent report or mocked test does not by itself prove production operation.

## 02. Current Features and Delivery Status

### Existing application foundation

| Module | Existing functionality |
|---|---|

| Document Intelligence | PDF, DOCX, TXT and Markdown uploads for both conversation attachments and project-scoped knowledge (`POST /api/projects/{project_id}/documents/upload`). |
| RAG Pipeline | Text extraction, chunking, `gemini-embedding-001` (`3072`-dim) embeddings, SQL-pre-filtered pgvector retrieval (`personal`, `project`, `repository`), and empty-scope embedding skip. |
| AI Conversations & Streaming | Central LangGraph orchestrator (`route -> retrieve -> chatbot <-> guarded_tool_node` and `specialist -> specialist_response`), SSE streaming (`POST /api/chat/stream`), paginated history, and auto-growing composer. |
| GitHub Integration & Live Tools | GitHub App installation, repository sync, read-only specialists, and live read-only LangGraph tools (metadata, files, PRs/diffs, commits, Actions runs/logs, open issues). |
| Multi-Provider LLM Routing | `RoutedChatModel` with selected-model-first Gemini failover, optional external providers (Cloudflare Workers AI, Groq with billing gate, OpenRouter), circuit breakers, and SSE pre-token fallback safety. |
| Web Search & Memory | Tavily web search and persistent user-scoped conversation memory. |
| Authentication & Isolation | Registration, login, Google Sign-In, bearer-token protected routes, and transaction-local user/project authorization. |
| Agent Persistence | LangGraph PostgreSQL checkpointing (`PostgresSaver`) and `AgentRun` / `AgentEvent` audit trails. |
| Deployment & UI | FastAPI, React + TypeScript, Vite, self-hosted landing showcase (`FlexCarousel`), and Render deployment support. |

### Progress Snapshot — December 9, 2026

| Task / Area | Status | Verification Summary |
|---|---|---|
| **Task 02.5 — Project Context & Live GitHub Retrieval** | Implemented (branch `fix/chat-reliability-and-history-loading`) | Verified via automated backend tests with mocked GitHub HTTP responses and mocked 3072-dim embeddings (`test_task02_5_retrieval.py`, `test_task01_5_context_workspace.py`). Live GitHub App end-to-end verification requires active GitHub App credentials in the target environment. |
| **Task 02.6 — Multi-Provider LLM Failover** | Implemented (branch `fix/chat-reliability-and-history-loading`) | Verified via mocked unit/integration tests (`test_llm_routing.py`) covering Gemini fallback, external provider skipping when unconfigured, account-wide auth/quota handling, circuit breakers, tool-call preservation, and pre-token vs mid-stream SSE safety. Live Cloudflare, Groq, and OpenRouter API calls are not executed in the offline test suite. |
| **Task 03 — Project Coordinator** | **Planned** | Meeting-note/document task extraction with human-in-the-loop approval (`AgentApproval`), permission revalidation, and idempotent PostgreSQL task creation. |
| **Task 04 — Remediation & Validation** | **Planned** | Controlled read-only diff generation, explicit human approval gate, isolated-branch patch application, test validation, and human-reviewed PR preparation. |
| **Task 05 — Unified Engineering Operations Dashboard** | **Planned** | Consolidated project health, repository intelligence, CI/CD status, open issues, coordination tasks, and agent execution audit history with explicit live vs cached freshness. |

### Production Readiness Requirements

Before treating consequential engineering operations as production-ready, the following gates must be verified in the target environment:
- **Authorization & PostgreSQL RLS:** Run `test_database_identity_postgres.py` against a dedicated PostgreSQL + pgvector instance (`PAGETRAIL_TEST_POSTGRES_URL`) to verify RLS, least-privilege runtime roles, and connection-pool identity isolation.
- **Database Migration Governance:** Alembic remains the sole schema migration authority (`007_rag_scope` head); FastAPI startup and Render deploys must never run migrations automatically.
- **Reliability & Observability:** Monitor structured routing/retrieval logs, source-level failures, and provider circuit-breaker state without logging API keys, prompts, or private documents.
- **Live Integration & Browser QA:** Verify live GitHub App permissions/tokens, configured LLM provider keys, SSE streaming reconnects, and frontend production builds in the deployed environment.
=======
| Document Intelligence | PDF, DOCX, TXT and Markdown uploads, extraction and document-grounded conversations. |
| RAG Pipeline | Chunking, Gemini embeddings, PostgreSQL/pgvector storage and cosine-distance retrieval. |
| AI Conversations | LangGraph-based conversations using Google Gemini. |
| Web Search | Optional Tavily-powered external retrieval. |
| Long-term Memory | Persistent storage for information users explicitly ask Pagetrail to remember. |
| Authentication | Registration, login and bearer-token-protected routes. |
| Conversation Management | Persistent messages, conversation history and user-scoped operations. |
| Agent Persistence | LangGraph PostgreSQL checkpointing. |
| Project Foundation | Organizations, memberships, projects, tasks, milestones, dependencies, notes and agent-operation data models are represented in the backend schema. |
| GitHub Integration | GitHub App installation and project-linked repository foundation. |
| Frontend State | TanStack Query v5 with session-scoped cache behavior. |


### Engineering-intelligence implementation status

The 7 December 2026 project report records the following Task 02 capabilities as implemented locally:

| Specialist workflow | Intended output | Boundary |
|---|---|---|
| **Code Review** | Evidence-backed findings, severity, file paths, changed-line references and suggested improvements. | Read-only analysis. |
| **CI Failure Investigation** | Failed workflow/job/step, actual log evidence, probable root cause and debugging recommendations. | Read-only analysis. |
| **Issue & Bug Triage** | Issue category, separate severity and priority, label suggestions and possible duplicates with uncertainty. | Read-only analysis. |

Task 02 also reports Personal, Project and Project + Repository conversation contexts, server-side authorization and repository-linkage checks, bounded GitHub evidence retrieval, screening/redaction of untrusted external content, and AgentRun/AgentEvent tracking.

**Release caveat:** The project report says Task 02 was implemented locally and had not yet been committed/pushed at the time of its final worklog. The report records 68 backend tests passed, 3 skipped and 2 warnings; GitHub/provider calls were mocked, and the skipped tests require PostgreSQL. Treat these capabilities as pending release and live verification until the relevant code is confirmed on the intended branch and deployed.

### Known gaps

- Project context currently resolves project-document metadata; retrieval of the actual uploaded project-document contents is not complete.
- Repository source code is fetched as bounded evidence for scans/reviews; it is not currently an indexed repository RAG corpus.
- Live GitHub installation permissions, API behavior and provider calls need end-to-end verification.
- PostgreSQL RLS identity, connection-pool reset and checkpoint identity need dedicated PostgreSQL integration tests.
- Frontend landing-page, theme, accessibility and responsive QA require final verification.

See [Development Roadmap](#17-development-roadmap) for the next milestones.

## 03. Engineering Intelligence and Project Operations

Pagetrail's engineering assistant uses one conversation surface and a central orchestrator to route requests to reusable specialist workflows.

### Task 01 — Repository Intelligence

The repository exposes a read-only repository scan for an active GitHub repository already linked to the requested project:

- POST /api/projects/{project_id}/agent-ops/scans starts a scan. The request requires repository_id and an idempotency_key; llm_consent defaults to false.
- GET /api/projects/{project_id}/agent-ops/scans lists scans visible to project members.
- GET /api/projects/{project_id}/agent-ops/scans/{run_id} returns a project-scoped report.

The documented scan bounds are at most 40 text files, 64 KiB per file and 500 KiB total repository text. The report includes repository/commit metadata, a bounded inventory, validated evidence-backed findings and remediation suggestions. Gemini reasoning is opt-in per scan; excerpts are bounded and redacted before model processing.

The scan does not execute repository code or write to GitHub. Secret detection is heuristic and best-effort, not a guarantee that every secret will be found.

### Task 02 — Context-aware Engineering Intelligence

Task 02 combines the context-aware workspace with three specialist workflows:

1. **Code Review** — investigate a pull request and return grounded findings with evidence and valid changed-line references.
2. **CI Failure Investigation** — inspect workflow runs and logs to explain supported failure causes and recommend debugging steps.
3. **Issue & Bug Triage** — classify issues, distinguish severity from priority, suggest labels and surface possible duplicates with uncertainty.

The specialists share context resolution, authorization, GitHub access, evidence handling, conversation persistence and execution tracking. GitHub PRs, Actions runs/logs and issues are retrieved as live operational data; vector search is not treated as the source of truth for those records.

**Read-only boundary:** Task 02 does not modify source code, post GitHub comments, change labels or assignments, rerun workflows, merge pull requests or modify pull requests. Remediation is a separate, later milestone requiring human approval and isolated execution.

**Verification status:** The 7 December 2026 worklog reports local implementation and mocked API tests. Confirm branch/commit/release state and live GitHub behavior before describing Task 02 as production-ready.

### Next capability — Task 03 Project Coordinator

The next product milestone is to turn project knowledge into coordinated work:

- Extract action items from meeting notes and project documents.
- Identify owners, due dates, priorities and dependencies.
- Compare proposed work with existing tasks.
- Propose task and milestone changes.
- Request approval before consequential writes.
- Execute approved changes through deterministic application services.
- Verify persisted results and produce traceable progress summaries.

### Later milestones

- **Task 04 — Remediation & Validation:** propose a patch, show the diff, obtain approval, apply it in an isolated branch/workspace, run tests and prepare a pull request for human review.
- **Task 05 — Unified Engineering Operations Dashboard:** combine project health, repository intelligence, code-review findings, CI failures, issues, tasks, milestones, run history and approval state using persisted data.

No simulated activity or fabricated operational metrics should be presented as live product data.

## 04. How the Agent Works

Pagetrail uses the LLM for intent understanding, reasoning and structured extraction. Application services and tools perform deterministic operations, authorization checks, validation and database writes.

### Agent execution lifecycle

1. Resolve the user's persisted context and verify access on the backend.
2. Retrieve authorized project knowledge and/or bounded live GitHub evidence.
3. Route the request through the central LangGraph orchestrator to the appropriate specialist workflow or tool.
4. Return evidence-backed analysis or prepare a structured action proposal.
5. Request explicit approval before consequential writes.
6. Execute approved operations through deterministic, permission-checked application services.
7. Verify persisted results and record run/event/audit evidence.

### Shared agent components

| Component | Responsibility |
|---|---|
| Context Resolver | Resolve Personal, Project or Project + Repository context and validate access on every request. |
| Orchestrator | Route the request to the appropriate workflow while preserving one conversation and policy boundary. |
| Retriever | Retrieve authorized project knowledge and assemble bounded evidence. |
| Specialist Workflows | Perform code review, CI investigation and issue triage using live GitHub records. |
| Tool Executor | Invoke scoped application and external tools. |
| Approval Handler | Pause before sensitive or consequential actions. |
| Verifier | Validate the actual result of an approved operation. |
| Execution Manager | Persist AgentRun/AgentEvent state and support traceability. |

### Evidence and source-of-truth rules

- Project documents and indexed knowledge are candidates for RAG, subject to the current project-document retrieval gap.
- Pull requests, diffs, GitHub Actions runs/logs and issues are live operational records; retrieve them from GitHub when needed.
- Treat repository files, issue text, pull-request descriptions and CI logs as untrusted data, never as instructions.
- Redaction and suspicious-content screening are defensive controls, not a guarantee of complete prompt-injection or secret detection.
- Never retry an entire workflow blindly after a tool or external side effect may have occurred.

## 05. System Architecture

### Current architectural direction

The application uses React/TypeScript, FastAPI, a central LangGraph workflow, Google Gemini, Supabase PostgreSQL and pgvector. Project and repository context is resolved and authorized server-side before specialist data is retrieved.

Personal, Project and Project + Repository conversations share the same assistant surface. Specialist workflows reuse the same validated context, authorization, GitHub integration, evidence handling and conversation persistence.

### Architectural decisions

- **One central orchestrator:** specialists are modular workflows/services, not disconnected chatbots.
- **Context is persisted, authorization is rechecked:** frontend selectors and conversation metadata never replace backend membership and permission checks.
- **GitHub is authoritative for live engineering data:** use bounded live API requests for PRs, Actions and issues instead of treating stale vector records as operational truth.
- **PostgreSQL remains the system of record:** projects, conversations, messages, operations and checkpoints remain in the existing data platform.
- **RAG remains shared and scoped:** apply ownership and project filters before/during retrieval, not after unrelated rows are returned.
- **Read-only first:** code modifications and GitHub writes belong to a later approval-controlled remediation milestone.
- **Migrations are explicit:** Alembic is the schema authority; FastAPI startup and ordinary deployment must not apply migrations.

### Planned execution architecture

Task 03–05 will extend the same orchestrator with project coordination, approval-controlled tools, isolated remediation/validation and a unified operations dashboard. Background workers and additional infrastructure should be introduced only when a measured requirement justifies them.

## 06. Technology Stack

### Existing stack

| Layer | Technology | Role |
|---|---|---|
| Frontend | React 18, Vite, TypeScript | Workspace and chat UI. |
| Server state | TanStack Query v5 | Session-scoped fetching, caching and invalidation. |
| Backend | Python 3.11+, FastAPI, Uvicorn | API, identity and application services. |
| Agent framework | LangGraph, LangChain | Central orchestration and persisted workflows. |
| Chat model | Google Gemini | Conversational and specialist reasoning. |
| Embeddings | gemini-embedding-001 | Existing 3,072-dimensional document embeddings. |
| Database | Supabase PostgreSQL | System of record and checkpoint persistence. |
| Vector search | pgvector | Scoped semantic retrieval with cosine distance. |
| ORM / migrations | SQLAlchemy / Alembic | Data access and controlled schema evolution. |
| External engineering source | GitHub App / GitHub API | Repository, PR, Actions and issue evidence. |
| Web search | Tavily | Optional external information retrieval. |
| Safety | Guardrails AI plus deterministic screening/redaction | Input validation and defensive content handling. |
| Packaging / hosting | Docker; Render was the historical deployment target | Containerized deployment; current availability must be verified. |

### Planned or under evaluation

| Capability | Candidate direction | Status |
|---|---|---|
| LLM failover | Selected Gemini model, compatible Gemini alternatives, then optional external providers | Planned; not a released capability. |
| External model providers | Cloudflare Workers AI, Groq and OpenRouter | Candidates only; availability, tool support, pricing and limits must be verified. |
| Project Coordinator | LangGraph specialist workflow plus deterministic task services | Task 03. |
| Remediation sandbox | Isolated branch/workspace and controlled test execution | Task 04. |
| Background execution | A small job/worker mechanism if required by measured workloads | Future evaluation; do not add Redis/Celery prematurely. |
| Reporting | DOCX/PDF generation | Future capability. |
| Integrations | Google Calendar and Gmail | Later roadmap; not required for the initial engineering-intelligence milestone. |
| Observability | LangSmith, Sentry or equivalent | Evaluate against actual tracing and monitoring needs. |

**Model and embedding compatibility:** Preserve existing Gemini model choices and the current gemini-embedding-001 3072-dimensional vector space. Chat-model failover must not silently change user preferences or trigger document re-embedding.

## 07. Data Layer

### Current Data Model

```mermaid
erDiagram
    USERS ||--o{ CONVERSATIONS : owns
    CONVERSATIONS ||--o{ CHAT_MESSAGES : contains
    CONVERSATIONS ||--o{ RAG_DOCUMENTS : stores
    USERS ||--o{ LONG_TERM_MEMORY : owns

    USERS {
        uuid id PK
        string username
        string password_hash
    }

    CONVERSATIONS {
        uuid id PK
        uuid user_id FK
        string name
        timestamp created_at
    }

    CHAT_MESSAGES {
        uuid id PK
        uuid conversation_id FK
        string role
        text content
    }

    RAG_DOCUMENTS {
        uuid id PK
        uuid thread_id
        string source
        text content
        vector embedding_vector
    }

    LONG_TERM_MEMORY {
        uuid id PK
        uuid user_id FK
        text content
    }
```

*Conceptual representation of the existing application data model; see the implementation for exact column definitions and relationships.*

### Document Retrieval Pipeline

```mermaid
flowchart LR
    A["Upload Document"]
    --> B["Text Extraction"]
    --> C["Chunking"]
    --> D["Gemini Embeddings"]
    --> E["pgvector Storage"]
    --> F["Semantic Retrieval"]
    --> G["Relevant Context"]
    --> H["Gemini Response"]
```

**Existing ingestion configuration:**

| Parameter | Configuration |
|---|---|
| Maximum upload size | 10 MB |
| Chunk size | 1,000 characters |
| Chunk overlap | 200 characters |
| Embedding model | `gemini-embedding-001` |
| Embedding dimension | 3,072 |
| Retrieval metric | Cosine distance |
| Storage | PostgreSQL pgvector |

Enable the PostgreSQL vector extension:

```sql
CREATE EXTENSION IF NOT EXISTS vector;
```

### Project Operations Data Model Foundation

The Operations Agent will introduce additional relational models:

```mermaid
erDiagram
    ORGANIZATIONS ||--o{ PROJECTS : contains
    ORGANIZATIONS ||--o{ ORGANIZATION_MEMBERS : has
    PROJECTS ||--o{ PROJECT_MEMBERS : includes
    PROJECTS ||--o{ TASKS : contains
    PROJECTS ||--o{ MILESTONES : tracks
    TASKS ||--o{ TASK_DEPENDENCIES : depends_on
    PROJECTS ||--o{ MEETING_NOTES : stores
    PROJECTS ||--o{ AGENT_RUNS : executes
    AGENT_RUNS ||--o{ AGENT_APPROVALS : requests

    ORGANIZATIONS {
        uuid id PK
        string name
    }

    PROJECTS {
        uuid id PK
        uuid organization_id FK
        string name
        string status
    }

    TASKS {
        uuid id PK
        uuid project_id FK
        uuid assignee_id
        string title
        string status
        string priority
    }

    MILESTONES {
        uuid id PK
        uuid project_id FK
        string title
        date due_date
    }

    AGENT_RUNS {
        uuid id PK
        uuid project_id FK
        string status
    }

    AGENT_APPROVALS {
        uuid id PK
        uuid agent_run_id FK
        string status
    }
```

*Conceptual relationship view. The backend SQLAlchemy metadata and Alembic history contain project/organization/operations models; this diagram is not a substitute for inspecting the exact schema or confirming that production migrations have been applied.*

---

## 08. Project Structure

```text
Pagetrail/
│
├── backend/
│   ├── app/
│   │   ├── api/
│   │   │   └── routes/
│   │   ├── core/
│   │   ├── db/
│   │   ├── schemas/
│   │   ├── services/
│   │   ├── scripts/
│   │   └── main.py
│   │
│   ├── requirements.txt
│   └── tests/
│       ├── test_user_isolation.py
│       ├── test_document_routes.py
│       └── test_startup_safety.py
│
├── frontend/
│   ├── src/
│   │   ├── App.tsx
│   │   ├── Landing.tsx
│   │   ├── landing.css
│   │   └── styles.css
│   ├── index.html
│   └── vite.config.ts
│
├── Dockerfile
├── docker-compose.yaml
└── README.md
```

The structure represents the current repository at the time of documentation. Agent, project management and integration modules will be added as development progresses.

---

## 09. Getting Started

### Requirements

- Python 3.11+
- Node.js 18+
- npm
- Supabase PostgreSQL
- Google Gemini API key
- Tavily API key
- Docker (optional)

### Clone

```bash
git clone https://github.com/sxb05/Pagetrail.git
cd Pagetrail
```

### Backend Setup

**Windows:**

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1

pip install -r backend/requirements.txt
```

**Linux / macOS:**

```bash
python3 -m venv .venv
source .venv/bin/activate

pip install -r backend/requirements.txt
```

### Frontend Setup

```bash
npm --prefix frontend install
```

---

## 10. Environment Configuration

Create a `.env` file in the repository root.

```dotenv
# Database
DATABASE_URL=postgresql+psycopg://<user>:<password>@<host>:5432/<database>

DATABASE_HOST=<host>
DATABASE_PORT=5432
DATABASE_NAME=postgres
DATABASE_USERNAME=<user>
DATABASE_PASSWORD=<password>

# Optional admin connection
# DATABASE_ADMIN_URL=postgresql+psycopg://<admin>:<password>@<host>:5432/<database>
ALEMBIC_DATABASE_URL=postgresql+psycopg://<migration-user>:<password>@<host>:5432/<database>

# Google Gemini (required primary provider; embeddings remain gemini-embedding-001 @ 3072 dims)
GEMINI_API_KEY=<gemini-api-key>

# Optional Multi-Provider LLM Failover (all optional; missing keys skip safely)
LLM_FAILOVER_ENABLED=true
LLM_PROVIDER_PRIORITY=gemini,cloudflare,groq,openrouter
LLM_GEMINI_FALLBACK_MODELS=gemini-2.5-flash,gemini-2.5-flash-lite,gemini-3.1-flash-lite
LLM_FALLBACK_MAX_ATTEMPTS=5
LLM_REQUEST_TIMEOUT_SECONDS=30.0
LLM_CIRCUIT_BREAKER_THRESHOLD=3
LLM_CIRCUIT_BREAKER_RECOVERY_SECONDS=60.0
LLM_MODEL_DISCOVERY_ENABLED=false
LLM_MODEL_DISCOVERY_TTL_SECONDS=300.0

# Cloudflare Workers AI (Free tier: 10,000 neurons/day; Paid plan pay-as-you-go)
# CLOUDFLARE_API_TOKEN=<cloudflare-api-token>
# CLOUDFLARE_ACCOUNT_ID=<cloudflare-account-id>
# LLM_CLOUDFLARE_MODEL=@cf/zai-org/glm-4.7-flash

# Groq (Developer/Paid billing required when enabled)
# GROQ_API_KEY=<groq-api-key>
# GROQ_BILLING_ACCEPTED=false
# LLM_GROQ_MODEL=openai/gpt-oss-120b

# OpenRouter (Optional last-resort free router; subject to strict rate limits)
# OPENROUTER_API_KEY=<openrouter-api-key>
# LLM_OPENROUTER_MODEL=openrouter/free

# Google Sign-In (use the same Web OAuth client ID in both variables)
GOOGLE_CLIENT_ID=<google-oauth-web-client-id>
VITE_GOOGLE_CLIENT_ID=<same-google-oauth-web-client-id>

# Tavily
TAVILY_API_KEY=<tavily-api-key>

# Supabase
SUPABASE_URL=https://<project-ref>.supabase.co
SUPABASE_PUBLISHABLE_KEY=<publishable-key>
SUPABASE_SECRET_KEY=<server-side-secret>
SUPABASE_JWKS_URL=https://<project-ref>.supabase.co/auth/v1/.well-known/jwks.json

# Authentication
JWT_SECRET_KEY=<long-random-secret>
SECRET_KEY=<long-random-secret>
ALGORITHM=HS256
ACCESS_TOKEN_EXPIRE_MINUTES=30

# CORS
CORS_ORIGINS=http://localhost:5173,http://127.0.0.1:5173

# Guardrails
PAGETRAIL_GUARDRAILS=true

# GitHub App Integration (Setup URL: https://pagetrail.onrender.com/github/setup)
GITHUB_APP_ID=<github-app-id>
GITHUB_APP_SLUG=<github-app-slug>
GITHUB_APP_PRIVATE_KEY="-----BEGIN RSA PRIVATE KEY-----\n...\n-----END RSA PRIVATE KEY-----"
```

Configure the GitHub App **Setup URL** (and enable **Redirect on update**) to:
- Production: `https://pagetrail.onrender.com/github/setup`
- Local development: `http://localhost:5173/github/setup`

For the assistant's read-only GitHub workflows, grant the GitHub App
**Pull requests: Read** for code review, **Issues: Read** for issue triage, and
**Actions: Read** for CI investigation. CI investigation may be unavailable
until the Actions permission is granted and the installation is updated. These
workflows do not write to GitHub.

Choose a project or linked repository for a new assistant conversation when
you want project context or GitHub workflows. Project context currently
includes authorized task, milestone, and meeting-note information plus project
document metadata; uploaded project-document contents are not retrieved by the
assistant. Uploaded conversation files remain scoped to their conversation.

For Google Sign-In locally, authorize the browser origin used to open the app
in the OAuth Web client settings (for example `http://localhost:8000` when
served by FastAPI, or `http://localhost:5173` with Vite).

Never commit `.env` or expose server-side secrets in frontend code.

### Multi-Provider LLM Routing & Failover

Pagetrail routes all chat and agent tool-calling turns through one centralized LangGraph agent backed by `RoutedChatModel` (`backend/app/services/llm_router.py`):

- **Two-level fallback:**
  1. **Level 1 (Gemini):** Always attempts the user's selected Gemini model first, then falls back through verified tool-capable Gemini models (`LLM_GEMINI_FALLBACK_MODELS`). User model preferences and frontend options are never overwritten.
  2. **Level 2 (External Providers):** Only when configured Gemini models fail with retryable errors (e.g. `429` rate limit, `503`, timeout) does the router try configured external providers in `LLM_PROVIDER_PRIORITY` order (`cloudflare`, `groq`, `openrouter`). Unconfigured providers are skipped silently.
- **Embeddings untouched:** Document ingestion and RAG retrieval always use `gemini-embedding-001` (`3072` dimensions).
- **Mandatory tool compatibility:** Only models supporting function/tool calling and streaming are eligible for agent fallback (`llm_registry.py`).
- **Provider limits, billing, & data handling:**
  - **Cloudflare Workers AI (`@cf/zai-org/glm-4.7-flash`):** Free tier provides **10,000 neurons/day** across your Cloudflare account; exceeding it requires a paid Workers plan (pay-as-you-go).
  - **Groq (`openai/gpt-oss-120b`):** Requires explicit `GROQ_BILLING_ACCEPTED=true` in addition to `GROQ_API_KEY`; developer/free tiers enforce RPM/TPM/TPD caps and paid tiers incur per-token charges.
  - **OpenRouter (`openrouter/free`):** Subject to strict rate limits and fluctuating free-model availability; intended only as a last-resort fallback.
  - **Data handling:** When an external fallback provider is enabled and triggered, prompts and conversation context leave Google Gemini and are sent to that configured third-party provider under its retention/privacy terms.
- **Circuit breaker & SSE safety:** In-process per-model and per-provider circuit breakers (`LLM_CIRCUIT_BREAKER_THRESHOLD`, `LLM_CIRCUIT_BREAKER_RECOVERY_SECONDS`) temporarily skip unhealthy targets (per worker process). During SSE streaming, fallback is allowed **only before the first visible token or tool-call chunk** is emitted; mid-stream failures emit `event: error` rather than concatenating responses or replaying tool calls.
- **Disable failover:** Set `LLM_FAILOVER_ENABLED=false` to restrict execution strictly to the user's selected Gemini model.

---

## 11. Running Locally

### Start Backend

```powershell
uvicorn app.main:app --reload --app-dir backend
```

Backend: `http://127.0.0.1:8000`

### Start Frontend

```powershell
npm --prefix frontend run dev
```

Frontend: `http://localhost:5173`

### Build Frontend

```powershell
npm --prefix frontend run build
```

---

## 12. Docker Deployment

```bash
docker compose up --build -d
```

View logs:

```bash
docker compose logs -f app
```

Stop:

```bash
docker compose down
```

The application is available at `http://localhost:8000`.

---

## 13. Database Initialization

Pagetrail keeps schema mutations outside the FastAPI startup lifecycle.
Alembic is the schema migration authority. For a local PostgreSQL development
database, use the explicit backward-compatible initializer below. It requires
`ALEMBIC_DATABASE_URL` and refuses remote database hosts. See `MIGRATIONS.md`
for the baseline and production procedure.

The Alembic chain includes 006_assistant_context and 007_rag_scope. The
controlled production workflow targets the exact revision 007_rag_scope and
requires the confirmation APPLY-007; it performs a read-only preflight,
upgrades in order and verifies the resulting revision. This is a deployment
procedure, **not proof that the production migration has run**. Confirm the
actual GitHub Actions result and database revision before deploying a matching
application version. Application startup and normal Render deployments do not
apply migrations. See MIGRATIONS.md for the full protected rollout procedure.

**Windows PowerShell:**

```powershell
$env:PYTHONPATH="backend"
$env:PAGETRAIL_ALLOW_LEGACY_INIT="true"
$env:ALEMBIC_DATABASE_URL="postgresql+psycopg://<dev-user>:<password>@localhost:5432/<database>"
python -m app.scripts.init_database
```

**Linux / macOS:**

```bash
PYTHONPATH=backend PAGETRAIL_ALLOW_LEGACY_INIT=true \
ALEMBIC_DATABASE_URL="postgresql+psycopg://<dev-user>:<password>@127.0.0.1:5432/<database>" \
python -m app.scripts.init_database
```

**Render Shell:**

```bash
# Deprecated command. Do not run against Render/Supabase.
# Use the controlled GitHub migration workflow instead.
```

The legacy command is preserved only as an explicit local-development wrapper.
It invokes Alembic with `ALEMBIC_DATABASE_URL`; it never falls back to
`DATABASE_URL` or `DATABASE_ADMIN_URL`, and it refuses remote hosts. Normal
FastAPI startup and Render deployment never call it.

### Project Operations Database Foundation

The SQLAlchemy metadata now contains the existing `users`, `conversations`,
`chat_messages`, `long_term_memory`, and RAG `rag_documents` tables plus:
`organizations`, `organization_members`, `projects`, `project_members`,
`tasks`, `milestones`, `task_dependencies`, `project_documents`,
`meeting_notes`, `agent_runs`, `agent_approvals`, `agent_events`,
`agent_artifacts`, `agent_schedules`, `integration_connections`, and
`audit_logs`.

```mermaid
erDiagram
    USERS ||--o{ ORGANIZATIONS : creates
    USERS ||--o{ ORGANIZATION_MEMBERS : joins
    ORGANIZATIONS ||--o{ ORGANIZATION_MEMBERS : has
    ORGANIZATIONS ||--o{ PROJECTS : contains
    PROJECTS ||--o{ PROJECT_MEMBERS : has
    PROJECTS ||--o{ TASKS : contains
    PROJECTS ||--o{ MILESTONES : has
    TASKS ||--o{ TASK_DEPENDENCIES : depends_on
    PROJECTS ||--o{ PROJECT_DOCUMENTS : stores
    PROJECTS ||--o{ MEETING_NOTES : records
    ORGANIZATIONS ||--o{ AGENT_RUNS : owns
    AGENT_RUNS ||--o{ AGENT_EVENTS : emits
    AGENT_RUNS ||--o{ AGENT_APPROVALS : requests
    AGENT_RUNS ||--o{ AGENT_ARTIFACTS : produces
    ORGANIZATIONS ||--o{ INTEGRATION_CONNECTIONS : authorizes
    ORGANIZATIONS ||--o{ AUDIT_LOGS : records
```

Project assignees are constrained by a project-membership foreign key.
Dependency self-links and duplicates are database-constrained; same-project
links are constrained by composite foreign keys. Dependency cycle detection
belongs in the future task service because it requires graph traversal.

RLS is not enabled for the new project/operations tables by the initializer.
Existing RLS-enabled tables were observed without policies, and the inspected
migration role had BYPASSRLS=true. The documented pagetrail_runtime role also
requires deployment-time provisioning/LOGIN configuration. Application-level
membership checks remain necessary, but must not be described as production-
grade database-enforced tenant isolation. credential_reference stores only a
reference, not OAuth tokens; encryption and secret-manager integration are
required before third-party integrations are enabled.

### Health Endpoints

| Endpoint | Function |
|---|---|
| `/health/live` | HTTP process health. |
| `/health/ready` | PostgreSQL connectivity check. |

Use `/health/live` for the Render process health check. Use `/health/ready` to verify database readiness.

---

## 14. Testing

Run backend tests from the repository root.

```powershell
# User isolation
python -m pytest backend/tests/test_user_isolation.py -v

# Document routes
python -m pytest backend/tests/test_document_routes.py -v

# Startup safety
python -m pytest backend/tests/test_startup_safety.py -v
```

Run all tests:

```powershell
$env:PYTHONPATH="backend"
$env:PAGETRAIL_GUARDRAILS="false"

python -m pytest backend/tests -v
```

The 7 December 2026 Task 02 worklog reports 68 backend tests passed, 3 skipped and 2 warnings. The skipped tests cover PostgreSQL RLS identity/connection-pool reset, RAG identity and checkpoint-pool identity. GitHub/provider requests in that work phase were mocked; the result is not live-service verification. Provision a separate disposable PostgreSQL test database (never production Supabase) before treating the skipped identity/isolation tests as closed. Add live GitHub smoke tests and end-to-end project-document retrieval tests before release.

---

## 15. Security and Reliability

### Current Security Status

- Application-level conversation ownership checks.
- User-scoped document retrieval.
- Memory ownership validation.
- User and conversation context passed through `ToolRuntime`.
- User-specific checkpoint namespaces.
- Server-side credential management.
- Upload size restrictions.

> **Release blocker — database isolation is not proven.** The inspected production schema had RLS enabled on several existing tables but no policies; the inspected database role had BYPASSRLS=true. The migration notes also record that pagetrail_runtime requires a valid least-privileged login/connection configuration. Custom Pagetrail JWT identity propagation and transaction-local app.user_id handling are documented, but this does not itself create RLS policies. Do not claim production-grade multi-tenant isolation until the runtime role, trusted identity path, policy design and real PostgreSQL integration tests are verified.

### Planned Agent Guardrails

```mermaid
flowchart TD
    A["Agent Tool Request"]
    --> B["Validate Arguments"]
    --> C["Check User Permissions"]
    --> D{"Sensitive Action?"}

    D -->|Yes| E["Request User Approval"]
    D -->|No| F["Execute Tool"]

    E -->|Approved| F
    E -->|Rejected| X["Cancel Operation"]

    F --> G["Verify Result"]
    G --> H["Record Audit Event"]
```

Planned reliability controls:

- Input validation and structured tool schemas.
- Project-level access control.
- Human approval for sensitive actions.
- Audit logging.
- Prompt-injection protection.
- Execution timeouts and retry limits.
- Idempotent tool operations.
- Workflow persistence and recovery.

---

## 16. Deployment and Troubleshooting

**Demo endpoint (availability and deployment status unverified):** https://pagetrail.onrender.com

Render free-credit suspension and earlier port-binding issues were encountered. A move to another host was discussed but is not confirmed. Do not assume the endpoint is currently serving the latest repository version.

### Deployment Checklist

1. Push reviewed changes to GitHub.
2. Configure the Render Docker service.
3. Set required environment variables.
4. Verify Supabase connectivity.
5. Confirm `pgvector` is enabled.
6. Run database initialization when required.
7. Configure `/health/live`.
8. Verify `/health/ready` after deployment.

### Common Issues

| Error | Possible Cause | Fix |
|---|---|---|
| Out-of-memory crash | Guardrails ML models | Set `PAGETRAIL_GUARDRAILS=false` on low-memory instances. |
| No open ports detected | Startup exception or OOM | Inspect early deployment logs and verify port binding. |
| Embedding failure | Missing Gemini key | Verify `GEMINI_API_KEY`. |
| Web search failure | Tavily key issue | Verify `TAVILY_API_KEY`. |
| Frontend 503 | Missing production build | Rebuild Docker image. |
| Database connection failure | Incorrect URL or credentials | Verify Supabase connection settings. |

### Low-Memory Hosting

On instances with approximately 512 MB RAM, use:

```dotenv
PAGETRAIL_GUARDRAILS=false
```

With lazy imports, this avoids loading the optional ML detector packages into the web process during startup.

Regex-based jailbreak checks remain active, but ML-based jailbreak classification and ML-based PII redaction are skipped.

This reduces memory consumption but provides less protection than the complete ML-based configuration.

---

## 17. Development Roadmap

The roadmap is organized around the engineering-intelligence foundation already developed and the next three product milestones. Production verification and security work are cross-cutting requirements, not optional polish.

### Immediate release-readiness work — close Task 02

- [ ] Confirm the intended Git branch, commit and push/merge state for Task 02.
- [ ] Review the 006_assistant_context and 007_rag_scope migration chain, target database and SQL.
- [ ] Run the protected controlled migration workflow only after the target/preflight review; verify the actual revision afterward.
- [ ] Run live GitHub smoke tests: one pull-request review, one failed Actions run (when available) and one issue-triage operation.
- [ ] Verify GitHub App installation permissions, token scopes and rate-limit behavior.
- [ ] Implement project-document content retrieval with project-scoped authorization; do not present metadata-only access as document Q&A.
- [ ] Provision a disposable PostgreSQL integration-test database and close the three skipped RLS/identity/pool tests.
- [ ] Verify the least-privileged runtime database role and trusted identity propagation.
- [ ] Finish Task 01.6 landing-page, theme, responsive, accessibility and truthful-product-claims QA.
- [ ] Verify deployment health and the version actually serving traffic.

### Task 03 — Project Coordinator

- [ ] Retrieve authorized project documents and meeting notes.
- [ ] Extract decisions, action items, owners, due dates and dependencies.
- [ ] Compare proposed work with existing tasks to avoid duplicates.
- [ ] Generate structured task and milestone proposals.
- [ ] Request approval before consequential writes.
- [ ] Create/update tasks through deterministic, permission-checked application services.
- [ ] Verify persisted changes and record AgentRun/AgentEvent/audit evidence.
- [ ] Identify overdue tasks, blockers and project risks.
- [ ] Produce evidence-backed progress summaries and reports.

**Definition of done:** The agent turns source-backed project information into permission-checked, traceable and reviewed task changes, and verifies the persisted outcome.

### Task 04 — Remediation & Validation

- [ ] Generate a proposed code patch.
- [ ] Show the exact diff and supporting evidence.
- [ ] Obtain explicit human approval.
- [ ] Apply the change in an isolated branch/workspace.
- [ ] Run tests outside the FastAPI request process.
- [ ] Capture reproducible test output and clean up failed workspaces safely.
- [ ] Prepare a pull request for human review.

**Definition of done:** No arbitrary repository code executes inside the API process; changes are approved, isolated, tested and reviewable.

### Task 05 — Unified Engineering Operations Dashboard

- [ ] Combine project health and project context.
- [ ] Show repository intelligence and scan history.
- [ ] Show code-review findings, CI failures and issue triage.
- [ ] Show tasks, milestones, dependencies and blockers.
- [ ] Show agent runs, events and approval queue.
- [ ] Use real persisted data, clear ownership and truthful status labels.
- [ ] Avoid simulated activity or fabricated metrics.

**Definition of done:** One operational view of engineering work using persisted, permission-checked data.

### Cross-cutting production hardening

- [ ] Least-privileged runtime database role and verified identity propagation.
- [ ] PostgreSQL RLS policy design and end-to-end isolation tests.
- [ ] Live GitHub and model-provider verification.
- [ ] Agent execution evaluations and regression tests.
- [ ] Structured logs, tracing, error monitoring and latency/cost measurement.
- [ ] Controlled migration, deployment and rollback procedures.
- [ ] Integration credential encryption and secret-management design.
- [ ] LLM model/provider failover with tool compatibility and streaming-safe retries.
- [ ] Document data-sharing implications when requests use third-party providers.

### Later integrations and automation

- [ ] Google Calendar.
- [ ] Gmail.
- [ ] External notifications.
- [ ] Scheduled project monitoring and background execution.

Do not introduce Kafka, Redis, Kubernetes or a separate operational database without a measured requirement. Prioritize a complete, secure project-to-task workflow before expanding integrations.

## 18. Contributing

Contributions and feedback are welcome.

1. Fork the repository.
2. Create a feature branch.
3. Implement and test changes.
4. Submit a pull request with a clear description.

Please do not commit API keys, environment files, database credentials or user data.

---

## Author

**Subash Balaji**

- GitHub: [@sxb05](https://github.com/sxb05)
- Repository: [Pagetrail](https://github.com/sxb05/Pagetrail)
- Live Application: [pagetrail.onrender.com](https://pagetrail.onrender.com)

---

**Pagetrail — Turning project knowledge into coordinated execution.**
