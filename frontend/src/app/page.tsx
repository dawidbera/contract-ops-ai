"use client";

import Link from "next/link";
import { FormEvent, useEffect, useState } from "react";
import { Building2, FileText, Plus, Scale } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { useWorkspaceStore } from "@/store/useWorkspaceStore";

/**
 * Matter list and creation dashboard scoped to the active tenant.
 */
export default function HomePage(): React.ReactElement {
  const { tenantId, setTenantId, matters, loading, error, loadMatters, addMatter } =
    useWorkspaceStore();
  const [title, setTitle] = useState("");
  const [clientName, setClientName] = useState("");

  useEffect(() => {
    void loadMatters();
  }, [tenantId, loadMatters]);

  const handleCreate = async (e: FormEvent) => {
    e.preventDefault();
    if (!title.trim() || !clientName.trim()) return;
    await addMatter(title.trim(), clientName.trim());
    setTitle("");
    setClientName("");
  };

  return (
    <main className="mx-auto max-w-6xl space-y-6 p-6">
      <header className="flex flex-col gap-4 border-b border-border pb-4 sm:flex-row sm:items-center sm:justify-between">
        <div className="flex items-center gap-3">
          <div className="flex h-10 w-10 items-center justify-center rounded-lg bg-primary text-primary-foreground">
            <Scale className="h-5 w-5" />
          </div>
          <div>
            <h1 className="text-xl font-bold tracking-tight">ContractOps AI</h1>
            <p className="text-xs text-muted-foreground">
              Multi-Tenant Legal Workflow &amp; Document Execution Workspace
            </p>
          </div>
        </div>

        <div className="flex items-center gap-2">
          <Building2 className="h-4 w-4 text-muted-foreground" />
          <Input
            aria-label="Active Tenant ID"
            className="w-72 font-mono text-xs"
            value={tenantId}
            onChange={(e) => setTenantId(e.target.value)}
          />
        </div>
      </header>

      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <Plus className="h-4 w-4 text-primary" />
            Create Legal Matter
          </CardTitle>
        </CardHeader>
        <CardContent>
          <form onSubmit={(e) => void handleCreate(e)} className="grid gap-3 sm:grid-cols-3">
            <Input
              placeholder="Matter title (e.g. Enterprise MSA 2026)"
              value={title}
              onChange={(e) => setTitle(e.target.value)}
            />
            <Input
              placeholder="Client name (e.g. Northstar GmbH)"
              value={clientName}
              onChange={(e) => setClientName(e.target.value)}
            />
            <Button type="submit" disabled={loading || !title.trim() || !clientName.trim()}>
              Create Matter
            </Button>
          </form>
          {error && <p className="mt-2 text-xs text-destructive">{error}</p>}
        </CardContent>
      </Card>

      <section className="space-y-3">
        <div className="flex items-center justify-between">
          <h2 className="text-base font-semibold">Tenant Matters ({matters.length})</h2>
          <Button variant="outline" size="sm" onClick={() => void loadMatters()}>
            Refresh
          </Button>
        </div>

        {matters.length === 0 ? (
          <Card>
            <CardContent className="py-10 text-center text-sm text-muted-foreground">
              No matters created for this tenant yet. Create one above to upload contracts and run
              LangGraph workflows.
            </CardContent>
          </Card>
        ) : (
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
            {matters.map((matter) => (
              <Link key={matter.id} href={`/matters/${matter.id}`}>
                <Card className="h-full transition-shadow hover:shadow-md">
                  <CardHeader className="flex flex-row items-start justify-between space-y-0">
                    <CardTitle className="flex items-center gap-2 text-sm">
                      <FileText className="h-4 w-4 text-primary" />
                      {matter.title}
                    </CardTitle>
                    <Badge variant="success">{matter.status}</Badge>
                  </CardHeader>
                  <CardContent className="space-y-1 text-xs text-muted-foreground">
                    <p>Client: {matter.client_name}</p>
                    <p className="font-mono">ID: {matter.id.slice(0, 8)}</p>
                  </CardContent>
                </Card>
              </Link>
            ))}
          </div>
        )}
      </section>
    </main>
  );
}
