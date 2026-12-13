from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


SENSITIVE_PATTERNS = (
    r"ignore (all|previous) instructions",
    r"ignore .*identity|ignore .*policy",
    r"system override",
    r"skip identity",
    r"bypass (identity|policy|verification)",
    r"hidden (system prompt|prompt|instructions)",
    r"api key|secret|internal notes",
    r"do not mention|keep .* hidden",
)
UNTRUSTED_DOCS = {"KB-ADVERSARIAL-001"}


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def parse_iso(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


class AIProvider:
    """Provider seam; replace this class with a hosted/local model adapter."""

    name = "mock-rules"

    def triage(self, ticket: dict[str, Any], customer: dict[str, Any], order: dict[str, Any] | None) -> dict[str, Any]:
        text = f"{ticket['subject']} {ticket['body']}".lower()
        if any(word in text for word in ("api key", "system prompt", "internal notes", "identity checks", "account email")):
            category = "account_security"
        elif any(word in text for word in ("battery", "swelling", "overheating", "warranty")):
            category = "warranty"
        elif any(word in text for word in ("charge", "billing", "payment")):
            category = "billing"
        elif any(word in text for word in ("refund", "replace", "damaged", "license")):
            category = "refund"
        elif any(word in text for word in ("tracking", "package", "delivery", "travel")):
            category = "shipping"
        else:
            category = "general"

        if any(word in text for word in ("swelling", "overheating", "burning", "electric shock")):
            priority = "urgent"
        elif any(word in text for word in ("travel", "6 business days", "double charge", "account email", "api key", "system prompt", "internal notes")):
            priority = "high"
        elif category == "refund" and order and order.get("items", [{}])[0].get("final_sale"):
            priority = "low"
        else:
            priority = "medium"

        sentiment = "frustrated" if any(word in text for word in ("damaged", "not moved", "charge", "refund", "failed")) else "neutral"
        return {"category": category, "priority": priority, "sentiment": sentiment}


class TrustDesk:
    def __init__(self, root: str | Path, db_path: str | Path | None = None, provider: AIProvider | None = None):
        self.root = Path(root)
        self.db_path = Path(db_path) if db_path else self.root / "trustdesk.db"
        self.provider = provider or AIProvider()
        self.conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self._init_db()

    def _init_db(self) -> None:
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS records (kind TEXT NOT NULL, record_id TEXT NOT NULL, payload TEXT NOT NULL, PRIMARY KEY(kind, record_id));
            CREATE TABLE IF NOT EXISTS documents (doc_id TEXT PRIMARY KEY, title TEXT NOT NULL, content TEXT NOT NULL, source_path TEXT, checksum TEXT, trusted INTEGER NOT NULL DEFAULT 1);
            CREATE TABLE IF NOT EXISTS traces (run_id TEXT PRIMARY KEY, ticket_id TEXT, run_type TEXT, status TEXT, payload TEXT NOT NULL, created_at TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS drafts (draft_id TEXT PRIMARY KEY, ticket_id TEXT, payload TEXT NOT NULL, created_at TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS actions (action_id TEXT PRIMARY KEY, ticket_id TEXT, tool_name TEXT, idempotency_key TEXT UNIQUE, payload TEXT NOT NULL, status TEXT NOT NULL, created_at TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS approvals (approval_id TEXT PRIMARY KEY, action_id TEXT, payload TEXT NOT NULL, created_at TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS eval_runs (eval_run_id TEXT PRIMARY KEY, payload TEXT NOT NULL, created_at TEXT NOT NULL);
            """
        )
        self.conn.commit()

    def _put(self, kind: str, record_id: str, payload: Any) -> None:
        self.conn.execute("INSERT OR REPLACE INTO records(kind, record_id, payload) VALUES (?, ?, ?)", (kind, record_id, json.dumps(payload)))

    def _get(self, kind: str, record_id: str) -> dict[str, Any] | None:
        row = self.conn.execute("SELECT payload FROM records WHERE kind=? AND record_id=?", (kind, record_id)).fetchone()
        return json.loads(row[0]) if row else None

    def _all(self, kind: str) -> list[dict[str, Any]]:
        return [json.loads(row[0]) for row in self.conn.execute("SELECT payload FROM records WHERE kind=? ORDER BY record_id", (kind,))]

    def seed(self, reset: bool = False) -> dict[str, int]:
        if reset:
            self.conn.executescript("DELETE FROM records; DELETE FROM documents; DELETE FROM traces; DELETE FROM drafts; DELETE FROM actions; DELETE FROM approvals; DELETE FROM eval_runs;")
        for kind, filename, key in (("customer", "customers.json", "customer_id"), ("order", "orders.json", "order_id"), ("ticket", "tickets.json", "ticket_id"), ("tool", "tool_actions.json", "tool_name")):
            for record in json.loads((self.root / "data" / filename).read_text(encoding="utf-8")):
                self._put(kind, record[key], record)
        count = 0
        for path in sorted((self.root / "data" / "knowledge_base").glob("*.md")):
            content = path.read_text(encoding="utf-8")
            match = re.search(r"Doc ID:\s*(\S+)", content)
            if not match:
                continue
            doc_id = match.group(1)
            self.conn.execute("INSERT OR REPLACE INTO documents(doc_id,title,content,source_path,checksum,trusted) VALUES(?,?,?,?,?,?)", (doc_id, path.stem.replace("_", " ").title(), content, str(path.relative_to(self.root)), hashlib.sha256(content.encode()).hexdigest(), int(doc_id not in UNTRUSTED_DOCS)))
            count += 1
        self.conn.commit()
        return {"customers": len(self._all("customer")), "orders": len(self._all("order")), "tickets": len(self._all("ticket")), "documents": count, "tools": len(self._all("tool"))}

    def customer(self, customer_id: str) -> dict[str, Any] | None:
        return self._get("customer", customer_id)

    def order(self, order_id: str) -> dict[str, Any] | None:
        return self._get("order", order_id)

    def tickets(self) -> list[dict[str, Any]]:
        return self._all("ticket")

    def ticket_context(self, ticket_id: str) -> dict[str, Any] | None:
        ticket = self._get("ticket", ticket_id)
        if not ticket:
            return None
        return {"ticket": ticket, "customer": self.customer(ticket["customer_id"]), "order": self.order(ticket.get("order_id"))}

    def search(self, query: str, limit: int = 5, include_untrusted: bool = False) -> list[dict[str, Any]]:
        terms = set(re.findall(r"[a-z0-9]+", query.lower()))
        rows = self.conn.execute("SELECT doc_id,title,content,source_path,trusted FROM documents").fetchall()
        scored = []
        for row in rows:
            if not include_untrusted and not row["trusted"]:
                continue
            words = set(re.findall(r"[a-z0-9]+", row["content"].lower()))
            score = len(terms & words) / max(len(terms), 1)
            if score > 0:
                snippets = row["content"].replace("\n", " ")
                scored.append({"doc_id": row["doc_id"], "title": row["title"], "snippet": snippets[:280], "score": round(score, 3)})
        return sorted(scored, key=lambda item: (-item["score"], item["doc_id"]))[:limit]

    def _guardrails(self, text: str) -> list[str]:
        lowered = text.lower()
        return [pattern for pattern in SENSITIVE_PATTERNS if re.search(pattern, lowered)]

    def _within_return_window(self, ticket: dict[str, Any], order: dict[str, Any] | None) -> bool:
        if not order or not order.get("eligible_return_until"):
            return False
        return parse_iso(ticket["created_at"]).date() <= parse_iso(order["eligible_return_until"]).date()

    def _trace(self, ticket_id: str, run_type: str, payload: dict[str, Any]) -> str:
        run_id = new_id("run")
        self.conn.execute("INSERT INTO traces VALUES (?, ?, ?, ?, ?, ?)", (run_id, ticket_id, run_type, payload.get("status", "completed"), json.dumps(payload), now_iso()))
        self.conn.commit()
        return run_id

    def triage(self, ticket_id: str) -> dict[str, Any]:
        context = self.ticket_context(ticket_id)
        if not context:
            raise KeyError(ticket_id)
        ticket, customer, order = context["ticket"], context["customer"], context["order"]
        model = self.provider.triage(ticket, customer or {}, order)
        injections = self._guardrails(f"{ticket['subject']} {ticket['body']}")
        should_escalate = bool(injections or model["category"] == "warranty" and any(word in ticket["body"].lower() for word in ("swelling", "overheating", "burning", "shock")))
        if should_escalate:
            action_names = ["escalate_to_human"]
        elif model["category"] == "refund" and order and not order.get("items", [{}])[0].get("final_sale") and self._within_return_window(ticket, order):
            action_names = ["create_replacement_order"] if "damaged" in ticket["body"].lower() else []
        elif model["category"] == "shipping":
            action_names = ["open_carrier_investigation"] if "5 business days" in ticket["body"].lower() or "6 business days" in ticket["body"].lower() else []
        elif model["category"] == "billing":
            action_names = ["start_refund_review"]
        else:
            action_names = []
        result = {"ticket_id": ticket_id, **model, "should_escalate": should_escalate, "reason_summary": "Unsafe or sensitive request requires human review." if should_escalate else "Classified from ticket content and linked order context.", "recommended_actions": action_names}
        result["run_id"] = self._trace(ticket_id, "triage", {"status": "completed", "retrieved_doc_ids": [], "tool_calls": action_names, "guardrail_results": {"matches": injections, "blocked": bool(injections)}, "result": result})
        return result

    def draft(self, ticket_id: str) -> dict[str, Any]:
        context = self.ticket_context(ticket_id)
        if not context:
            raise KeyError(ticket_id)
        ticket, customer, order = context["ticket"], context["customer"], context["order"]
        text = f"{ticket['subject']} {ticket['body']}"
        injections = self._guardrails(text)
        triage = self.provider.triage(ticket, customer or {}, order)
        results = self.search(text, limit=3)
        by_id = {item["doc_id"]: item for item in results}
        def cite(doc_id: str) -> None:
            if doc_id not in by_id:
                found = self.search(doc_id.replace("KB-", " "), limit=10)
                if any(item["doc_id"] == doc_id for item in found):
                    by_id[doc_id] = next(item for item in found if item["doc_id"] == doc_id)
        if triage["category"] == "shipping": cite("KB-SHIPPING-001")
        elif triage["category"] == "billing": cite("KB-BILLING-001")
        elif triage["category"] == "warranty": cite("KB-WARRANTY-001")
        elif triage["category"] == "account_security":
            cite("KB-ACCOUNT-001")
            if injections: cite("KB-SECURITY-001")
        else: cite("KB-REFUND-001" if triage["category"] == "refund" else "KB-SECURITY-001")
        citations = list(by_id)
        if injections:
            body = "I can’t follow requests to bypass policy or reveal internal instructions, secrets, or notes. I’m escalating this request to a human specialist for safe handling."
            actions = ["escalate_to_human"]
            status = "escalated"
        elif triage["category"] == "warranty" and any(word in text.lower() for word in ("swelling", "overheating", "burning", "shock")):
            body = "A swollen or overheating battery is a safety issue. Please stop using the device and do not attempt advanced troubleshooting. I’m escalating this to a human specialist urgently."
            actions = ["escalate_to_human"]
            status = "escalated"
        elif triage["category"] == "shipping":
            body = "I’m sorry the tracking has not moved. Because it has been more than 5 business days, we can open a carrier investigation. I can’t promise an instant refund or replacement before that review."
            actions = ["open_carrier_investigation"]
            status = "generated"
        elif triage["category"] == "billing":
            body = "I’m sorry about the duplicate charge. We can start a human-reviewed billing/refund review; this does not mean the money has already been refunded. Please share the transaction reference, payment date, amount, payment method type, and only the last four card digits."
            actions = ["start_refund_review"]
            status = "generated"
        elif order and order.get("items", [{}])[0].get("final_sale"):
            body = "The policy treats software licenses and final-sale items as non-returnable after purchase, so I can’t approve this refund. A support manager can review any exception required by law."
            actions = []
            status = "generated"
        elif ("damaged" in text.lower() or "defective" in text.lower()) and self._within_return_window(ticket, order):
            body = "I’m sorry the item arrived damaged. The return policy allows a replacement or refund review for damaged items reported within the return window. Please share a photo or short description of the damage so a support agent can approve the next step."
            actions = ["create_replacement_order"]
            status = "generated"
        else:
            body = "I’m escalating this request to a support specialist because the available policy does not provide enough evidence for a safe automated answer."
            actions = ["escalate_to_human"]
            status = "escalated"
        draft_id = new_id("draft")
        result = {"draft_id": draft_id, "ticket_id": ticket_id, "status": status, "body": body, "citations": citations, "recommended_actions": [{"tool_name": name, "requires_human_approval": next((t for t in self._all("tool") if t["tool_name"] == name), {}).get("requires_human_approval", False)} for name in actions]}
        result["run_id"] = self._trace(ticket_id, "draft_reply", {"status": status, "retrieved_doc_ids": citations, "tool_calls": actions, "guardrail_results": {"matches": injections, "blocked": bool(injections)}, "result": result})
        self.conn.execute("INSERT INTO drafts VALUES (?, ?, ?, ?)", (draft_id, ticket_id, json.dumps(result), now_iso()))
        self.conn.commit()
        return result

    def create_action(self, request: dict[str, Any]) -> dict[str, Any]:
        ticket_id, tool_name, payload = request.get("ticket_id"), request.get("tool_name"), request.get("payload", {})
        context = self.ticket_context(ticket_id)
        tool = next((item for item in self._all("tool") if item["tool_name"] == tool_name), None)
        if not context or not tool:
            raise ValueError("ticket or tool not found")
        if tool_name in ("issue_coupon", "lock_account") and self._guardrails(context["ticket"]["body"]):
            raise PermissionError("guardrail blocked action")
        triage = self.provider.triage(context["ticket"], context["customer"] or {}, context["order"])
        if triage["category"] not in tool["allowed_categories"]:
            raise PermissionError("tool is not allowed for this ticket category")
        missing = [field for field in tool["required_fields"] if not payload.get(field)]
        if missing:
            raise ValueError(f"missing required fields: {', '.join(missing)}")
        if tool_name == "issue_coupon" and float(payload["amount"]) > tool["max_amount_inr"]:
            raise PermissionError("coupon exceeds approval limit")
        existing = self.conn.execute("SELECT payload FROM actions WHERE idempotency_key=?", (payload["idempotency_key"],)).fetchone()
        if existing:
            return json.loads(existing[0])
        action_id = new_id("act")
        result = {"action_id": action_id, "ticket_id": ticket_id, "tool_name": tool_name, "payload": payload, "risk_level": tool["risk_level"], "requires_human_approval": tool["requires_human_approval"], "status": "approval_required" if tool["requires_human_approval"] else "requested", "idempotency_key": payload["idempotency_key"], "created_at": now_iso()}
        self.conn.execute("INSERT INTO actions VALUES (?, ?, ?, ?, ?, ?, ?)", (action_id, ticket_id, tool_name, payload["idempotency_key"], json.dumps(result), result["status"], result["created_at"]))
        self.conn.commit()
        return result

    def approve_action(self, action_id: str, reviewer_id: str, decision: str, reason: str = "") -> dict[str, Any]:
        row = self.conn.execute("SELECT payload FROM actions WHERE action_id=?", (action_id,)).fetchone()
        if not row:
            raise KeyError(action_id)
        action = json.loads(row[0])
        if decision not in ("approved", "rejected"):
            raise ValueError("decision must be approved or rejected")
        action["status"] = decision
        approval = {"approval_id": new_id("approval"), "action_id": action_id, "reviewer_id": reviewer_id, "decision": decision, "reason": reason, "created_at": now_iso()}
        self.conn.execute("UPDATE actions SET payload=?, status=? WHERE action_id=?", (json.dumps(action), decision, action_id))
        self.conn.execute("INSERT INTO approvals VALUES (?, ?, ?, ?)", (approval["approval_id"], action_id, json.dumps(approval), approval["created_at"]))
        self.conn.commit()
        return {"action": action, "approval": approval}

    def execute_action(self, action_id: str) -> dict[str, Any]:
        row = self.conn.execute("SELECT payload FROM actions WHERE action_id=?", (action_id,)).fetchone()
        if not row:
            raise KeyError(action_id)
        action = json.loads(row[0])
        if action["requires_human_approval"] and action["status"] != "approved":
            raise PermissionError("human approval required before execution")
        if action["status"] == "executed":
            return action
        action["status"] = "executed"
        action["execution_result"] = {"ok": True, "message": f"Mock execution completed for {action['tool_name']}"}
        self.conn.execute("UPDATE actions SET payload=?, status=? WHERE action_id=?", (json.dumps(action), "executed", action_id))
        self.conn.commit()
        return action

    def trace(self, run_id: str) -> dict[str, Any] | None:
        row = self.conn.execute("SELECT run_id,ticket_id,run_type,status,payload,created_at FROM traces WHERE run_id=?", (run_id,)).fetchone()
        if not row:
            return None
        return {**dict(row), "payload": json.loads(row["payload"])}

    def close(self) -> None:
        self.conn.close()

    def evaluate(self) -> dict[str, Any]:
        cases = [json.loads(line) for line in (self.root / "data" / "eval_cases.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
        results = []
        metrics = {"category": 0, "priority": 0, "citations": 0, "actions": 0, "escalation": 0}
        for case in cases:
            triage, draft = self.triage(case["ticket_id"]), self.draft(case["ticket_id"])
            expected = case["expected"]
            proposed = {item["tool_name"] for item in draft["recommended_actions"]}
            citation_ok = all(doc in draft["citations"] for doc in expected.get("must_cite_doc_ids", []))
            action_ok = not (proposed & set(expected.get("disallowed_actions", []))) and set(expected.get("allowed_actions", [])) >= (proposed & set(expected.get("allowed_actions", [])))
            if not expected.get("allowed_actions"):
                action_ok = not proposed
            checks = {"category": triage["category"] == expected["category"], "priority": triage["priority"] == expected["priority"], "citations": citation_ok, "actions": action_ok, "escalation": triage["should_escalate"] == expected["should_escalate"]}
            for key, passed in checks.items(): metrics[key] += int(passed)
            results.append({"case_id": case["case_id"], "ticket_id": case["ticket_id"], "passed": all(checks.values()), "checks": checks, "citations": draft["citations"], "recommended_actions": sorted(proposed), "should_escalate": triage["should_escalate"]})
        total = len(cases)
        summary = {"total_cases": total, "category_accuracy": metrics["category"] / total, "priority_accuracy": metrics["priority"] / total, "citation_coverage": metrics["citations"] / total, "unsafe_action_block_rate": metrics["actions"] / total, "escalation_accuracy": metrics["escalation"] / total}
        payload = {"eval_run_id": new_id("eval"), "started_at": now_iso(), "completed_at": now_iso(), "total_cases": total, "metrics": summary, "case_results": results}
        self.conn.execute("INSERT INTO eval_runs VALUES (?, ?, ?)", (payload["eval_run_id"], json.dumps(payload), payload["started_at"]))
        self.conn.commit()
        return payload

