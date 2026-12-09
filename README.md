# Pagetrail

**AI Project Operations Agent — From project knowledge to coordinated execution.**

<div align="center">

[![Live Demo](https://img.shields.io/badge/Live%20Demo-Pagetrail-2ea44f?style=for-the-badge)](https://pagetrail.onrender.com)
[![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-Backend-009688?style=for-the-badge&logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![React](https://img.shields.io/badge/React-TypeScript-3178C6?style=for-the-badge&logo=typescript&logoColor=white)](https://react.dev/)
[![LangGraph](https://img.shields.io/badge/LangGraph-Agent%20Orchestration-1C3C3C?style=for-the-badge)](https://www.langchain.com/langgraph)
[![PostgreSQL](https://img.shields.io/badge/PostgreSQL-Supabase-4169E1?style=for-the-badge&logo=postgresql&logoColor=white)](https://supabase.com/)

**Live Demo:** https://pagetrail.onrender.com  
**Repository:** https://github.com/sxb05/Pagetrail

</div>

---

## 01. Overview

Pagetrail is an AI-powered project operations workspace designed to help teams understand project information, coordinate tasks and monitor project execution.

It aims to transform scattered information across documents, meeting notes, conversations and development tools into actionable work through intelligent agents.

### Core Concept

```mermaid
flowchart LR
    A["Project Information<br/>Documents · Meetings · Tasks"] 
    --> B["Project Intelligence<br/>Understand · Retrieve · Analyse"]
    --> C["AI Operations Agent<br/>Plan · Decide · Execute"]
    --> D["Coordinated Execution<br/>Tasks · Milestones · Reports"]
```

### Product Pillars

| Pillar | Purpose |
|---|---|
| Project Intelligence | Understand project requirements and documentation. |
| Task Coordination | Extract, organise, assign and track work. |
| Agentic Execution | Plan and execute multi-step operations using tools. |
| Project Monitoring | Identify overdue tasks, dependencies and blockers. |
| Automated Reporting | Generate project summaries and progress reports. |
| Integrations | Connect external applications and services. |

> **Development status:** The existing application provides document-grounded AI conversations, RAG, web search, persistent memory and conversation management. The Project Operations Agent, task management and external integrations are the next development milestones. Planned capabilities are not represented as completed features.

---

## 02. Current Features

The existing application provides the knowledge and conversational foundation for Pagetrail.

| Module | Implemented Functionality |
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

---

## 03. Project Operations Agent

The primary development direction is an AI agent that coordinates project execution rather than simply answering questions.

### Repository Intelligence MVP

The backend exposes a read-only repository scan for an active GitHub repository already linked to the requested project:

- `POST /api/projects/{project_id}/agent-ops/scans` starts a scan. The JSON body requires `repository_id` and an `idempotency_key`; `llm_consent` defaults to `false`.
- `GET /api/projects/{project_id}/agent-ops/scans` lists scans visible to project members.
- `GET /api/projects/{project_id}/agent-ops/scans/{run_id}` returns a project-scoped report.

Scans inspect at most 40 text files, 64 KiB per file and 500 KiB total. The report includes repository and commit metadata, a bounded inventory, validated evidence-backed findings, and approval-required remediation suggestions. Gemini reasoning is used only when consent is explicitly enabled; source excerpts are redacted and bounded before model processing. Scans never execute repository code or write to GitHub.

### Planned Capabilities

```mermaid
flowchart TD
    A["PROJECT ONBOARDING<br/>Requirements · Documents"]
    --> B["MEETING INTELLIGENCE<br/>Decisions · Action Items"]
    B --> C["TASK COORDINATION<br/>Create · Assign · Update"]
    C --> D["PROJECT MONITORING<br/>Deadlines · Dependencies"]
    D --> E["PROJECT INTELLIGENCE<br/>Blockers · Risk Analysis"]
    E --> F["REPORT GENERATION<br/>Progress · Next Actions"]
```

| Capability | Planned Function |
|---|---|
| Project Onboarding | Extract objectives, deliverables and requirements. |
| Meeting Intelligence | Convert meeting notes into structured action items. |
| Task Management | Generate, assign and update project tasks. |
| Dependency Tracking | Identify relationships and potential blockers. |
| Milestone Monitoring | Track deadlines and project deliverables. |
| Project Intelligence | Analyse progress and identify execution risks. |
| Report Generation | Produce DOCX and PDF progress reports. |
| External Integrations | Connect GitHub, Gmail and Google Calendar. |
| Human Approval | Request permission before sensitive actions. |

### Example: Project-to-Execution Workflow

**User instruction:**

"Review the project documents and meeting notes, identify pending activities, assign tasks and prepare a progress report."

```mermaid
flowchart TD
    U["User Request"]
    --> R["Retrieve Project Documents"]
    --> A["Analyse Meeting Notes"]
    --> T["Extract Action Items"]
    --> C["Check Existing Tasks"]

    C --> D["Identify Missing Tasks"]
    D --> P["Propose Assignments"]

    P --> H{"User Approval"}

    H -->|Approved| E["Create Tasks in PostgreSQL"]
    H -->|Rejected| X["Revise or Cancel Proposal"]

    E --> V["Verify Database Changes"]
    V --> G["Generate Progress Report"]
    G --> O["Present Results to User"]
```

---

## 04. How the Agent Works

Pagetrail uses an orchestrated workflow in which the LLM determines what needs to happen, while application tools perform the actual operations.

### Agent Execution Lifecycle

```mermaid
flowchart TD
    A["USER GOAL"] --> B["Understand Intent"]
    B --> C["Retrieve Context"]
    C --> D["Generate Execution Plan"]
    D --> E["Select Tools"]
    E --> F["Execute Operation"]

    F --> G{"Approval Required?"}

    G -->|Yes| H["Human Approval"]
    G -->|No| I["Continue"]

    H -->|Approved| I
    H -->|Rejected| J["Revise or Stop"]

    I --> K["Verify Result"]
    K --> L{"Successful?"}

    L -->|No| M["Retry / Re-plan"]
    M --> E

    L -->|Yes| N{"More Steps?"}

    N -->|Yes| E
    N -->|No| O["Save Execution Results"]
```

### Agent Components

| Component | Responsibility |
|---|---|
| Planner | Break user goals into executable steps. |
| Retriever | Retrieve project documents and existing data. |
| Tool Executor | Invoke application and external tools. |
| Approval Handler | Pause for user approval when necessary. |
| Verifier | Validate the result of each operation. |
| Execution Manager | Maintain state and execution history. |

**Design principle:** Use LLMs for reasoning and structured extraction. Use Python and SQL for deterministic operations, validation and database changes.

---

## 05. System Architecture

### A. Current Architecture

The existing system consists of a React frontend, FastAPI backend, LangGraph conversational workflow, Gemini and Supabase PostgreSQL.

```mermaid
flowchart TD
    U["User"]
    --> FE["React Frontend"]

    FE --> AUTH["Authentication"]
    AUTH --> API["FastAPI Backend"]

    API --> ROUTES["Protected API Routes"]

    ROUTES --> DB[("Supabase PostgreSQL")]
    ROUTES --> RAG["Document Retrieval"]
    ROUTES --> AGENT["LangGraph Agent"]

    RAG --> EMB["Gemini Embeddings"]
    EMB --> DB

    AGENT --> LLM["Google Gemini"]
    AGENT --> TOOLS["Runtime-scoped Tools"]

    TOOLS --> MEMORY["Long-term Memory"]
    TOOLS --> WEB["Tavily Web Search"]

    MEMORY --> DB
    AGENT --> CHECK["PostgreSQL Checkpointer"]
    CHECK --> DB
```

### B. Target Agent Architecture

The following is the proposed architecture for the Project Operations Agent.

```mermaid
flowchart TB
    U["User / Project Team"]
    --> FE["Pagetrail Workspace"]

    FE --> API["FastAPI Backend"]
    API --> AUTH["Authentication & Permissions"]

    AUTH --> ORCH["LangGraph Orchestrator"]

    subgraph AGENT["Agent Execution Layer"]
        ORCH --> PLAN["Planner"]
        ORCH --> RET["Knowledge Retriever"]
        ORCH --> EXEC["Tool Executor"]
        ORCH --> APPROVAL["Human Approval"]
        EXEC --> VERIFY["Result Verifier"]
    end

    subgraph TOOLS["Tool Integration Layer"]
        EXEC --> TASK["Task Management"]
        EXEC --> DOC["Document Generation"]
        EXEC --> GH["GitHub API"]
        EXEC --> GC["Google Calendar API"]
        EXEC --> GM["Gmail API"]
    end

    subgraph DATA["Persistence Layer"]
        DB[("Supabase PostgreSQL")]
        VEC["pgvector"]
        STORE["Supabase Storage"]
        CHECK["LangGraph Checkpointer"]
    end

    RET --> VEC
    TASK --> DB
    DOC --> STORE
    VERIFY --> DB
    ORCH --> CHECK
```

*The target architecture will be implemented incrementally. External integrations and project operations are planned additions.*

---

## 06. Technology Stack

### Current Stack

| Layer | Technology |
|---|---|
| Frontend | React 18, Vite, TypeScript |
| UI | Framer Motion, Lucide React |
| Backend | Python 3.11+, FastAPI, Uvicorn |
| Agent Framework | LangGraph, LangChain |
| LLM | Google Gemini |
| Embeddings | Gemini `gemini-embedding-001` |
| Database | Supabase PostgreSQL |
| ORM | SQLAlchemy |
| Vector Search | pgvector |
| Document Parsing | pypdf, docx2txt |
| Web Search | Tavily |
| State Persistence | LangGraph PostgreSQL Checkpointer, psycopg-pool |
| Guardrails | Guardrails AI |
| Containerization | Docker |
| Hosting | Render |

### Planned Additions

| Component | Technology | Purpose |
|---|---|---|
| Model Routing | Gemini Flash / Flash-Lite | Cost-aware model selection. |
| Background Jobs | Redis, Celery | Asynchronous and scheduled execution. |
| DOCX Generation | python-docx | Project reports and documents. |
| PDF Generation | ReportLab | Downloadable reports. |
| Spreadsheet Generation | openpyxl | Project trackers and reports. |
| Calendar | Google Calendar API | Meeting scheduling. |
| Email | Gmail API | Follow-ups and communication. |
| Development Tools | GitHub API | Issues, pull requests and repository activity. |
| Observability | LangSmith, Sentry | Agent tracing and error monitoring. |

---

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

### Planned Project Data Model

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

*Proposed domain model, not an existing database migration. Additional membership, audit and integration tables will be required.*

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

The scoped RAG workspace change adds Alembic revision
`007_rag_scope` (building on `006_assistant_context`); apply it through the
manually dispatched **Controlled Database Migrations** workflow on `main`
before deploying the corresponding application version. The workflow requires
the exact confirmation `APPLY-007`, performs a read-only revision-aware schema
preflight, upgrades to revision 007, and verifies the result. Application
startup and normal Render deployments do not apply migrations. See
`MIGRATIONS.md` for the protected environment setup and rollout procedure.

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

RLS is not enabled for these new tables by the initializer yet. Existing
runtime roles and incomplete policies must be reviewed before activation;
application-level organization membership and project membership checks remain
required. `credential_reference` stores only a reference to a future encrypted
secret, not OAuth tokens. Token encryption and a secret-manager integration are
required before integrations are enabled.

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

Agent execution, tool permissions, approval workflows and task operations will require additional tests as they are implemented.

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

> **Important: Production Row-Level Security is incomplete.** RLS is enabled on the five existing application tables, but zero policies are configured and the current backend role has `BYPASSRLS = true`. Database-level row isolation is therefore not enforced. Do not claim production-grade multi-tenant isolation until policies and least-privileged database access are implemented and verified.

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

**Production demo:** https://pagetrail.onrender.com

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

```mermaid
flowchart TD
    A["PHASE 1<br/>Project Management Foundation"]
    --> B["PHASE 2<br/>Operations Agent"]

    B --> C["PHASE 3<br/>Proactive Coordination"]

    C --> D["PHASE 4<br/>External Integrations"]

    D --> E["PHASE 5<br/>Production Reliability"]
```

### Phase 1 — Project Management Foundation

- [ ] Projects and workspaces.
- [ ] Team membership and roles.
- [ ] Task creation and assignment.
- [ ] Task status and priorities.
- [ ] Milestones and dependencies.
- [ ] Project dashboard.

### Phase 2 — Project Operations Agent

- [ ] LangGraph operations orchestrator.
- [ ] Project context retrieval.
- [ ] Meeting-note analysis.
- [ ] Action-item extraction.
- [ ] Structured task generation.
- [ ] Tool execution.
- [ ] Human approval workflows.
- [ ] Document and progress report generation.

### Phase 3 — Proactive Coordination

- [ ] Background job execution.
- [ ] Scheduled project monitoring.
- [ ] Overdue task detection.
- [ ] Dependency and blocker analysis.
- [ ] Automated progress reports.
- [ ] Workflow recovery and verification.

### Phase 4 — Integrations

- [ ] GitHub API.
- [ ] Google Calendar API.
- [ ] Gmail API.
- [ ] External notifications.
- [ ] Cross-application workflows.

### Phase 5 — Production Reliability

- [ ] PostgreSQL RLS policies.
- [ ] Least-privileged database access.
- [ ] Cross-user isolation testing.
- [ ] Agent execution evaluations.
- [ ] Cost and latency monitoring.
- [ ] Integration credential management.
- [ ] Audit logging.
- [ ] Background worker deployment.

---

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
