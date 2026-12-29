export interface Matter {
  id: string;
  tenant_id: string;
  title: string;
  client_name: string;
  status: string;
  created_at: string;
}

export interface DocumentDetail {
  id: string;
  tenant_id: string;
  matter_id: string;
  filename: string;
  content_type: string;
  blob_uri: string;
  sha256: string;
  status: string;
  page_count: number;
  clause_count: number;
  created_at: string;
}

export interface RedlineItem {
  redline_id: string;
  clause_id: string;
  clause_ref: string;
  severity: "HIGH" | "MEDIUM" | "LOW";
  risk_category: string;
  original_text: string;
  proposed_text: string;
  rationale: string;
  status: "PROPOSED" | "APPROVED" | "REJECTED";
}

export interface WorkflowJobDetail {
  job_id: string;
  tenant_id: string;
  matter_id: string;
  document_id: string;
  workflow_type: string;
  status: string;
  current_step: string;
  thread_id: string;
  tokens_used: number;
  estimated_cost_usd: string;
  error_message?: string | null;
  redlines: RedlineItem[];
  created_at: string;
  updated_at: string;
}

export interface RagCitation {
  chunk_id: string;
  document_id: string;
  clause_ref: string;
  page_number: number;
  excerpt: string;
  score: number;
}

export interface ProgressEvent {
  event: string;
  tenant_id: string;
  matter_id: string;
  job_id?: string | null;
  document_id?: string | null;
  step?: string;
  status?: string;
  payload?: Record<string, unknown>;
  timestamp?: string;
}

const API_BASE = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";
const WS_BASE = process.env.NEXT_PUBLIC_WS_URL ?? "ws://localhost:8000";

/**
 * Build standard multi-tenant headers for REST API requests.
 *
 * @param tenantId - Active tenant UUID.
 * @param token - Optional bearer JWT.
 * @returns Headers dictionary.
 */
function buildHeaders(tenantId: string, token?: string | null): Record<string, string> {
  const headers: Record<string, string> = { "X-Tenant-ID": tenantId };
  if (token) {
    headers.Authorization = `Bearer ${token}`;
  }
  return headers;
}

/**
 * Parse RFC 7807 Problem Details or fallback error messages from failed responses.
 *
 * @param response - Fetch response with non-2xx status.
 */
async function throwApiError(response: Response): Promise<never> {
  let detail = `Request failed (${response.status})`;
  try {
    const body = (await response.json()) as { detail?: string; title?: string };
    detail = body.detail ?? body.title ?? detail;
  } catch {
    // Non-JSON error body; keep status summary.
  }
  throw new Error(detail);
}

/**
 * Fetch all matters owned by the active tenant.
 */
export async function fetchMatters(tenantId: string, token?: string | null): Promise<Matter[]> {
  const res = await fetch(`${API_BASE}/api/v1/matters`, {
    headers: buildHeaders(tenantId, token),
  });
  if (!res.ok) await throwApiError(res);
  const data = (await res.json()) as { items: Matter[] };
  return data.items;
}

/**
 * Create a new legal matter for the active tenant.
 */
