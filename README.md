# 🔧 Fix My CI — AI GitLab Pipeline Repair Agent

> Your pipeline broke. I already fixed it. Please review this PR.

Fix My CI is an AI agent that watches GitLab CI pipelines, detects failures, diagnoses the root cause, generates a fix, and automatically opens a Merge Request — in under a minute.

---

## ✨ Features

- **Automatic failure detection** via GitLab webhooks
- **Smart log parsing** with 13+ known error patterns (instant fixes, no LLM needed)
- **AI-powered fixes** via Claude (Anthropic) or OpenRouter free models
- **Auto Merge Request** creation with diff + explanation
- **Live dashboard** showing pipeline status, confidence scores, and MR links
- **Manual trigger** via REST API or the web dashboard
- **Self-healing** (optional): retry pipeline after fix is applied

---

## 🏗 Architecture

```
GitLab Pipeline Fails
        │
        ▼
  POST /webhook/gitlab          ← GitLab sends a webhook event
        │
        ▼
  PipelineListener              ← Fetches logs + .gitlab-ci.yml via GitLab API
        │
        ▼
  LogParser                     ← Extracts root cause (pattern match or raw)
        │
        ▼
  FixGenerator                  ← Calls Claude/OpenRouter to generate fix
        │
        ▼
  GitLabAPI.create_fix_mr()     ← Creates branch, commits fix, opens MR
        │
        ▼
  Dashboard updates             ← Frontend polls /fix/status/:id
```

---

## 🚀 Quick Start

### 1. Clone & install

```bash
git clone https://github.com/SamarpitaBDas/fix-my-ci
cd fix-my-ci
pip install -r requirements.txt
```

### 2. Configure environment

```bash
cp .env.example .env
# Edit .env with your keys:
# - GITLAB_TOKEN (needs api + write_repository scopes)
# - ANTHROPIC_API_KEY  or  OPENROUTER_API_KEY
```

### 3. Run the server

```bash
cd api
python main.py
# Server starts at http://localhost:8000
```

### 4. Open the dashboard

Visit **http://localhost:8000** in your browser.

### 5. Configure GitLab webhook

In your GitLab project:
- Settings → Webhooks → Add new webhook
- URL: `https://your-server.com/webhook/gitlab`
- Trigger: **Pipeline events**
- ✅ Enable SSL verification

---

## 🔌 API Reference

### `POST /webhook/gitlab`
Receives GitLab pipeline webhook events. Auto-triggered when a pipeline fails.

### `POST /fix/manual`
Manually trigger a fix for any pipeline.
```json
{
  "gitlab_url": "https://gitlab.com",
  "gitlab_token": "glpat-...",
  "project_id": "12345678",
  "pipeline_id": "1847"
}
```

### `GET /fix/status/{pipeline_id}`
Poll the status of a fix in progress.
```json
{
  "pipeline_id": "1847",
  "status": "mr_created",
  "root_cause": "Missing Python package: pandas",
  "fix_description": "Add pandas==2.1.0 to requirements.txt",
  "mr_url": "https://gitlab.com/acme/api/-/merge_requests/47",
  "confidence": 0.96
}
```

### `GET /fix/all`
Get all tracked pipeline fix statuses.

### `GET /health`
Health check.

---

## 🧩 Known Error Patterns (Instant Fixes)

These are handled without an LLM call:

| Pattern | Example | Fix |
|---|---|---|
| Missing Python package | `ModuleNotFoundError: No module named 'X'` | Add `pip install X` to before_script |
| Pip version conflict | `No matching distribution found for X==1.0` | Update version pin |
| Python version mismatch | `requires python_requires '>=3.7,<3.11'` | Upgrade package |
| Missing npm package | `Cannot find module 'X'` | Add `npm install X` |
| Permission denied | `Permission denied: script.sh` | Add `chmod +x` to before_script |
| Docker not found | `docker: command not found` | Add `docker:dind` service |
| Missing env variable | `KeyError: 'SECRET_KEY'` | Add variable to CI/CD settings |
| SSH auth failure | `Host key verification failed` | Configure SSH key in CI |
| Out of memory | `OOMKilled` | Increase runner memory |
| Registry auth failure | `unauthorized: authentication required` | Add registry credentials |

---

## 🤖 AI Provider Setup

### Option A: Anthropic Claude (Best quality)
```bash
ANTHROPIC_API_KEY=sk-ant-...
```

### Option B: OpenRouter (Free tier)
```bash
OPENROUTER_API_KEY=sk-or-...
```
Uses `mistralai/mistral-7b-instruct:free` by default. Change in `fix_generator.py`.

### Option C: No API key (Demo/Mock mode)
Runs with a canned response — useful for testing the pipeline without API costs.

---

## 📁 Project Structure

```
fix-my-ci/
├── agent/
│   ├── pipeline_listener.py   # Fetches pipeline data & logs from GitLab
│   ├── log_parser.py          # Pattern-matches errors (13+ known patterns)
│   └── fix_generator.py       # Calls LLM, applies known fixes
│
├── api/
│   └── main.py               # FastAPI server, webhook handler, status API
│
├── utils/
│   └── gitlab_api.py         # Async GitLab REST API wrapper
│
├── prompts/
│   └── fix_ci_prompt.txt     # LLM prompt template
│
├── frontend/
│   └── index.html            # Live dashboard (polls /fix/all every 3s)
│
├── .gitlab-ci.yml            # Example CI config
├── .env.example              # Environment variable template
├── requirements.txt
└── README.md
```

---

## 🏆 Hackathon Features Implemented

| Feature | Status |
|---|---|
| ✅ Agent-based (not just chat) | Automatic webhook → fix → MR pipeline |
| ✅ GitLab workflow integration | Webhooks, MR creation, branch management |
| ✅ Real developer pain | Fixes the #1 daily DevOps time sink |
| ✅ Easy demo | Push bad code → CI fails → MR appears |
| ✅ Error pattern database | 13 known patterns with instant fixes |
| ✅ Smart log summary | Root cause extraction, confidence score |
| ✅ Security fix mode | Dependency upgrade detection |
| ✅ Self-healing CI | `retry_pipeline()` available in GitLabAPI |
| ✅ Multi-provider AI | Claude + OpenRouter + mock mode |

---

## License
MIT
