"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { ChangeEvent, useEffect } from "react";
import { ArrowLeft, Play, Upload } from "lucide-react";
import { RagCitationDrawer } from "@/components/RagCitationDrawer";
import { RedlineReviewPanel } from "@/components/RedlineReviewPanel";
import { WorkflowProgressBar } from "@/components/WorkflowProgressBar";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { connectMatterWebSocket } from "@/lib/api";
import { useWorkflowStreamStore } from "@/store/useWorkflowStreamStore";
import { useWorkspaceStore } from "@/store/useWorkspaceStore";

/**
 * Matter execution workspace with document upload, live WS progress, redline review, and SSE RAG.
 */
export default function MatterWorkspacePage(): React.ReactElement {
  const params = useParams<{ id: string }>();
  const matterId = params.id;

  const {
    tenantId,
    token,
    activeMatter,
    documents,
    workflows,
    error,
    loadMatterWorkspace,
    uploadDocument,
    triggerWorkflow,
    approveWorkflow,
  } = useWorkspaceStore();

  const { connected, currentStep, currentStatus, events, setConnected, pushEvent, clearEvents } =
    useWorkflowStreamStore();

  useEffect(() => {
    if (!matterId) return;
    clearEvents();
    void loadMatterWorkspace(matterId);

    const ws = connectMatterWebSocket(
      tenantId,
      matterId,
      (evt) => {
        if (evt.event === "ws.connected") {
          setConnected(true);
          return;
        }
        pushEvent(evt);
        // Refresh full matter state only on milestone transitions to avoid redundant polling.
        if (
          evt.event === "document.ready" ||
          evt.event === "workflow.awaiting_approval" ||
          evt.event === "workflow.completed"
        ) {
          void loadMatterWorkspace(matterId);
        }
      },
      token,
    );

    ws.onclose = () => setConnected(false);
    return () => {
      ws.close();
      setConnected(false);
    };
  }, [matterId, tenantId, token, loadMatterWorkspace, setConnected, pushEvent, clearEvents]);

  const handleFileUpload = async (e: ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file || !matterId) return;
    await uploadDocument(matterId, file);
    e.target.value = "";
  };

  return (
    <main className="mx-auto max-w-6xl space-y-6 p-6">
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-border pb-4">
        <div className="space-y-1">
          <Link
            href="/"
            className="inline-flex items-center gap-1 text-xs font-medium text-primary hover:underline"
          >
            <ArrowLeft className="h-3.5 w-3.5" />
            All Matters
          </Link>
          <h1 className="text-xl font-bold">{activeMatter?.title ?? "Loading Matter..."}</h1>
          <p className="text-xs text-muted-foreground">
            Client: {activeMatter?.client_name ?? "—"} · Tenant: {tenantId.slice(0, 8)}
          </p>
        </div>

        <label className="inline-flex cursor-pointer items-center gap-2 rounded-md bg-primary px-4 py-2 text-sm font-medium text-primary-foreground hover:bg-primary/90">
          <Upload className="h-4 w-4" />
          Upload Contract (PDF / DOCX / TXT)
          <input
            type="file"
            accept=".pdf,.docx,.txt,.md"
            className="hidden"
            onChange={(e) => void handleFileUpload(e)}
          />
        </label>
      </div>

      {error && <p className="text-sm text-destructive">{error}</p>}

      <WorkflowProgressBar
        connected={connected}
        currentStep={currentStep}
        currentStatus={currentStatus}
        events={events}
      />

      <div className="grid gap-6 lg:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle>Documents ({documents.length})</CardTitle>
          </CardHeader>
          <CardContent className="space-y-3">
            {documents.length === 0 ? (
              <p className="text-sm text-muted-foreground">
                Upload a contract to parse clauses into MongoDB and index embeddings into pgvector.
              </p>
            ) : (
              documents.map((doc) => (
                <div
                  key={doc.id}
                  className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-border p-3"
                >
                  <div>
                    <p className="text-sm font-medium">{doc.filename}</p>
                    <p className="text-xs text-muted-foreground">
                      Pages: {doc.page_count} · Clauses: {doc.clause_count}
                    </p>
                  </div>
                  <div className="flex items-center gap-2">
                    <Badge variant={doc.status === "READY" ? "success" : "warning"}>
                      {doc.status}
                    </Badge>
                    <Button
                      size="sm"
                      variant="outline"
                      disabled={doc.status !== "READY"}
                      onClick={() => void triggerWorkflow(matterId, doc.id, "playbook_review")}
                    >
                      <Play className="mr-1 h-3 w-3" />
                      Run Playbook
                    </Button>
                  </div>
                </div>
              ))
            )}
          </CardContent>
        </Card>

        <RagCitationDrawer tenantId={tenantId} matterId={matterId} token={token} />
      </div>

      <section className="space-y-4">
        <h2 className="text-base font-semibold">Agentic Workflows &amp; Redline Approvals</h2>
        {workflows.length === 0 ? (
          <Card>
            <CardContent className="py-6 text-sm text-muted-foreground">
              Trigger a playbook review on a READY document to inspect drafted redlines and approve
              changes.
            </CardContent>
          </Card>
        ) : (
          workflows.map((wf) => (
            <RedlineReviewPanel
              key={wf.job_id}
              workflow={wf}
              onDecision={(jobId, decision, selectedIds, comment) =>
                approveWorkflow(matterId, jobId, decision, selectedIds, comment)
              }
            />
          ))
        )}
      </section>
    </main>
  );
}
