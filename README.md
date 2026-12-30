# ContractOps AI — Multi-Tenant Agentic Legal Workflow & Document Execution Platform

ContractOps AI is a multi-tenant, AI-native legal workflow execution platform combining FastAPI, Celery + RabbitMQ + Redis, PostgreSQL (`pgvector`), MongoDB, Azure Blob Storage (`Azurite`), LangChain + LangGraph (with PostgreSQL checkpointing and human-in-the-loop interrupts), reversible PII anonymization, Next.js + TypeScript + `shadcn/ui` + Zustand, OpenTelemetry/Prometheus observability, and an Azure Terraform (`azurerm`) blueprint — runnable **100% locally at zero cloud cost**.

![ContractOps AI Demo](docs/assets/demo.gif)

---

## System Architecture

```mermaid
flowchart TB
    subgraph Client["Frontend (Next.js App Router)"]
        UI["Next.js + React + TypeScript + shadcn/ui"]
        Store["Zustand Workspace Store"]
        UI <--> Store
    end

    subgraph Edge["API & Real-Time Layer (FastAPI)"]
        API["FastAPI REST + SSE Router"]
        WSHub["FastAPI WebSocket Manager"]
        Auth["Tenant JWT & RBAC Guard"]
        API --> Auth
        WSHub --> Auth
    end

    subgraph Async["Distributed Background Execution"]
        RMQ["RabbitMQ Broker (ingestion / llm_workflows / dlq)"]
        Worker["Celery Workers"]
        Redis["Redis (Result Backend, Locks, PII Vault, Pub/Sub)"]
        RMQ --> Worker
        Worker --> Redis
        Redis -->|Pub/Sub Progress| WSHub
    end

    subgraph AI["Agentic AI & Privacy Layer"]
        LG["LangGraph StateGraph + PostgresSaver"]
        LC["LangChain Structured Outputs & Hybrid RRF"]
        PII["Reversible PII Anonymizer"]
        LLM["LLM Router (Anthropic / OpenAI / Azure OpenAI / Mock)"]
        Worker --> LG
        LG --> PII
        LG --> LC
        LC --> LLM
    end

    subgraph Storage["Hybrid Persistence & Azure Storage"]
        PG[("PostgreSQL 16 + pgvector")]
        Mongo[("MongoDB 7 (Clause ASTs, Redlines, Traces)")]
        Blob[("Azure Blob Storage / Azurite")]
    end

    subgraph Obs["Observability"]
        OTel["OpenTelemetry + Prometheus (/metrics)"]
    end

    UI -->|REST & SSE| API
    UI <-->|WebSocket| WSHub
    API -->|Enqueue Tasks| RMQ
    API --> PG
    API --> Mongo
    API --> Blob
    Worker --> PG
    Worker --> Mongo
    Worker --> Blob
    Edge --> OTel
    Worker --> OTel
```

---

## Runtime Workflow & Human-in-the-Loop Sequence

```mermaid
sequenceDiagram
    participant U as Next.js + Zustand UI
    participant F as FastAPI API / WS
    participant R as RabbitMQ
    participant C as Celery Worker
    participant LG as LangGraph + PostgresSaver
    participant DB as Postgres / MongoDB
    participant RD as Redis Pub/Sub & Vault

    U->>F: Connect WS /ws/matters/{matter_id}
    U->>F: POST /api/v1/documents/{id}/workflows
    F->>DB: Insert workflow_jobs (PENDING)
    F->>R: Publish run_legal_workflow task
    F-->>U: 202 Accepted (job_id)

    R->>C: Deliver task
    C->>LG: Execute StateGraph
    LG->>DB: Read parsed clauses (MongoDB) + playbook (Postgres)
    LG->>RD: Anonymize PII & persist scoped token map
    LG->>DB: Retrieve precedents (pgvector) & save redlines (MongoDB)
    LG-->>C: Interrupt at human_approval_gate (AWAITING_APPROVAL)
    C->>RD: Publish status=AWAITING_APPROVAL
    RD-->>F: Forward event
    F-->>U: WS workflow.awaiting_approval

    U->>F: POST /api/v1/workflows/{job_id}/approve
    F->>R: Publish resume_legal_workflow task
    R->>C: Deliver resume task
    C->>LG: Command(resume=decision)
    LG->>DB: Deanonymize, export artifact to Blob, mark COMPLETED
    C->>RD: Publish status=COMPLETED
    F-->>U: WS workflow.completed
```

---

## Relational Data Model

