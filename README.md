# Supply Chain Agent Workflow

A full-stack supply-chain management app with a multi-agent AI workflow
built on **LangGraph**, running a local **qwen2.5:7b** model via **Ollama**.
The agents forecast demand, draft purchase orders (pausing for your
approval above a configurable dollar threshold), and flag delayed
shipments — all against real data in **PostgreSQL**.

Backend: **FastAPI** (Python). Frontend: **React + Vite**. Target platform:
**Windows 11**, scripted with **PowerShell**.

## How it works

```
┌─────────────┐      ┌──────────────┐      ┌─────────────┐
│   React UI   │ ───▶ │   FastAPI    │ ───▶ │  PostgreSQL │
│ (Vite, :5173)│ ◀─── │  (:8000)     │ ◀─── │             │
└─────────────┘      └──────┬───────┘      └─────────────┘
                             │
                             ▼
                      ┌─────────────┐      ┌──────────────┐
                      │  LangGraph   │ ───▶ │ Ollama local │
                      │  agent graph │ ◀─── │  qwen2.5:7b  │
                      └─────────────┘      └──────────────┘
```

The LangGraph pipeline (`backend/app/agents/graph.py`) runs four nodes in
sequence:

1. **Forecasting** — scans inventory for items at/below their reorder
   point and forecasts 30-day demand per product (weighted moving average
   over 90 days of history).
2. **Procurement** — drafts purchase orders grouped by preferred vendor,
   sized against the forecast. Orders at or below
   `AGENT_AUTO_APPROVE_BELOW` (default **$500**) are approved
   automatically; anything larger **pauses the graph** (via LangGraph's
   `interrupt()`) and raises an `ApprovalRequest` that a human resolves
   from the UI before the run can finish.
3. **Logistics** — flags shipments that are past their ETA.
4. **Supervisor** — writes a short executive summary of the run.

At every step, the deterministic decision (what to reorder, how much, what's
late) is computed from the database — the LLM's job is only to narrate
*why* in plain language for the dashboard timeline, never to do the
arithmetic or routing. If Ollama is unreachable, the pipeline still
completes; it just falls back to a plain status message instead of a
narrated one.

Runs are checkpointed in memory per server process (`MemorySaver`), so a
run paused for approval can be resumed by a later HTTP request. For a
multi-worker deployment, swap this for `SqliteSaver`/`PostgresSaver` — see
the comment at the top of `graph.py`.

## Project layout

```
backend/            FastAPI app
  app/
    core/            settings (.env) and the SQLAlchemy engine/session
    models/          SQLAlchemy models (vendors, products, inventory,
                      purchase orders, shipments, agent runs/messages/approvals)
    schemas/         Pydantic request/response models
    api/routes/      REST endpoints (dashboard, inventory, forecasting,
                      procurement, shipments, agents)
    agents/          the LangGraph graph, node logic, DB tools, Ollama client
    db/seed.py       sample data generator
frontend/            React + Vite SPA
  src/pages/          Dashboard, Inventory, Procurement, Shipments, Agent Workflow
  src/api/client.js   fetch wrapper for the FastAPI backend
db/                  one-time database/role creation SQL
scripts/             Windows PowerShell setup & dev scripts
```

## Prerequisites (Windows 11)

- [Python 3.11+](https://www.python.org/downloads/windows/) (check "Add
  python.exe to PATH" during install)
- [Node.js 20 LTS](https://nodejs.org/)
- [PostgreSQL 15+](https://www.postgresql.org/download/windows/) — add its
  `bin` folder to PATH so `psql` is available
- [Ollama for Windows](https://ollama.com/download/windows)

Run `.\scripts\Check-Prerequisites.ps1` to verify all four are installed
and reachable.

> If PowerShell blocks the scripts with an execution-policy error, run
> this once (as your normal user, not elevated) and try again:
> `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`

## Setup

```powershell
cd supply-chain-agent-app

# 1. Installs backend venv + deps, frontend npm deps, copies .env files,
#    and pulls the qwen2.5:7b Ollama model.
.\scripts\Setup.ps1

# 2. Creates the Postgres role/database and loads sample data.
#    You'll be prompted for your Postgres superuser password.
.\scripts\Init-Database.ps1 -Seed

# 3. Starts the backend (:8000) and frontend (:5173), each in its own window.
.\scripts\Start-Dev.ps1
```

Then open **http://localhost:5173**. The API itself is at
**http://localhost:8000** (interactive docs at `/docs`).

### Re-seeding later

```powershell
.\scripts\Seed-Database.ps1
```

This drops and recreates all tables — development/demo use only.

## Configuration

Backend settings live in `backend/.env` (copied from `.env.example` by
`Setup.ps1`):

| Variable | Default | Purpose |
|---|---|---|
| `DATABASE_URL` | `postgresql+psycopg2://scm_user:scm_pass@localhost:5432/supply_chain` | Postgres connection |
| `OLLAMA_BASE_URL` | `http://localhost:11434` | Ollama server |
| `OLLAMA_MODEL` | `qwen2.5:7b` | Model used to narrate agent reasoning |
| `AGENT_AUTO_APPROVE_BELOW` | `500` | Dollar threshold under which draft POs auto-approve |
| `CORS_ORIGINS` | `http://localhost:5173` | Allowed frontend origin(s) |

## Using the app

1. Open the **Agent Workflow** page and click **Run agent pipeline**.
2. Watch the live timeline as forecasting, procurement, and logistics
   report what they found and did.
3. If a draft purchase order exceeds the auto-approval threshold, the run
   pauses and an **Approval needed** panel appears — approve or reject it
   to let the run finish.
4. Check **Inventory**, **Procurement**, and **Shipments** to see the
   resulting state, and **Dashboard** for a rollup.

## Extending it

- **New agent step**: add a node function in `backend/app/agents/nodes.py`
  and wire it into `backend/app/agents/graph.py`.
- **New data**: add a SQLAlchemy model in `backend/app/models/entities.py`,
  export it from `backend/app/models/__init__.py`, and a route + schema
  as needed.
- **Scheduling runs**: `POST /api/agents/runs` triggers a run; wire this to
  Windows Task Scheduler (`schtasks`) with `curl.exe` or a small PowerShell
  script to run it on a cadence.