export async function createMatter(
  tenantId: string,
  payload: { title: string; client_name: string },
  token?: string | null,
): Promise<Matter> {
  const res = await fetch(`${API_BASE}/api/v1/matters`, {
    method: "POST",
    headers: { ...buildHeaders(tenantId, token), "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) await throwApiError(res);
  return (await res.json()) as Matter;
}

/**
 * Fetch a single matter record by ID.
 */
export async function fetchMatter(
  tenantId: string,
  matterId: string,
  token?: string | null,
): Promise<Matter> {
  const res = await fetch(`${API_BASE}/api/v1/matters/${matterId}`, {
    headers: buildHeaders(tenantId, token),
  });
  if (!res.ok) await throwApiError(res);
  return (await res.json()) as Matter;
}

/**
 * List documents inside a legal matter.
 */
export async function fetchMatterDocuments(
  tenantId: string,
  matterId: string,
  token?: string | null,
): Promise<DocumentDetail[]> {
  const res = await fetch(`${API_BASE}/api/v1/matters/${matterId}/documents`, {
    headers: buildHeaders(tenantId, token),
  });
  if (!res.ok) await throwApiError(res);
  const data = (await res.json()) as { items: DocumentDetail[] };
  return data.items;
}

/**
 * Upload a contract file (`PDF`, `DOCX`, `TXT`, `MD`) to a matter for async ingestion.
 */
export async function uploadMatterDocument(
  tenantId: string,
  matterId: string,
  file: File,
  token?: string | null,
): Promise<{ document_id: string; status: string; task_id: string }> {
  const form = new FormData();
  form.append("file", file);
  const res = await fetch(`${API_BASE}/api/v1/matters/${matterId}/documents`, {
    method: "POST",
    headers: buildHeaders(tenantId, token),
    body: form,
  });
  if (!res.ok) await throwApiError(res);
  return (await res.json()) as { document_id: string; status: string; task_id: string };
}

/**
 * List all LangGraph workflow jobs for a matter.
 */
export async function fetchMatterWorkflows(
  tenantId: string,
  matterId: string,
  token?: string | null,
): Promise<WorkflowJobDetail[]> {
  const res = await fetch(`${API_BASE}/api/v1/matters/${matterId}/workflows`, {
    headers: buildHeaders(tenantId, token),
  });
  if (!res.ok) await throwApiError(res);
  return (await res.json()) as WorkflowJobDetail[];
}

/**
 * Trigger an agentic LangGraph legal workflow for a document.
 */
export async function startDocumentWorkflow(
  tenantId: string,
  documentId: string,
  workflowType: string,
  token?: string | null,
): Promise<{ job_id: string; status: string; thread_id: string; task_id: string }> {
  const res = await fetch(`${API_BASE}/api/v1/documents/${documentId}/workflows`, {
    method: "POST",
    headers: { ...buildHeaders(tenantId, token), "Content-Type": "application/json" },
    body: JSON.stringify({ workflow_type: workflowType }),
  });
  if (!res.ok) await throwApiError(res);
  return (await res.json()) as {
    job_id: string;
    status: string;
    thread_id: string;
    task_id: string;
  };
}

/**
 * Submit a human-in-the-loop approval or rejection decision to resume an interrupted workflow.
 */
export async function submitWorkflowApproval(
  tenantId: string,
  jobId: string,
  payload: { decision: "approve" | "reject"; selected_redline_ids: string[]; comment?: string },
  token?: string | null,
): Promise<{ job_id: string; status: string; task_id: string }> {
  const res = await fetch(`${API_BASE}/api/v1/workflows/${jobId}/approve`, {
    method: "POST",
    headers: { ...buildHeaders(tenantId, token), "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) await throwApiError(res);
  return (await res.json()) as { job_id: string; status: string; task_id: string };
}

/**
 * Open a WebSocket connection for real-time matter progress events.
 */
export function connectMatterWebSocket(
  tenantId: string,
  matterId: string,
  onEvent: (evt: ProgressEvent) => void,
  token?: string | null,
): WebSocket {
  const authQuery = token
    ? `token=${encodeURIComponent(token)}`
    : `tenant_id=${encodeURIComponent(tenantId)}`;
  const ws = new WebSocket(`${WS_BASE}/ws/matters/${matterId}?${authQuery}`);
  ws.onmessage = (msg) => {
    try {
      const parsed = JSON.parse(String(msg.data)) as ProgressEvent;
      onEvent(parsed);
    } catch {
      // Ignore malformed frames.
    }
  };
  return ws;
}

/**
 * Stream hybrid RAG citations and answer tokens over Server-Sent Events (SSE).
 */
export async function streamMatterRagQuery(
  tenantId: string,
  matterId: string,
  query: string,
  callbacks: {
    onCitation: (citation: RagCitation) => void;
    onToken: (delta: string) => void;
    onDone: (summary: { citation_count: number; tokens_used: number }) => void;
  },
  token?: string | null,
): Promise<void> {
  const res = await fetch(`${API_BASE}/api/v1/matters/${matterId}/query`, {
    method: "POST",
    headers: { ...buildHeaders(tenantId, token), "Content-Type": "application/json" },
    body: JSON.stringify({ query, top_k: 5, stream: true }),
  });
  if (!res.ok) await throwApiError(res);
  if (!res.body) throw new Error("Streaming response body is empty.");

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const frames = buffer.split("\n\n");
    // Keep any incomplete trailing SSE frame until the next stream chunk arrives.
    buffer = frames.pop() ?? "";

    for (const frame of frames) {
      const lines = frame.split("\n");
      let eventType = "message";
      let dataRaw = "";
      for (const line of lines) {
        if (line.startsWith("event: ")) eventType = line.slice(7).trim();
        if (line.startsWith("data: ")) dataRaw += line.slice(6);
      }
      if (!dataRaw) continue;
      const parsed = JSON.parse(dataRaw) as Record<string, unknown>;
      if (eventType === "citation") {
        callbacks.onCitation(parsed as unknown as RagCitation);
      } else if (eventType === "token") {
        callbacks.onToken(String(parsed.delta ?? ""));
      } else if (eventType === "done") {
        callbacks.onDone({
          citation_count: Number(parsed.citation_count ?? 0),
          tokens_used: Number(parsed.tokens_used ?? 0),
        });
      }
    }
  }
}
