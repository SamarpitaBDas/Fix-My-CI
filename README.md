<div align="center">

# 🔧 Fix My CI

### AI-powered GitLab pipeline repair agent

*Your pipeline broke. I already fixed it. Please review this PR.*

[![Python](https://img.shields.io/badge/Python-3.11+-blue?style=flat-square&logo=python)](https://python.org)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.111-green?style=flat-square&logo=fastapi)](https://fastapi.tiangolo.com)
[![GitLab](https://img.shields.io/badge/GitLab-API%20v4-orange?style=flat-square&logo=gitlab)](https://docs.gitlab.com/ee/api/)
[![License](https://img.shields.io/badge/License-MIT-purple?style=flat-square)](LICENSE)

[**Live Demo**](#demo) · [**Quick Start**](#quick-start) · [**API Docs**](#api-reference) · [**Deploy**](#deployment)

---

![Fix My CI Dashboard](https://placehold.co/900x480/0a0c10/00d084?text=Fix+My+CI+Dashboard)

</div>

---

## What is this?

Fix My CI is an AI agent that sits inside your GitLab CI/CD lifecycle. When a pipeline fails, it:

1. **Detects** the failure via GitLab webhook
2. **Reads** the full job logs
3. **Diagnoses** the root cause (13+ known patterns, or LLM fallback)
4. **Generates** a minimal fix
5. **Opens a Merge Request** — automatically

No more spending 20 minutes reading logs. The agent does it in under 60 seconds.

---

## Demo

> Push broken code → Pipeline fails → MR appears with the fix

```
$ git push origin main

Pipeline #1847 failed ✗
  └── install-deps: ModuleNotFoundError: No module named 'pandas'

Fix My CI Agent running...
  ✓ Fetched 847 log lines
  ✓ Root cause: pandas==1.4.0 incompatible with Python 3.11
  ✓ Fix: upgrade to pandas==2.1.0 (confidence: 96%)
  ✓ MR !48 opened → gitlab.com/acme/api/-/merge_requests/48

Done in 43 seconds.
```

---

## Features

| | Feature | Details |
|---|---|---|
| 🤖 | **Automatic detection** | GitLab webhook fires on every pipeline failure |
| ⚡ | **Instant fixes** | 13+ known patterns resolved without any LLM call |
| 🧠 | **AI-powered analysis** | Claude or OpenRouter for complex, unknown failures |
| 🔀 | **Auto Merge Request** | Creates branch, commits fix, opens MR with explanation |
| 📊 | **Live dashboard** | Real-time pipeline status, confidence scores, MR links |
| 🔁 | **Self-healing** | Optional: auto-retry pipeline after fix is applied |
| 🔌 | **Multi-provider** | Claude (Anthropic), OpenRouter (free), or mock mode |

---

## Quick Start

### Prerequisites
- Python 3.11+
- A GitLab account
- An API key from Anthropic or OpenRouter (or run in mock mode — no key needed)

### 1. Clone and install

```bash
git clone https://github.com/SamarpitaBDas/fix-my-ci
cd fix-my-ci
pip install -r requirements.txt
```

### 2. Configure your environment

```bash
cp .env.example .env
```

Open `.env` and fill in your keys:

```bash
GITLAB_TOKEN=glpat-xxxxxxxxxxxxxxxxxxxx   # GitLab personal access token
OPENROUTER_API_KEY=sk-or-xxxxxxxxxxxx     # Free at openrouter.ai
```

> **No API key?** Leave both blank — the agent runs in mock/demo mode and shows the full workflow with a canned response.

### 3. Run the server

```bash
# Always run from the project root
python api/main.py
```

### 4. Open the dashboard

Visit **http://localhost:8000**

### 5. Configure your GitLab webhook

In your GitLab project: **Settings → Webhooks → Add new webhook**

| Field | Value |
|---|---|
| URL | `https://your-server.com/webhook/gitlab` |
| Trigger | ✅ Pipeline events |
| SSL | ✅ Enable verification |

---

## How It Works

```
GitLab Pipeline Fails
         │
         ▼
 POST /webhook/gitlab          GitLab sends a webhook event
         │
         ▼
 PipelineListener              Fetches logs + .gitlab-ci.yml via GitLab API
         │
         ▼
 LogParser                     Tries 13 known patterns → extracts root cause
         │
         ▼
 FixGenerator                  Instant fix (known pattern) or LLM call
         │
         ▼
 GitLabAPI.create_fix_mr()     Creates branch → commits fix → opens MR
         │
         ▼
 Dashboard                     Frontend polls /fix/all every 3 seconds
```

---

## Known Error Patterns

These are resolved **instantly**, without any LLM call:

| Category | Error | Fix Applied |
|---|---|---|
| Python | `ModuleNotFoundError: No module named 'X'` | Add `pip install X` to `before_script` |
| Python | `No matching distribution found for X==1.0` | Update version pin |
| Python | Package incompatible with Python version | Upgrade package |
| Node.js | `Cannot find module 'X'` | Add `npm install X` |
| Node.js | Engine version incompatibility | Update `.nvmrc` or image tag |
| Docker | `docker: command not found` | Add `docker:dind` service |
| Permissions | `Permission denied: script.sh` | Add `chmod +x` to `before_script` |
| Auth | `Host key verification failed` | Configure SSH key in CI variables |
| Auth | `unauthorized: authentication required` | Add registry credentials |
| Environment | `KeyError: 'SECRET_KEY'` | Add variable to CI/CD settings |
| Resources | `OOMKilled` | Increase runner memory |
| Tests | `N tests failed` | Forward to LLM for test analysis |

---

## API Reference

### `POST /webhook/gitlab`
Receives GitLab pipeline webhook events. Configure this as your GitLab webhook URL.

---

### `POST /fix/manual`
Manually trigger the agent for any pipeline — no webhook needed.

**Request:**
```json
{
  "gitlab_url": "https://gitlab.com",
  "gitlab_token": "glpat-...",
  "project_id": "12345678",
  "pipeline_id": "1847"
}
```

**Response:**
```json
{ "status": "accepted", "pipeline_id": "1847" }
```

---

### `GET /fix/status/{pipeline_id}`
Poll the current status of a fix.

**Response:**
```json
{
  "pipeline_id": "1847",
  "status": "mr_created",
  "root_cause": "pandas==1.4.0 incompatible with Python 3.11",
  "fix_description": "Upgrade pandas to 2.1.0",
  "mr_url": "https://gitlab.com/acme/api/-/merge_requests/48",
  "confidence": 0.96
}
```

**Status values:** `analyzing` → `generating_fix` → `creating_mr` → `mr_created` / `error`

---

### `GET /fix/all`
Returns all tracked pipeline statuses. The dashboard polls this every 3 seconds.

---

### `GET /health`
Health check. Returns `{ "status": "ok" }`.

---

## AI Provider Setup

### Option A — Anthropic Claude *(best quality)*
```bash
ANTHROPIC_API_KEY=sk-ant-...
```
Get your key at [console.anthropic.com](https://console.anthropic.com). New accounts get $5 free credit — enough for hundreds of CI fixes.

### Option B — OpenRouter *(free tier, no credit card)*
```bash
OPENROUTER_API_KEY=sk-or-...
```
Get your key at [openrouter.ai](https://openrouter.ai). The model configured in the code (`mistralai/mistral-7b-instruct:free`) is completely free.

### Option C — Mock mode *(zero setup)*
Leave both keys blank. The agent runs end-to-end with a canned response — useful for demos and testing the workflow without any API cost.

---

## Deployment
[live demo](https://fix-my-ci.onrender.com/)

## Project Structure

```
fix-my-ci/
├── agent/
│   ├── pipeline_listener.py   # Fetches pipeline data and logs from GitLab
│   ├── log_parser.py          # 13+ error patterns + raw context for LLM
│   └── fix_generator.py       # Instant fixes + Claude/OpenRouter calls
│
├── api/
│   └── main.py               # FastAPI server, webhook endpoint, status API
│
├── utils/
│   └── gitlab_api.py         # Async GitLab REST API v4 wrapper
│
├── prompts/
│   └── fix_ci_prompt.txt     # LLM prompt template
│
├── frontend/
│   └── index.html            # Live dashboard — polls /fix/all every 3s
│
├── .env.example              # Copy to .env and fill in your keys
├── .python-version           # Pins Python to 3.11.9
├── requirements.txt
└── README.md
```

---

## Troubleshooting

**`UnicodeDecodeError` on Windows**
Open `api/main.py` and add `encoding="utf-8"` to the file open call:
```python
with open("frontend/index.html", encoding="utf-8") as f:
```

**`Directory 'frontend/static' does not exist`**
Run the server from the project root, not from inside `api/`:
```bash
# ✗ Wrong
cd api && python main.py

# ✓ Correct
python api/main.py
```

**Render build fails with `pydantic-core` error**
Add a `.python-version` file to your project root:
```
3.11.9
```
Also add `PYTHON_VERSION=3.11.9` in your Render environment variables.

---

## Credits

**Icons** — [Remix Icon](https://remixicon.com) — Open source icon library.

---

## License

MIT — use it, fork it, ship it.

---

<div align="center">
Built for developers who have better things to do than read CI logs.
</div>