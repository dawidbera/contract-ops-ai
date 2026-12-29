import { create } from "zustand";
import { ProgressEvent, RagCitation } from "@/lib/api";

export interface WorkflowStreamState {
  connected: boolean;
  currentStep: string;
  currentStatus: string;
  events: ProgressEvent[];
  ragAnswer: string;
  ragCitations: RagCitation[];
  ragStreaming: boolean;
  setConnected: (connected: boolean) => void;
  pushEvent: (event: ProgressEvent) => void;
  resetRag: () => void;
  appendRagToken: (delta: string) => void;
  addRagCitation: (citation: RagCitation) => void;
  setRagStreaming: (streaming: boolean) => void;
  clearEvents: () => void;
}

/**
 * Zustand store holding real-time WebSocket workflow step events and SSE RAG output.
 */
export const useWorkflowStreamStore = create<WorkflowStreamState>((set) => ({
  connected: false,
  currentStep: "idle",
  currentStatus: "IDLE",
  events: [],
  ragAnswer: "",
  ragCitations: [],
  ragStreaming: false,

  setConnected: (connected) => set({ connected }),

  pushEvent: (event) =>
    set((state) => ({
      currentStep: event.step ?? state.currentStep,
      currentStatus: event.status ?? state.currentStatus,
      events: [event, ...state.events].slice(0, 50),
    })),

  resetRag: () => set({ ragAnswer: "", ragCitations: [], ragStreaming: true }),

  appendRagToken: (delta) => set((state) => ({ ragAnswer: state.ragAnswer + delta })),

  addRagCitation: (citation) =>
    set((state) => ({ ragCitations: [...state.ragCitations, citation] })),

  setRagStreaming: (ragStreaming) => set({ ragStreaming }),

  clearEvents: () => set({ events: [], currentStep: "idle", currentStatus: "IDLE" }),
}));
