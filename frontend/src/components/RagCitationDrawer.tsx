"use client";

import { FormEvent, useState } from "react";
import { BookOpen, Send } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { streamMatterRagQuery } from "@/lib/api";
import { useWorkflowStreamStore } from "@/store/useWorkflowStreamStore";

export interface RagCitationDrawerProps {
  tenantId: string;
  matterId: string;
  token?: string | null;
}

/**
 * Matter Q&A drawer streaming grounded hybrid RAG citations and tokens over SSE.
 */
export function RagCitationDrawer({
  tenantId,
  matterId,
  token,
}: RagCitationDrawerProps): React.ReactElement {
  const [question, setQuestion] = useState("");
  const [error, setError] = useState<string | null>(null);
  const {
    ragAnswer,
    ragCitations,
    ragStreaming,
    resetRag,
    addRagCitation,
    appendRagToken,
    setRagStreaming,
  } = useWorkflowStreamStore();

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    if (!question.trim() || ragStreaming) return;
    setError(null);
    resetRag();
    try {
      await streamMatterRagQuery(
        tenantId,
        matterId,
        question.trim(),
        {
          onCitation: addRagCitation,
          onToken: appendRagToken,
          onDone: () => setRagStreaming(false),
        },
        token,
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : "Query failed");
      setRagStreaming(false);
    }
  };

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <BookOpen className="h-4 w-4 text-primary" />
          Grounded Contract Q&amp;A (Hybrid RAG SSE)
        </CardTitle>
      </CardHeader>
      <CardContent className="space-y-4">
        <form onSubmit={(e) => void handleSubmit(e)} className="flex gap-2">
          <Input
            placeholder="Ask a question (e.g. What is the limitation of liability cap?)"
            value={question}
            onChange={(e) => setQuestion(e.target.value)}
          />
          <Button type="submit" disabled={ragStreaming || !question.trim()}>
            <Send className="mr-1.5 h-3.5 w-3.5" />
            {ragStreaming ? "Streaming..." : "Ask"}
          </Button>
        </form>

        {error && <p className="text-xs text-destructive">{error}</p>}

        {ragAnswer && (
          <div className="rounded-md border border-border bg-muted/40 p-3 text-sm leading-relaxed">
            {ragAnswer}
          </div>
        )}

        {ragCitations.length > 0 && (
          <div className="space-y-2">
            <p className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
              Retrieved Citations ({ragCitations.length})
            </p>
            {ragCitations.map((cit) => (
              <div
                key={cit.chunk_id}
                className="rounded-md border border-border bg-card p-2.5 text-xs space-y-1"
              >
                <div className="flex items-center justify-between">
                  <span className="font-semibold">
                    Clause {cit.clause_ref} · Page {cit.page_number}
                  </span>
                  <Badge variant="default">RRF {cit.score.toFixed(4)}</Badge>
                </div>
                <p className="text-muted-foreground">{cit.excerpt}</p>
              </div>
            ))}
          </div>
        )}
      </CardContent>
    </Card>
  );
}
