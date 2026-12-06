# Relay — Multi-Tenant AI Support & Company Intelligence Platform (Architecture Overview)

> Instant KB-grounded support for customers. Live prompt control, escalation auditing, and GraphRAG intelligence for your company.

> **Looking for the RelateDB by Neo4j Hackathon guide & quick setup?** See [README.md](./README.md).

Relay is a multi-tenant AI support and company intelligence platform powered by **LangGraph multi-agent orchestration, Retrieval-Augmented Generation (RAG) with Azure AI Search, per-company RelateDB GraphRAG, FastAPI, Supabase (PostgreSQL & Storage), and a TanStack Start (React 19) frontend**.

Relay features two synchronized operational surfaces:
1. **The Customer Support Portal**: A continuous conversational interface that supports multi-request routing, conversational interrupts, screenshot analysis, grounded technical and billing troubleshooting, and automated escalation to human support teams.
2. **The Company Administrative Console (`/admin`)**: A centralized operations & intelligence portal for onboarding companies, inspecting live support analytics and the **Support Intelligence Graph** (GraphRAG Analyst, KB Blind Spots, User Reply Gaps, Feature Friction, and KB Patch Drafts), uploading knowledge base PDFs, auditing conversation histories, and customizing the 8 LangGraph agent prompt templates with real-time preview.


![Relay Home Showcase](./screenshots/home-hero.jpg)


---

## Table of Contents

