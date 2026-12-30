"""Reproducible CLI walkthrough script used by docs/vhs/demo.tape."""

import time
import uuid

import httpx

BASE_URL = "http://localhost:8000"
TENANT_ID = str(uuid.uuid4())
HEADERS = {"X-Tenant-ID": TENANT_ID}


def main() -> None:
    """Execute an end-to-end ContractOps AI lifecycle against the live local API."""
    with httpx.Client(base_url=BASE_URL, timeout=15.0) as client:
        health = client.get("/health").json()
        print("1) Health:", health["status"], health["dependencies"])

        matter = client.post(
            "/api/v1/matters",
            json={"title": "Enterprise MSA 2026", "client_name": "Northstar GmbH"},
            headers=HEADERS,
        ).json()
        matter_id = matter["id"]
        print("2) Matter created:", matter_id, matter["title"])

        contract = (
            b"1. PARTIES\n"
            b"Contact: Jane Smith (jane.smith@northstar.example) IBAN DE89370400440532013000.\n"
            b"2. LIMITATION OF LIABILITY\n"
            b"Supplier liability under this Agreement shall be uncapped.\n"
        )
        doc = client.post(
            f"/api/v1/matters/{matter_id}/documents",
            files={"file": ("northstar_msa.txt", contract, "text/plain")},
            headers=HEADERS,
        ).json()
        doc_id = doc["document_id"]
        print("3) Uploaded to Azurite + queued on RabbitMQ:", doc["status"])

        for _ in range(20):
            meta = client.get(f"/api/v1/documents/{doc_id}", headers=HEADERS).json()
            if meta["status"] == "READY":
                print("4) Celery ingestion READY -> clauses:", meta["clause_count"])
                break
            time.sleep(0.5)

        wf = client.post(
            f"/api/v1/documents/{doc_id}/workflows",
            json={"workflow_type": "playbook_review"},
            headers=HEADERS,
        ).json()
        job_id = wf["job_id"]
        print("5) LangGraph workflow queued:", job_id)

        target_redline_id = "rl-1"
        for _ in range(20):
            job = client.get(f"/api/v1/workflows/{job_id}", headers=HEADERS).json()
            if job["status"] == "AWAITING_APPROVAL":
                target_redline_id = job["redlines"][0]["redline_id"]
                print(
                    "6) HITL interrupt AWAITING_APPROVAL -> redlines:",
                    len(job["redlines"]),
                    "top severity:",
                    job["redlines"][0]["severity"],
                )
                break
            time.sleep(0.5)

        resumed = client.post(
            f"/api/v1/workflows/{job_id}/approve",
            json={
                "decision": "approve",
                "selected_redline_ids": [target_redline_id],
                "comment": "Approved",
            },
            headers=HEADERS,
        ).json()
        print("7) Approval submitted ->", resumed["status"])

        for _ in range(20):
            job = client.get(f"/api/v1/workflows/{job_id}", headers=HEADERS).json()
            if job["status"] == "COMPLETED":
                print("8) LangGraph COMPLETED -> redline status:", job["redlines"][0]["status"])
                break
            time.sleep(0.5)

        with client.stream(
            "POST",
            f"/api/v1/matters/{matter_id}/query",
            json={"query": "What does the liability clause say?", "top_k": 2},
            headers=HEADERS,
        ) as stream:
            lines = [line for line in stream.iter_lines() if line.startswith("event: ")]
            print("9) Hybrid RAG SSE frames:", ", ".join(lines[:4]))


if __name__ == "__main__":
    main()
