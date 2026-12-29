"use client";

import { CheckCircle2, Clock, Radio } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { ProgressEvent } from "@/lib/api";

const PIPELINE_STEPS = [
  { id: "load_context", label: "Load Context" },
  { id: "anonymize_pii", label: "Anonymize PII" },
  { id: "retrieve_precedents", label: "Retrieve Precedents" },
  { id: "analyze_and_draft", label: "Analyze & Draft" },
  { id: "human_approval_gate", label: "Approval Gate" },
  { id: "completed", label: "Export Final" },
];

export interface WorkflowProgressBarProps {
  connected: boolean;
  currentStep: string;
  currentStatus: string;
  events: ProgressEvent[];
}

/**
 * Real-time Celery + LangGraph pipeline progress tracker fed by WebSocket events.
 */
export function WorkflowProgressBar({
  connected,
  currentStep,
  currentStatus,
  events,
}: WorkflowProgressBarProps): React.ReactElement {
  const activeIdx = PIPELINE_STEPS.findIndex((s) => s.id === currentStep);

  return (
    <Card>
      <CardHeader className="flex flex-row items-center justify-between space-y-0">
        <CardTitle className="flex items-center gap-2">
          <Radio className={connected ? "h-4 w-4 text-emerald-600" : "h-4 w-4 text-slate-400"} />
          Live Execution Stream
        </CardTitle>
        <Badge variant={connected ? "success" : "muted"}>
          {connected ? `WS Connected · ${currentStatus}` : "Disconnected"}
        </Badge>
      </CardHeader>
      <CardContent className="space-y-4">
        <div className="grid grid-cols-2 gap-2 sm:grid-cols-6">
          {PIPELINE_STEPS.map((step, idx) => {
            const isDone = activeIdx > idx || currentStatus === "COMPLETED";
            const isCurrent = activeIdx === idx && currentStatus !== "COMPLETED";
            return (
              <div
                key={step.id}
                className={`flex items-center gap-1.5 rounded-md border px-2.5 py-2 text-xs font-medium ${
                  isDone
                    ? "border-emerald-200 bg-emerald-50 text-emerald-800"
                    : isCurrent
                      ? "border-primary/40 bg-primary/10 text-primary"
                      : "border-border bg-muted/50 text-muted-foreground"
                }`}
              >
                {isDone ? (
                  <CheckCircle2 className="h-3.5 w-3.5 shrink-0" />
                ) : (
                  <Clock className="h-3.5 w-3.5 shrink-0" />
                )}
                <span className="truncate">{step.label}</span>
              </div>
            );
          })}
        </div>

        {events.length > 0 && (
          <div className="max-h-28 space-y-1 overflow-y-auto rounded-md border border-border bg-muted/40 p-2 text-xs">
            {events.slice(0, 6).map((evt, idx) => (
              <div key={`${evt.event}-${idx}`} className="flex items-center justify-between gap-2">
                <span className="font-mono text-foreground">{evt.event}</span>
                <span className="text-muted-foreground">
                  {evt.step ? `${evt.step} · ` : ""}
                  {evt.status ?? ""}
                </span>
              </div>
            ))}
          </div>
        )}
      </CardContent>
    </Card>
  );
}
