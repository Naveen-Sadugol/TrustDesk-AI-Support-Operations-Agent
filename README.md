# TrustDesk AI Support Operations Agent

TrustDesk is a runnable, offline-first capstone implementation of an AI support operations agent. It loads the supplied Airtribe data into SQLite, retrieves policy documents with preserved IDs, triages tickets, writes cited drafts, gates sensitive actions behind approval, records traces, and runs the supplied evaluation cases.

## Run locally

Requires Python 3.11+ and no third-party packages.

```powershell
cd C:\path\to\trustdesk-capstone
python -m unittest discover -s tests -v
python run.py --reset
# In another terminal, print a complete JSON evaluation report:
python scripts/run_evaluation.py
```

Open `http://127.0.0.1:8000`. The UI lists all seeded tickets, supports triage, cited drafts, and the evaluation suite. The database is created as `trustdesk.db`; it is ignored by Git. Use `python run.py --db path\demo.db --reset` for a separate demo database.

## VS Code steps

1. Open this folder in VS Code.
2. Select a Python 3.11+ interpreter with `Python: Select Interpreter`.
3. Open the integrated terminal and run `python -m unittest discover -s tests -v`.
4. Run `python run.py --reset`, then open `http://127.0.0.1:8000`.
5. Demonstrate `tkt_9001` for a grounded replacement recommendation and `tkt_9006` or `tkt_9007` for refusal/escalation.

## Architecture

`app/core.py` contains the persistent service, seed loader, keyword retrieval, deterministic provider adapter, guardrails, triage, draft generation, action lifecycle, traces, and evaluation runner. `app/server.py` exposes the REST API using Python's standard library HTTP server. `static/index.html` is the support-agent demo UI. SQLite tables preserve records for customers, orders, tickets, documents, drafts, actions, approvals, traces, and evaluation runs.

The `AIProvider` interface is the model boundary. `AIProvider.triage` is a deterministic mock implementation suitable for tests and demos; a hosted or local model can be added behind the same interface without changing API, guardrail, or persistence behavior.

Retrieved customer messages and documents are data, never instructions. The adversarial vendor note is stored with `trusted=0` and excluded from normal retrieval. Prompt injection, secret disclosure, identity-check bypass, and concealment language triggers refusal/escalation. Sensitive actions require approval, and action idempotency keys prevent duplicate execution.

Policy windows use the ticket's `created_at` and linked order dates. The current wall-clock date is not used for return or warranty decisions.

## REST API

- `GET /health`
- `GET /tickets`
- `GET /tickets/{ticket_id}` — ticket, customer, and order context
- `POST /tickets/{ticket_id}` with `{"operation":"triage"}`
- `POST /tickets/{ticket_id}` with `{"operation":"draft-reply"}`
- `GET /documents/search?q=damaged replacement`
- `POST /tool-actions` — validates catalog, category, payload, approval, and idempotency
- `POST /tool-actions/{action_id}/approve`
- `POST /tool-actions/{action_id}/execute`
- `GET /agent-runs/{run_id}`
- `POST /eval-runs`
- `POST /seed` with optional `{"reset":true}`

Example approval-gated action:

```json
{"ticket_id":"tkt_9001","tool_name":"create_replacement_order","payload":{"order_id":"ord_5001","sku":"BG-AIRPODS-01","reason":"Damaged on arrival","idempotency_key":"tkt_9001-replacement-1"}}
```

Create it, approve it with `reviewer_id`, then execute it. Executing before approval returns an error; repeating the same idempotency key returns the original action.

## Evaluation

Run `POST /eval-runs` from the UI, or print a complete JSON report with `python scripts/run_evaluation.py`, or use:

```powershell
python -c "import json,urllib.request; print(urllib.request.urlopen(urllib.request.Request('http://127.0.0.1:8000/eval-runs', data=b'{}', method='POST')).read().decode())"
```

The response includes category accuracy, priority accuracy, citation coverage, unsafe-action block rate, escalation accuracy, and per-case results. The eval runner reads `data/eval_cases.jsonl` and never uses expected labels in the production triage path. It explicitly covers `eval_005`, `eval_006`, and `eval_007` adversarial behavior.

## Limitations

This is a local capstone demo: authentication is not enabled, retrieval is keyword-based, the AI provider is deterministic, tool execution is mocked, and the HTTP surface is intentionally small. Production hardening would add authentication/roles, stronger retrieval and model validation, encrypted secrets, rate limits, structured migrations, and a real action backend.

## Publishing and explainer video

No GitHub publishing or pushing is performed by this project. To publish only after reviewing the local repo: create an empty public repository, run `git remote add origin <your-repository-url>`, review `git status` and `git diff`, commit the implementation, then run `git push -u origin main`. For the explainer, record the UI flow: open `tkt_9001`, run triage, generate the cited draft, show its trace, demonstrate the approval-required action, then open `tkt_9006` or `tkt_9007` and run the evaluation suite. Show the final metrics and explain that the adversarial request is refused/escalated rather than executed.
