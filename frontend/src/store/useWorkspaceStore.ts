import { create } from "zustand";
import {
  createMatter,
  DocumentDetail,
  fetchMatter,
  fetchMatterDocuments,
  fetchMatters,
  fetchMatterWorkflows,
  Matter,
  startDocumentWorkflow,
  submitWorkflowApproval,
  uploadMatterDocument,
  WorkflowJobDetail,
} from "@/lib/api";

export const DEFAULT_TENANT_ID = "00000000-0000-0000-0000-000000000001";

export interface WorkspaceState {
  tenantId: string;
  token: string | null;
  matters: Matter[];
  activeMatter: Matter | null;
  documents: DocumentDetail[];
  workflows: WorkflowJobDetail[];
  loading: boolean;
  error: string | null;
  setTenantId: (tenantId: string) => void;
  setToken: (token: string | null) => void;
  loadMatters: () => Promise<void>;
  addMatter: (title: string, clientName: string) => Promise<Matter>;
  loadMatterWorkspace: (matterId: string) => Promise<void>;
  uploadDocument: (matterId: string, file: File) => Promise<void>;
  triggerWorkflow: (matterId: string, documentId: string, workflowType: string) => Promise<void>;
  approveWorkflow: (
    matterId: string,
    jobId: string,
    decision: "approve" | "reject",
    selectedRedlineIds: string[],
    comment?: string,
  ) => Promise<void>;
}

/**
 * Zustand store managing tenant context, matters, uploaded documents, and workflows.
 */
export const useWorkspaceStore = create<WorkspaceState>((set, get) => ({
  tenantId: DEFAULT_TENANT_ID,
  token: null,
  matters: [],
  activeMatter: null,
  documents: [],
  workflows: [],
  loading: false,
  error: null,

  setTenantId: (tenantId) => set({ tenantId, matters: [], activeMatter: null }),
  setToken: (token) => set({ token }),

  loadMatters: async () => {
    const { tenantId, token } = get();
    set({ loading: true, error: null });
    try {
      const matters = await fetchMatters(tenantId, token);
      set({ matters, loading: false });
    } catch (err) {
      set({ error: err instanceof Error ? err.message : "Failed to load matters", loading: false });
    }
  },

  addMatter: async (title, clientName) => {
    const { tenantId, token, matters } = get();
    set({ loading: true, error: null });
    try {
      const created = await createMatter(tenantId, { title, client_name: clientName }, token);
      set({ matters: [created, ...matters], loading: false });
      return created;
    } catch (err) {
      set({ error: err instanceof Error ? err.message : "Failed to create matter", loading: false });
      throw err;
    }
  },

  loadMatterWorkspace: async (matterId) => {
    const { tenantId, token } = get();
    set({ loading: true, error: null });
    try {
      const [activeMatter, documents, workflows] = await Promise.all([
        fetchMatter(tenantId, matterId, token),
        fetchMatterDocuments(tenantId, matterId, token),
        fetchMatterWorkflows(tenantId, matterId, token),
      ]);
      set({ activeMatter, documents, workflows, loading: false });
    } catch (err) {
      set({
        error: err instanceof Error ? err.message : "Failed to load matter workspace",
        loading: false,
      });
    }
  },

  uploadDocument: async (matterId, file) => {
    const { tenantId, token } = get();
    set({ loading: true, error: null });
    try {
      await uploadMatterDocument(tenantId, matterId, file, token);
      const documents = await fetchMatterDocuments(tenantId, matterId, token);
      set({ documents, loading: false });
    } catch (err) {
      set({ error: err instanceof Error ? err.message : "Upload failed", loading: false });
    }
  },

  triggerWorkflow: async (matterId, documentId, workflowType) => {
    const { tenantId, token } = get();
    set({ loading: true, error: null });
    try {
      await startDocumentWorkflow(tenantId, documentId, workflowType, token);
      const workflows = await fetchMatterWorkflows(tenantId, matterId, token);
      set({ workflows, loading: false });
    } catch (err) {
      set({ error: err instanceof Error ? err.message : "Workflow start failed", loading: false });
    }
  },

  approveWorkflow: async (matterId, jobId, decision, selectedRedlineIds, comment) => {
    const { tenantId, token } = get();
    set({ loading: true, error: null });
    try {
      await submitWorkflowApproval(
        tenantId,
        jobId,
        { decision, selected_redline_ids: selectedRedlineIds, comment },
        token,
      );
      const workflows = await fetchMatterWorkflows(tenantId, matterId, token);
      set({ workflows, loading: false });
    } catch (err) {
      set({ error: err instanceof Error ? err.message : "Approval failed", loading: false });
    }
  },
}));