- [Key Capabilities](#key-capabilities)
- [Architecture Overview](#architecture-overview)
- [Multi-Tenant Architecture & Company Isolation](#multi-tenant-architecture--company-isolation)
- [Multi-Request Routing Architecture (Relay Engine)](#multi-request-routing-architecture-relay-engine)
- [Agent Responsibilities & LangGraph Workflow](#agent-responsibilities--langgraph-workflow)
- [Administrative Console (`/admin`)](#administrative-console-admin)
  - [1. Overview Dashboard (`/admin`)](#1-overview-dashboard-admin)
  - [2. Company Portals & Onboarding (`/admin/companies`)](#2-company-portals--onboarding-admincompanies)
  - [3. Conversations Explorer (`/admin/conversations`)](#3-conversations-explorer-adminconversations)
  - [4. Knowledge Base & Document Pipeline (`/admin/knowledge`)](#4-knowledge-base--document-pipeline-adminknowledge)
  - [5. Agent Prompts Studio (`/admin/prompts`)](#5-agent-prompts-studio-adminprompts)
  - [6. Company Profile & Handoff Settings (`/admin/company`)](#6-company-profile--handoff-settings-admincompany)
  - [7. Support Intelligence Studio (`/admin/intelligence`)](#7-support-intelligence-studio-adminintelligence)
- [Support Intelligence Graph (RelateDB & GraphRAG)](#support-intelligence-graph-relatedb--graphrag)
- [Knowledge Base & Ingestion Pipeline](#knowledge-base--ingestion-pipeline)
- [Evidence Assessment & Grounded Generation](#evidence-assessment--grounded-generation)
- [Escalation Workflow](#escalation-workflow)
- [Reliability, Idempotency & Error Handling](#reliability-idempotency--error-handling)
- [Deterministic Non-LLM Evaluations](#deterministic-non-llm-evaluations)
- [Technology Stack](#technology-stack)
- [Configuration & Environment Variables](#configuration--environment-variables)
- [Installation & Local Execution](#installation--local-execution)
- [Running Automated Tests](#running-automated-tests)
- [Security & Open-Source Readiness](#security--open-source-readiness)
- [License & Contributing](#license--contributing)

---

## Key Capabilities

- **Multi-Tenant Isolation**: Host multiple companies on a single deployment. Customer retrieval is strictly isolated using `company_id` metadata filtering on a shared Azure AI Search index, and each company owns an isolated RelateDB `.rl` graph store (`data/support_graphs/<company_id>.rl`).
- **Relay Multi-Request Routing Engine**: Allows customers to submit multiple distinct requests (e.g., initiating a product return followed by asking an unrelated shipping question) in a single continuous chat window. Independent LangGraph checkpoints run per request while maintaining a unified linear transcript and injecting historical precontext summaries.
- **Support Intelligence Graph (RelateDB GraphRAG)**: Automatically projects every completed or escalated request into a normalized per-company knowledge graph (`Issue`, `Feature`, `KnowledgeGap`, `UserInfoGap`, `KnowledgeChunk`, `Resolution`, `Feedback`) with vector cross-links (`RELATED_TO`, `SIMILAR_REQUEST`, `FOLLOWS_CUSTOMER_HISTORY`), interactive SVG exploration, GraphRAG Q&A, and one-click KB patch drafting.
- **Visual Administrative Suite**:
  - Live 7-day conversation metrics, assistant resolution rates, and escalation counts.
  - Interactive "Needs your team" escalation queue showing real customer query headings.
  - Multi-company switcher and instant company onboarding with automatic baseline prompt seeding.
  - Full conversation audit tool with GitHub-Flavored Markdown chat bubbles, case state inspection, and signed Supabase Storage screenshot viewing.
  - In-browser knowledge base management with background PDF extraction (`pymupdf4llm`), hierarchy-aware chunking, embedding generation, and active/inactive status toggling.
  - Dynamic prompt customization across all 8 LangGraph agent prompts with variable placeholders (`{{company_name}}`, `{{company_domain}}`, `{{support_email}}`) and live real-time preview.
- **Screenshot & Visual Diagnostic Analysis**: Image Analyser extracts visible error codes, UI states, and browser clues without inventing hidden server states.
- **Evidence-Grounded RAG**: Retrieval Query Generator and Solution Curator assess document relevance, applicability, and policy eligibility before the Solution Builder generates customer guidance.
- **Deterministic Non-LLM Benchmarking**: 100% reproducible test suites for RAG precision/recall and agent routing without consuming external LLM judge tokens.

#### Company Intelligence Layer & RelateDB Graph Studio
![Relay Company Intelligence Story](./screenshots/home-intelligence.jpg)

#### Support Intelligence Overview (`/admin/intelligence`)
![Support Intelligence Overview](./screenshots/intelligence-overview.jpg)

#### Subgraph Neighborhood Explorer & Admin Intelligence Analyst
![Subgraph Explorer & Analyst](./screenshots/intelligence-explorer.jpg)

#### RelateDB Graph Schema Blueprint
![Graph Schema Blueprint](./screenshots/graph-blueprint.jpg)

#### Customer Support Portal (`/support` with Hosted Company Switcher)
![Customer Support View](./screenshots/customer-view.jpg)

#### Knowledge Base & Automatic RAG Pipeline (`/admin/knowledge`)
![Knowledge Base Pipeline](./screenshots/knowledge-base.png)

#### Agent Prompts Studio (`/admin/prompts`)
![Agent Prompts Studio](./screenshots/agent-prompts.jpg)


---

## Architecture Overview

```mermaid
flowchart TB
    subgraph Client Layer ["Frontend (TanStack Start / React 19)"]
        CP[Customer Support Portal /]
        AC[Administrative Console /admin]
    end

    subgraph API Layer ["FastAPI Backend (Port 8081)"]
        API[FastAPI Application]
        Router[Relay Request Router]
        AdminSvc[Admin Services: Metrics, Prompts, Knowledge]
        IntSvc[Support Intelligence & GraphRAG Service]
    end

    subgraph Agent Layer ["LangGraph Multi-Agent Engine"]
        LG[StateGraph Checkpoint Engine]
        IC[Intent Classifier]
        IA[Image Analyser]
        RS[Reasoner]
        FA[Follow-up Agent]
        QG[Retrieval Query Generator]
        SC[Solution Curator]
        SB[Solution Builder]
        ER[Escalation Router]
        BH[Billing Handler]
        TH[Tech Support Handler]
    end

    subgraph Storage & Cloud Services
        PG[(Supabase PostgreSQL: Conversations, Prompts, Subgraph JSON)]
        S3[(Supabase Storage: Screenshots & PDFs)]
        AS[(Azure AI Search: Shared Index with company_id Filter)]
        RL[(RelateDB: data/support_graphs/<company_id>.rl)]
        AO[Azure OpenAI / OpenAI: LLM & text-embedding-3-large]
        RSND[Resend: Escalation Email Service]
    end

    CP -->|SSE / REST| API
    AC -->|REST Admin API| API
    API --> Router
    API --> AdminSvc
    API --> IntSvc
    Router --> LG
    LG --> IC --> RS --> FA
    RS --> ER --> BH & TH
    FA --> QG --> AS
    AS --> SC --> SB
    SB -->|Terminal State| IntSvc
    ER -->|Terminal State| IntSvc
    IntSvc --> RL
    IntSvc --> PG
    AdminSvc --> PG
    AdminSvc --> S3
    AdminSvc --> AS
    LG --> PG
    BH & TH --> RSND
```

---

## Multi-Tenant Architecture & Company Isolation

Relay is built from the ground up to support multiple client companies simultaneously while maintaining total tenant isolation:

1. **Shared Vector Search Index with Metadata Filtering**:
   - Instead of provisioning separate vector indexes per company (which exceeds resource limits on free or shared cloud tiers), Relay uses a unified Azure AI Search index (`AZURE_SEARCH_INDEX`, defaulting to `crackers-customer-support-v2`).
   - Every ingested chunk contains a top-level `company_id` metadata attribute (e.g., `crackers`, `fintech_pay`, `health_plus`).
   - During customer RAG retrieval, the query engine applies a strict filter:
     ```odata
     company_id eq 'target_company_id' and is_active eq true
     ```
   - This guarantees that customers and agents can only search and retrieve documentation belonging to their selected company.

2. **Isolated Per-Company RelateDB Graph Files**:
   - Each company maps to its own isolated RelateDB file (`data/support_graphs/<company_id>.rl`), owned exclusively by one dedicated actor thread inside `TenantRelateActorPool` (`api/services/graph_engine.py`).

3. **Dynamic Prompt Parameterization**:
   - Each company maintains its own set of 8 agent prompt templates stored in the `company_prompts` database table.
   - Prompts use template variables:
     - `{{company_name}}` — Human-readable company title (e.g., "Crackers", "FinTech Pay").
     - `{{company_domain}}` — Primary website domain (e.g., "crackers.shop", "pay.fintech.io").
     - `{{support_email}}` — Dedicated customer escalation inbox.
   - When a customer interacts with the support assistant, the agent prompts are rendered in real-time with the company's specific branding and guidelines.

4. **Company-Specific Escalation Routing**:
   - When an issue requires human handoff, the Billing and Technical Support handlers dynamically route internal escalation briefs to the target company's configured `escalation_email` address rather than a static inbox.

---

## Multi-Request Routing Architecture (Relay Engine)

Traditional chatbots assume a 1:1 relationship between a conversation thread and an underlying agent state. Relay decouples conversation sessions from task lifecycles:

```mermaid
flowchart TD
    subgraph Continuous Conversation ["Customer Chat Session (conversation_id)"]
        UI[Continuous Chat UI]
        Transcript[(Database Transcript: conversation_messages)]
    end

    subgraph Router Layer ["Relay Request Router"]
        Router{Request Router}
    end

    subgraph Independent Graph Threads ["LangGraph Threads (thread_id = request_id)"]
        R1[Request 1: Return Order #101]
        R2[Request 2: Shipping Inquiry]
    end

    subgraph Context Store ["Precontext Summaries"]
        PC[(conversation_precontext)]
    end

    UI --> Router
    Router -- "CONTINUE_REQUEST" --> R1
    Router -- "NEW_REQUEST" --> R2
    Router -- "CLARIFY_ROUTING" --> UI

    R1 -- "Terminal State" --> PC
    PC -. "Historical Summary" .-> R2
    R1 --> Transcript
    R2 --> Transcript
    Transcript --> UI
```

### Core Routing Principles

1. **Identity Separation**:
   - `conversation_id`: Identifies the persistent, user-facing chat session stored in `public.conversation_ownership`.
   - `request_id`: Identifies an individual task lifecycle stored in `public.conversation_requests` and serves as the LangGraph checkpoint `thread_id`.
   - `conversation_id` is **never** used directly as a LangGraph thread ID.
2. **Deterministic Zero-Pending Fast Path**:
   - When a customer sends a message and no previous requests in that conversation are in an `awaiting_input` state, the router immediately classifies the turn as `NEW_REQUEST` without calling an LLM, saving latency and token cost.
3. **Structured Routing Decisions**:
   - `CONTINUE_REQUEST`: Resumes the targeted pending LangGraph thread checkpoint via `Command(resume=...)`.
   - `NEW_REQUEST`: Spawns a fresh, independent LangGraph thread with its own `request_id`.
   - `CLARIFY_ROUTING`: Emits an immediate clarifying question (e.g., when a user's input is ambiguous across multiple pending actions) without invoking the graph.
4. **Asynchronous Precontext Summarization**:
   - When a request reaches a terminal state (`completed` or `escalated`), a concise precontext summary is recorded in `public.conversation_precontext`.
   - Future new requests in the same conversation automatically inject these historical summaries into their starting context, ensuring the assistant remembers customer facts without bloating the prompt with full past histories.
5. **Linear Transcript Integrity**:
   - The authoritative transcript is read from `public.conversation_messages` ordered by `sequence_number`.
   - Checkpoint resumes persist only delta messages (`messages[prior_message_count:]`), preventing message duplication in the database.

---

## Agent Responsibilities & LangGraph Workflow

```mermaid
flowchart TD
    A[Customer Message & Screenshot] --> B[Intent Classifier]
    B --> C[Reasoner]
    C --> D{Escalation Required?}

    D -- Yes --> E[Escalation Router]
    E --> F{Domain}
    F --> G[Billing Handler]
    F --> H[Technical Support Handler]
    G --> Z[END]
    H --> Z

    D -- No --> I[Follow-up Agent]
    I --> J{Next Action}
    J -- ask_followup --> K[Wait for Customer Input]
    K --> C
    J -- proceed --> L[Retrieval Query Generator]
    J -- escalate --> E
    J -- exit --> Z

    L --> M[Azure AI Search]
    M --> N[Evidence Sheet]
    N --> O[Solution Curator]
    O --> P[Solution Builder]
    P --> Q[Customer Response]
    Q --> C
```

| Agent | Responsibility |
|---|---|
| **Intent Classifier** | Classifies incoming requests into `Billing`, `Technical Support`, `General Inquiry`, or `Unsupported`. Does not diagnose or answer. |
| **Image Analyser** | Inspects customer screenshots to extract visible error codes, page titles, URLs, and UI states without making speculative backend inferences. |
| **Reasoner** | Central case brain: tracks issue severity, gaps, confirmed customer actions, and determines if escalation is necessary. |
| **Follow-up Agent** | Chooses conversational next step: `ask_followup`, `proceed` to RAG, `escalate`, or `exit`. |
| **Retrieval Query Generator** | Formulates a focused search query using the customer's problem statement and gathered facts. |
| **Solution Curator** | Evaluates retrieved search chunks for relevance, applicability, validity, and flags document gaps or unauthorized procedures. |
| **Solution Builder** | Generates the customer-facing response, clearly separating official company procedures from general troubleshooting suggestions. |
| **Escalation Router** | Directs escalated cases to the appropriate domain handler. |
| **Billing & Tech Handlers** | Prepares structured internal escalation summaries (Issue Summary, Confirmed Actions, Missing Info, Escalation Reason) and dispatches email notifications. |

---

## Administrative Console (`/admin`)

Relay includes a comprehensive, browser-based administrative operational suite at `/admin`:

### 1. Overview Dashboard (`/admin`)
- **Key Metrics**: Real-time 7-day conversation count, assistant resolution rate (percentage resolved without human intervention), total cases escalated to team, and active knowledge base documents.
- **7-Day Trend Chart**: Daily volume bar chart visualizing conversation throughput versus human escalations.
- **Live "Needs your team" Queue**: Escalated cases awaiting human agent attention. Each entry displays the **actual customer query heading**, customer name, time elapsed, and priority badge (`High` / `Critical`).

### 2. Company Portals & Onboarding (`/admin/companies`)
- **Visual Company Tiles**: Browse all registered tenant companies (e.g., Crackers, Northwind), view company details (slug, domain, active status), and switch active workspace with one click.
- **Instant Tenant Onboarding**: Register a new company with its name, slug, domain, escalation email, search index, and chat greeting. The system automatically seeds a complete baseline set of the 8 LangGraph agent prompt templates into the database.

### 3. Conversations Explorer (`/admin/conversations`)
- **Multi-Status Filtering**: Filter conversations by `All`, `Escalated`, `Open`, or `Resolved`.
- **Informative Thread List**: Displays the customer's initial query as the thread title, customer identity, relative timestamp, intent tag, and severity indicator.
- **Rich Transcript Viewer**:
  - Full GitHub-Flavored Markdown rendering supporting lists, bold/italics, and formatted code blocks.
  - Distinct styling for customer and assistant speech bubbles.
  - **Signed Screenshot Viewing**: Customer-uploaded screenshots are fetched via secure, signed Supabase Storage URLs and displayed inline with click-to-expand modal inspection.
- **Case State Inspector Sidebar**: Inspect internal LangGraph state:
  - Assessed Intent, Severity, Next Action, Resolution, and Satisfaction.
  - Reasoner's internal diagnosis notes.
  - Collected vs. Missing customer information.
  - Retrieved and assessed Knowledge Base Evidence Sheet.

### 4. Knowledge Base & Document Pipeline (`/admin/knowledge`)
- **Inventory Overview**: View all indexed company documents with version, effective date, total pages, searchable chunk count, active status switch, and index state (`Indexed`, `Processing`, `Inactive`).
- **In-Browser PDF Upload & Live Pipeline**:
  - Upload PDF documentation directly through the admin UI.
  - Automatically triggers the structure-aware ingestion pipeline in the background.
  - UI polls every 3 seconds to update document status from `Processing` to `Indexed` once chunking and vector indexing complete.

### 5. Agent Prompts Studio (`/admin/prompts`)
- **Interactive Template Editor**: Inspect and edit prompt templates for all 8 LangGraph agents:
  1. Intent Classifier
  2. Image Analyser
  3. Reasoner
  4. Follow-up Agent
  5. Retrieval Query Generator
  6. Solution Curator
  7. Solution Builder
  8. Billing & Tech Handlers
- **Dynamic Template Variables**: Clickable insertion chips for `{{company_name}}`, `{{company_domain}}`, and `{{support_email}}`.
- **Live Real-Time Preview**: Split-pane view displaying how the prompt compiles with the selected company's actual brand values before saving.

### 6. Company Profile & Handoff Settings (`/admin/company`)
- Manage company metadata: Name, website URL, escalation email address, marketing tagline, Azure AI Search index name, and the customer welcome greeting.
- Includes a live customer chat preview card showing how the greeting will appear to end users.

### 7. Support Intelligence Studio (`/admin/intelligence`)
- **Four Scrollable Executive Panels**:
  - **Top Issues & Escalations**: Canonical issue clusters with request volume, customer reach, escalation count, owning team, `Inspect subgraph` filter, and one-click `Draft KB Patch`.
  - **Feature Friction Ranking**: Product areas ranked by request hits and escalations.
  - **KB Blind Spots (`KnowledgeGap`)**: Missing, ambiguous, or outdated knowledge base areas causing escalations, with one-click markdown KB fix generation.
  - **User Reply & Info Gaps (`UserInfoGap`)**: Tracks how customers respond to assistant follow-up questions (`unresponsive`, `partial_reply`, `refused_or_unable`, `unclear_reply`, `off_topic`).
- **Subgraph Neighborhood Explorer**: Interactive SVG force-directed graph canvas with non-passive wheel zoom, drag/pan, entity-type filter pills (`Request`, `Issue`, `Feature`, `KnowledgeGap`, `UserInfoGap`, `Resolution`, `Feedback`, `Customer`), edge label toggle, full-screen pop-out studio, and bounded node attribute inspector.
- **Admin Intelligence Analyst**: Multi-turn natural-language Q&A backed by SQL metrics, RelateDB GraphRAG (`graphrag_search_and_expand`), 10 deterministic Cypher primitives, read-only Cypher fallback, cited clickable requests, and tool execution traces.

---

## Support Intelligence Graph (RelateDB & GraphRAG)

1. **Trigger & Extraction (`api/services/intelligence_extractor.py`)**:
   - Whenever a request reaches `completed` or `escalated` in `chat_service.py` (or during startup backfill / `/admin/intelligence` Sync & Rebuild), `project_request_to_graph()` retrieves existing canonical slugs from RelateDB (`hybrid_candidates`) and extracts a Schema v1.1 subgraph via LLM (with deterministic fallback).
   - PII (emails, Bearer tokens, raw user IDs) is scrubbed and anonymized (`cust_<sha256[:12]>`).
   - Raw `{nodes, edges}` JSON and RAG links are persisted in PostgreSQL (`public.support_intelligence_subgraphs`) so the `.rl` file can be rebuilt automatically if missing.
2. **Thread-Safe Per-Tenant Storage & Cross-Linking (`api/services/graph_engine.py`)**:
   - `TenantRelateActorPool` spins up one `CompanyRelateActor` thread per `company_id`, owning `<SUPPORT_INTELLIGENCE_DIR>/<company_id>.rl` exclusively via `Queue` + `Future`.
   - `_ingest_subgraph_and_crosslink()` computes 3072-d Azure OpenAI embeddings for new nodes, merges nodes/edges into RelateDB, and runs vector similarity queries to create cross-conversation edges (`RELATED_TO`, `SIMILAR_REQUEST`, `FOLLOWS_CUSTOMER_HISTORY`).
3. **Hybrid Retrieval (`api/services/cypher_primitives.py`, `api/services/intelligence_chat_service.py`)**:
   - Combines exact PostgreSQL support metrics (`get_support_metrics`), RelateDB vector + full-text RRF search with 1-hop neighborhood expansion (`graphrag_search_and_expand`), deterministic Cypher primitives (`run_cypher_primitive`), and guarded read-only Cypher (`run_custom_read_only_cypher`).

---

## Knowledge Base & Ingestion Pipeline

```mermaid
flowchart LR
    A[Source PDF] --> B[PyMuPDF4LLM Extraction]
    B --> C[Markdown & Section Detection]
    C --> D[Hierarchy-Aware Chunking]
    D --> E[Metadata Tagging company_id]
    E --> F[Azure AI Embeddings]
    F --> G[Azure AI Search Shared Index]
```

1. **Extraction**: `pymupdf4llm` extracts PDF content while preserving markdown heading hierarchies (`#`, `##`, `###`), page boundaries, and tables.
2. **Structure-Aware Chunking**: Chunks preserve section context and remove repeated header/footer boilerplate.
3. **Metadata Enrichment**: Each chunk is tagged with:
   - `chunk_id`, `document_id`, `document_title`, `version`, `effective_date`, `is_active`
   - `company_id` (mandatory for tenant isolation)
   - `section_path`, `page_numbers`, `content`
4. **Vector Embedding**: Embeddings are generated using Azure OpenAI `text-embedding-3-large` (3,072 dimensions).
5. **Azure AI Search Upsert**: Uploaded to the shared index with both text and vector fields configured for semantic hybrid search.

---

## Evidence Assessment & Grounded Generation

Relay avoids passing raw search results directly to the response generator. Instead, the **Solution Curator** constructs a structured **Evidence Sheet**:

- **Relevance**: Evaluates whether retrieved content directly pertains to the customer's problem.
- **Applicability**: Verifies whether policies apply to the customer's specific circumstances (e.g., distinguishing international vs. domestic shipping rules).
- **Validation**: Checks that evidence originates from an active document version.
- **Knowledge Gaps**: Identifies information that cannot be resolved from documentation alone and requires operational verification.
- **Response Separation**: The **Solution Builder** strictly segregates:
  1. *Official Company Procedures* (supported by eligible evidence).
  2. *General Troubleshooting Suggestions* (clearly labeled as general technical advice).
  3. *Next Steps & Human Support Options*.

---

## Reliability, Idempotency & Error Handling

- **Stale Processing Request Reaper**: A background cleaner (`reap_stale_processing_requests()`) automatically detects requests stuck in `processing` due to server disconnects or crashes (older than 5 minutes) and transitions them to `failed`, freeing the conversation for new user turns.
- **Idempotency & Retry Deduplication**: Endpoints accept an `idempotency_key`. Retried requests return cached assistant outputs without re-running the LangGraph workflow.
- **SSE Disconnect Safety**: When a user closes their browser during Server-Sent Events (SSE) streaming, Python catches `GeneratorExit`, checks the LangGraph checkpoint, and finalizes the request state gracefully.
- **Rate Limiting Middleware**: In-memory sliding window limiter protecting endpoints against flood traffic (configured at 120 requests/minute per client).
- **CORS & Preflight Handling**: Configured with dynamic regex origin matching and OPTIONS preflight bypass to ensure seamless local frontend and production dashboard connectivity.

---

## Deterministic Non-LLM Evaluations

Relay includes comprehensive, automated evaluation suites that run without consuming external LLM judge tokens:

### 1. RAG Retrieval Evaluation (`evaluation/evaluate_rag.py`)
- **Precision@K & Recall@K**: Evaluates target section retrieval accuracy across benchmark test cases.
- **Mean Reciprocal Rank (MRR)**: Measures ranking quality of first relevant chunks.
- **Fact Coverage**: Verifies presence of mandatory policy facts.
- **Hallucination Detection**: Checks for unauthorized numerical claims or contradictory statements.

```bash
python evaluation/evaluate_rag.py
```

### 2. Agent Workflow Evaluation (`evaluation/evaluate_agent.py`)
- **Intent Classification Accuracy**: Evaluates classification against edge-case customer queries.
- **Routing Decision Verification**: Tests `NEW_REQUEST`, `CONTINUE_REQUEST`, and `CLARIFY_ROUTING` branches.
- **Policy Compliance**: Verifies that agents do not fabricate live operational actions (such as claiming to have refunded a credit card).
- **Escalation Email Validation**: Inspects escalation brief structure and verifies customer credentials are safe.

```bash
python evaluation/evaluate_agent.py
```

---

## Technology Stack

| Layer | Component | Technologies |
|---|---|---|
| **Frontend** | Framework & UI | TanStack Start, React 19, TypeScript, Tailwind CSS, Lucide Icons |
| **Frontend** | Markdown & Graph Studio | `react-markdown`, `remark-gfm`, Custom SVG Force-Directed Graph Canvas |
| **Backend** | REST API & Streaming | FastAPI, Uvicorn, Starlette, Server-Sent Events (SSE) |
| **Orchestration** | Agent Workflow | LangGraph, LangChain Core, Pydantic v2 |
| **Graph & GraphRAG** | Support Intelligence Graph | RelateDB (`relate-db`), 3072-d Vector + Full-Text RRF, Parameterized Cypher |
| **Models & AI** | Primary LLM & Embeddings | Azure OpenAI / OpenAI (`gpt-5-mini-1`, `text-embedding-3-large`) |
| **Search & RAG** | Vector & Hybrid Retrieval | Azure AI Search (Semantic Hybrid ranking, metadata filtering) |
| **Document Processing** | PDF Parsing & Chunking | PyMuPDF (`pymupdf4llm`), LangChain Text Splitters |
| **Database & Auth** | State & Storage | Supabase PostgreSQL, Supabase Storage, psycopg3 |
| **Communications** | Handoff Dispatch | Resend API / Gmail API |
| **Testing** | Verification Suites | Python `unittest`, Vitest (Frontend unit tests) |

---

## Configuration & Environment Variables

Relay uses clean environment variable templates. Copy the example templates to create your local configurations.

### 1. Backend Configuration (`.env`)

Copy `.env.example` in the repository root to `.env`:

```bash
cp .env.example .env
```

| Variable | Description |
|---|---|
| `DATABASE_URL` | PostgreSQL connection string (Supabase pooled or direct URL) |
| `SUPABASE_URL` | Supabase project URL (e.g. `https://your-project.supabase.co`) |
| `SUPABASE_ANON_KEY` | Supabase anonymous / public key |
| `SUPABASE_SERVICE_ROLE_KEY` | Supabase service-role key (used server-side for signed Storage URLs) |
| `AZURE_SEARCH_ENDPOINT` | Azure AI Search service URL (e.g. `https://your-search.search.windows.net`) |
| `AZURE_SEARCH_ADMIN_KEY` | Azure AI Search admin API key |
| `AZURE_SEARCH_INDEX` | Azure AI Search index name (default: `crackers-customer-support-v2`) |
| `AZURE_OPENAI_ENDPOINT` | Azure AI Inference / Models endpoint |
| `AZURE_OPENAI_BASE_URL` | Azure OpenAI v1 base URL |
| `AZURE_PROJECT_ENDPOINT` | Azure AI Studio project endpoint |
| `EMBEDDING_DEPLOYMENT` | Embedding deployment name (`text-embedding-3-large`) |
| `EMBEDDING_KEY` | Embedding service API key |
| `LLM_MODEL` | Primary LLM model deployment name (`gpt-5-mini-1`) |
| `RESEND_API_KEY` | Resend API key for escalation email dispatch |
| `BILLING_SUPPORT_EMAIL` | Fallback billing team escalation email address |
| `TECHNICAL_SUPPORT_EMAIL`| Fallback technical support team escalation email address |
| `SUPPORT_INTELLIGENCE_ENABLED` | Enable/disable the RelateDB Support Intelligence Graph (`true`) |
| `SUPPORT_INTELLIGENCE_AUTO_BACKFILL` | Automatically backfill terminal requests at startup (`true`) |
| `SUPPORT_INTELLIGENCE_DIR` | Directory containing per-company `.rl` RelateDB files (`./data/support_graphs`) |

### 2. Frontend Configuration (`frontend/.env.local`)

Copy `frontend/.env.example` to `frontend/.env.local`:

```bash
cd frontend
cp .env.example .env.local
```

| Variable | Description |
|---|---|
| `VITE_SUPPORT_API_URL` | URL of the running FastAPI backend (e.g. `http://127.0.0.1:8081`) |
| `VITE_CUSTOMER_SUPABASE_URL` | Public Supabase project URL for customer authentication |
| `VITE_CUSTOMER_SUPABASE_ANON_KEY` | Public Supabase anonymous key |
| `FRONTEND_PORT` | Local frontend dev server port (default: `3000` or `8082`) |

---

## Installation & Local Execution

### Prerequisites
- Python 3.11+
- Node.js 18+ and npm
- Active Supabase project (PostgreSQL + Storage)
- Active Azure AI Search service and Azure OpenAI deployment

### 1. Backend Setup

```bash
# 1. Clone repository
git clone <YOUR_REPOSITORY_URL>
cd customer_support

# 2. Create and activate Python virtual environment
python -m venv .venv
# Windows PowerShell:
.venv\Scripts\Activate.ps1
# macOS / Linux:
source .venv/bin/activate

# 3. Install Python dependencies
pip install -r requirements.txt

# 4. Configure environment
cp .env.example .env
# Edit .env with your credentials

# 5. Start FastAPI server (Port 8081)
uvicorn customer_support.api.main:app --host 127.0.0.1 --port 8081 --reload
```

### 2. Frontend Setup

```bash
# 1. Navigate to frontend directory
cd frontend

# 2. Install Node dependencies
npm install

# 3. Configure environment
cp .env.example .env.local
# Edit .env.local with your backend API URL and Supabase credentials

# 4. Start frontend development server
npm run dev
```

The application is accessible at:
- **Customer Support Portal**: `http://localhost:3000/` (or port indicated by Vite)
- **Administrative Console**: `http://localhost:3000/admin`
- **Support Intelligence Studio**: `http://localhost:3000/admin/intelligence`
- **FastAPI Interactive Docs**: `http://127.0.0.1:8081/docs`

---

## Running Automated Tests

### Support Intelligence & RelateDB Tests (Offline / Zero External Keys)

```powershell
$env:PYTHONPATH=".."; python -m unittest test_support_intelligence.py
```

### Backend Unit & Integration Tests

```powershell
$env:PYTHONPATH=".."; python -m unittest test_admin_services.py test_agent_evaluation.py test_e2e_scenarios.py test_support_intelligence.py
```

### Frontend Vitest Suite

```bash
cd frontend
npm test -- --run
```

---

## Security & Open-Source Readiness

- **Zero Hardcoded Secrets**: All credentials, database connection strings, Azure keys, and API tokens are managed strictly via environment variables.
- **Gitignore Hardening**: Both root and frontend `.gitignore` files exclude all `.env*` files (while preserving `.env.example`), virtual environments, build artifacts, and sensitive token files.
- **Storage Protection**: Screenshots and customer files uploaded to Supabase Storage are accessed through expiring signed URLs generated server-side.
- **Data Privacy & Tenant Boundary**: Metadata filtering (`company_id`) enforces strict segregation between tenant organizations at the vector search, RelateDB graph file, and database query levels.

---

## License & Contributing

Contributions are welcome! Please ensure that:
1. All changes maintain strict tenant boundaries and agent responsibility separation.
