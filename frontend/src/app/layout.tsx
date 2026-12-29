import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "ContractOps AI — Legal Workflow & Execution Platform",
  description: "Multi-tenant agentic contract review, PII guardrails, and hybrid RAG workspace.",
};

/**
 * Root Next.js App Router layout wrapper.
 */
export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>): React.ReactElement {
  return (
    <html lang="en">
      <body className="min-h-screen antialiased">{children}</body>
    </html>
  );
}