```mermaid
erDiagram
    TENANTS ||--o{ USERS : employs
    TENANTS ||--o{ MATTERS : owns
    TENANTS ||--o{ PLAYBOOKS : defines
    MATTERS ||--o{ DOCUMENTS : contains
    MATTERS ||--o{ WORKFLOW_JOBS : tracks
    DOCUMENTS ||--o{ DOCUMENT_CHUNKS : splits_into
    DOCUMENTS ||--o{ WORKFLOW_JOBS : processes
    WORKFLOW_JOBS ||--o{ APPROVAL_DECISIONS : requires
    TENANTS ||--o{ AUDIT_LOGS : records

    TENANTS {
        uuid id PK
        string slug UK
        string name
        string plan_tier
        int monthly_token_limit
    }
    MATTERS {
        uuid id PK
        uuid tenant_id FK
        string title
        string client_name
        string status
    }
    DOCUMENTS {
        uuid id PK
        uuid tenant_id FK
        uuid matter_id FK
        string filename
        string blob_uri
        string sha256
        string status
        int page_count
    }
    DOCUMENT_CHUNKS {
        uuid id PK
        uuid tenant_id FK
        uuid matter_id FK
        uuid document_id FK
        int chunk_index
        int page_number
        string clause_ref
        text content
        vector embedding
    }
    WORKFLOW_JOBS {
        uuid id PK
        uuid tenant_id FK
        uuid matter_id FK
        uuid document_id FK
        string workflow_type
        string status
        string current_step
        string thread_id
        int tokens_used
        numeric estimated_cost_usd
    }
```

---

## API Contracts

| Method | Path | Purpose | Response |
|---|---|---|---|
| `GET` | `/health` | Liveness and downstream dependency readiness | `200 { status, dependencies }` |
| `GET` | `/metrics` | Prometheus metrics (`celery_task_duration`, `llm_tokens`, `pii_redactions`, `queue_depth`) | `200 text/plain` |
| `POST` | `/api/v1/auth/token` | Issue scoped local HS256 JWT | `200 { access_token, tenant_id, role }` |
| `POST` | `/api/v1/matters` | Create tenant-scoped legal matter | `201 MatterResponse` |
| `GET` | `/api/v1/matters` | List matters for authenticated tenant | `200 { items, total }` |
| `POST` | `/api/v1/matters/{matter_id}/documents` | Upload PDF/DOCX/TXT/MD to Blob + enqueue Celery ingestion | `202 { document_id, status, task_id }` |
| `GET` | `/api/v1/documents/{document_id}` | Document metadata and MongoDB clause count | `200 DocumentDetailResponse` |
| `POST` | `/api/v1/playbooks` | Create tenant contract review playbook | `201 PlaybookResponse` |
| `POST` | `/api/v1/documents/{document_id}/workflows` | Trigger LangGraph workflow on RabbitMQ | `202 { job_id, status, thread_id }` |
| `GET` | `/api/v1/workflows/{job_id}` | Workflow status, telemetry, and MongoDB redlines | `200 WorkflowDetailResponse` |
| `POST` | `/api/v1/workflows/{job_id}/approve` | Resume interrupted workflow from PostgresSaver checkpoint | `202 { job_id, status: "RESUMING" }` |
| `POST` | `/api/v1/matters/{matter_id}/query` | Hybrid `pgvector` + `tsvector` RRF search over SSE | `200 text/event-stream` (`citation`, `token`, `done`) |
| `WS` | `/ws/matters/{matter_id}` | Live Celery/LangGraph step progress via Redis Pub/Sub | JSON progress envelopes |

All `4xx`/`5xx` errors conform to RFC 7807 `application/problem+json` (`type`, `title`, `status`, `detail`, `trace_id`).

---

## Quickstart (Zero Cloud Cost)

1. Copy environment defaults (optional; all services default to zero-cost local settings):
   ```bash
   cp .env.example .env
   ```
2. Start the full stack (`postgres`, `mongodb`, `rabbitmq`, `redis`, `azurite`, `api`, `worker`, `web`):
   ```bash
   docker compose up -d --build
   ```
3. Open the workspace UI at `http://localhost:3000` or inspect the OpenAPI docs at `http://localhost:8000/docs`.

---

## Verification & Quality Gates

```bash
# Backend lint, strict typing, unit + integration + evaluation tests
cd backend
ruff check src tests
ruff format --check src tests
mypy --strict src
pytest -q

# Frontend lint, typecheck, Vitest suite, and Next.js production build
cd ../frontend
npm run lint
npx tsc --noEmit
npm test
npm run build

# Azure Terraform IaC validation
terraform -chdir=infra/terraform init -backend=false
terraform -chdir=infra/terraform validate
```
