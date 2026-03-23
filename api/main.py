from fastapi import FastAPI, HTTPException, BackgroundTasks, Request
from fastapi.staticfiles import StaticFiles
from fastapi.responses import HTMLResponse
from pydantic import BaseModel
from typing import Optional
import uvicorn
import sys
import os

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agent.pipeline_listener import PipelineListener
from agent.log_parser import LogParser
from agent.fix_generator import FixGenerator
from agent.security_scanner import SecurityScanner
from agent.pipeline_optimizer import PipelineOptimizer
from utils.gitlab_api import GitLabAPI
from utils.github_api import GitHubAPI
from utils.database import save_fix, get_history, get_stats, find_similar_fix,check_rate_limit, increment_usage, is_pipeline_processed,mark_pipeline_seen, is_project_recently_fixed
app = FastAPI(title="Fix My CI", version="2.0.0")
app.mount("/static", StaticFiles(directory="frontend/static"), name="static")


class WebhookPayload(BaseModel):
    object_kind: str
    object_attributes: dict
    project: dict
    commit: Optional[dict] = None
    builds: Optional[list] = None


class ManualFixRequest(BaseModel):
    project_id: str
    pipeline_id: str
    gitlab_token: str
    gitlab_url: str = "https://gitlab.com"
    platform: str = "gitlab"


fix_statuses: dict[str, dict] = {}


@app.get("/", response_class=HTMLResponse)
async def root():
    with open("frontend/index.html", encoding="utf-8") as f:
        return f.read()


@app.post("/webhook/gitlab")
async def gitlab_webhook(payload: WebhookPayload, background_tasks: BackgroundTasks):
    if payload.object_kind != "pipeline":
        return {"status": "ignored", "reason": "not a pipeline event"}
    attrs = payload.object_attributes
    if attrs.get("status") != "failed":
        return {"status": "ignored", "reason": "pipeline not failed"}
    pipeline_id = str(attrs.get("id"))
    project_id = str(payload.project.get("id"))

    # Check DB first — survives server restarts (free tier spins down)
    if is_pipeline_processed(pipeline_id):
        return {"status": "ignored", "reason": f"pipeline {pipeline_id} already processed"}

    # Also check in-memory for currently running jobs
    if pipeline_id in fix_statuses:
        existing = fix_statuses[pipeline_id]
        if existing.get("status") in ("analyzing", "generating_fix", "creating_mr", "mr_created"):
            return {"status": "ignored", "reason": f"pipeline {pipeline_id} already in progress"}
    # Block if same project was fixed recently
    if is_project_recently_fixed(project_id, within_minutes=10):
        return {"status": "ignored", "reason": f"project {project_id} was fixed recently, cooling down"}
    rate = check_rate_limit()
    if not rate["allowed"]:
        return {"status": "rate_limited", "message": f"Daily limit of {rate['limit']} fixes reached. Resets at midnight UTC.", "used": rate["used"], "limit": rate["limit"]}

    token = os.getenv("GITLAB_TOKEN", "")
    gitlab_url = os.getenv("GITLAB_URL", "https://gitlab.com")
    increment_usage()
    mark_pipeline_seen(pipeline_id)  # Write to DB immediately — blocks duplicate webhooks
    fix_statuses[pipeline_id] = {"pipeline_id": pipeline_id, "status": "analyzing", "platform": "gitlab"}
    background_tasks.add_task(run_gitlab_agent, project_id, pipeline_id, token, gitlab_url)
    return {"status": "accepted", "pipeline_id": pipeline_id}


@app.post("/webhook/github")
async def github_webhook(request: Request, background_tasks: BackgroundTasks):
    event = request.headers.get("X-GitHub-Event", "")
    if event != "workflow_run":
        return {"status": "ignored"}
    body = await request.json()
    if body.get("action") != "completed":
        return {"status": "ignored"}
    run = body.get("workflow_run", {})
    if run.get("conclusion") != "failure":
        return {"status": "ignored"}
    repo = body.get("repository", {})
    owner = repo.get("owner", {}).get("login", "")
    repo_name = repo.get("name", "")
    run_id = str(run.get("id", ""))
    token = os.getenv("GITHUB_TOKEN", "")
    # Check DB first — survives server restarts
    if is_pipeline_processed(run_id):
        return {"status": "ignored", "reason": f"run {run_id} already processed"}

    if run_id in fix_statuses:
        existing = fix_statuses[run_id]
        if existing.get("status") in ("analyzing", "generating_fix", "creating_mr", "mr_created"):
            return {"status": "ignored", "reason": f"run {run_id} already in progress"}

    rate = check_rate_limit()
    if not rate["allowed"]:
        return {"status": "rate_limited", "message": f"Daily limit of {rate['limit']} fixes reached. Resets at midnight UTC.", "used": rate["used"], "limit": rate["limit"]}
    increment_usage()
    mark_pipeline_seen(run_id)
    fix_statuses[run_id] = {"pipeline_id": run_id, "status": "analyzing", "platform": "github"}
    background_tasks.add_task(run_github_agent, owner, repo_name, run_id, token)
    return {"status": "accepted", "run_id": run_id}


@app.post("/fix/manual")
async def manual_fix(request: ManualFixRequest, background_tasks: BackgroundTasks):
    rate = check_rate_limit()
    if not rate["allowed"]:
        raise HTTPException(status_code=429, detail=f"Daily limit of {rate['limit']} fixes reached. Resets at midnight UTC.")
    increment_usage()
    fix_statuses[request.pipeline_id] = {"pipeline_id": request.pipeline_id, "status": "analyzing", "platform": request.platform}
    background_tasks.add_task(run_gitlab_agent, request.project_id, request.pipeline_id, request.gitlab_token, request.gitlab_url)
    return {"status": "accepted", "pipeline_id": request.pipeline_id}


@app.get("/fix/status/{pipeline_id}")
async def get_fix_status(pipeline_id: str):
    if pipeline_id not in fix_statuses:
        raise HTTPException(status_code=404, detail="Pipeline not found")
    return fix_statuses[pipeline_id]


@app.get("/fix/all")
async def get_all_fixes():
    return list(fix_statuses.values())


@app.get("/history")
async def get_fix_history(limit: int = 50):
    return get_history(limit=limit)


@app.get("/stats")
async def get_fix_stats():
    return get_stats()


@app.get("/usage")
async def get_usage():
    return check_rate_limit()

@app.get("/health")
async def health():
    rate = check_rate_limit()
    return {"status": "ok", "service": "fix-my-ci", "version": "2.0.0", "usage_today": rate["used"], "daily_limit": rate["limit"], "remaining": rate["remaining"]}


async def run_gitlab_agent(project_id: str, pipeline_id: str, token: str, gitlab_url: str):
    try:
        gitlab = GitLabAPI(gitlab_url, token)
        listener = PipelineListener(gitlab)
        parser = LogParser()
        generator = FixGenerator()
        scanner = SecurityScanner()
        optimizer = PipelineOptimizer()

        pipeline_data = await listener.get_pipeline_data(project_id, pipeline_id)
        logs = await listener.get_failed_job_logs(project_id, pipeline_id)
        ci_config = await listener.get_ci_config(project_id, pipeline_data.get("sha", ""))
        parsed = parser.parse(logs)

        _update_status(pipeline_id, {"status": "generating_fix", "root_cause": parsed.get("root_cause"), "category": parsed.get("category"), "platform": "gitlab"})

        cached = find_similar_fix(parsed.get("pattern_name", ""))
        if cached:
            fix_result = cached
            fix_result["from_cache"] = True
        else:
            fix_result = await generator.generate_fix(logs=logs, ci_config=ci_config, parsed_error=parsed, project_id=project_id)

        security = scanner.scan_all(logs, fix_result.get("file_changes", []))
        optimizer_suggestions = optimizer.analyze(ci_config, logs)

        _update_status(pipeline_id, {"status": "creating_mr"})

        branch_name = f"fix/ci-pipeline-{pipeline_id}"
        mr_url = await gitlab.create_fix_mr(
            project_id=project_id,
            branch_name=branch_name,
            file_changes=fix_result.get("file_changes", []),
            title=f"fix: {fix_result.get('description', 'auto CI fix')} [auto-fix]",
            description=_build_mr_description(parsed, fix_result, security, optimizer_suggestions),
            source_branch=pipeline_data.get("ref", "main"),
        )

        final = {
            "pipeline_id": pipeline_id, "project_id": project_id, "platform": "gitlab",
            "status": "mr_created", "root_cause": parsed.get("root_cause"),
            "category": parsed.get("category"), "pattern_name": parsed.get("pattern_name"),
            "fix_description": fix_result.get("description"),
            "explain_text": fix_result.get("explanation"),
            "file_changes": fix_result.get("file_changes", []),
            "mr_url": mr_url, "confidence": fix_result.get("confidence"),
            "vulnerabilities": security.get("vulnerabilities", []),
            "secrets_found": security.get("secrets_found", []),
            "optimizer_suggestions": [{"title": s["title"], "impact": s["impact"], "estimated_saving": s["estimated_saving"]} for s in optimizer_suggestions],
            "from_cache": fix_result.get("from_cache", False),
        }
        fix_statuses[pipeline_id] = final
        save_fix(final)

    except Exception as e:
        print(f"[GitLab Agent] Error: {e}")
        fix_statuses[pipeline_id] = {"pipeline_id": pipeline_id, "status": "error", "root_cause": str(e)}
        save_fix({"pipeline_id": pipeline_id, "status": "error", "root_cause": str(e)})


async def run_github_agent(owner: str, repo: str, run_id: str, token: str):
    try:
        github = GitHubAPI(token=token)
        parser = LogParser()
        generator = FixGenerator()
        scanner = SecurityScanner()
        optimizer = PipelineOptimizer()

        logs = await github.get_failed_job_logs(owner, repo, run_id)
        ci_config = await github.get_ci_config(owner, repo)
        parsed = parser.parse(logs)

        _update_status(run_id, {"status": "generating_fix", "root_cause": parsed.get("root_cause"), "platform": "github"})

        cached = find_similar_fix(parsed.get("pattern_name", ""))
        fix_result = cached if cached else await generator.generate_fix(logs=logs, ci_config=ci_config, parsed_error=parsed, project_id=f"{owner}/{repo}")

        security = scanner.scan_all(logs, fix_result.get("file_changes", []))
        optimizer_suggestions = optimizer.analyze(ci_config, logs)

        _update_status(run_id, {"status": "creating_mr"})

        branch_name = f"fix/ci-run-{run_id}"
        pr_url = await github.create_fix_pr(
            owner=owner, repo=repo, branch_name=branch_name,
            file_changes=fix_result.get("file_changes", []),
            title=f"fix: {fix_result.get('description', 'auto CI fix')} [auto-fix]",
            description=_build_mr_description(parsed, fix_result, security, optimizer_suggestions),
            base_branch="main",
        )

        final = {
            "pipeline_id": run_id, "project_id": f"{owner}/{repo}", "platform": "github",
            "status": "mr_created", "root_cause": parsed.get("root_cause"),
            "fix_description": fix_result.get("description"),
            "explain_text": fix_result.get("explanation"),
            "mr_url": pr_url, "confidence": fix_result.get("confidence"),
            "vulnerabilities": security.get("vulnerabilities", []),
            "secrets_found": security.get("secrets_found", []),
            "optimizer_suggestions": [{"title": s["title"], "impact": s["impact"], "estimated_saving": s["estimated_saving"]} for s in optimizer_suggestions],
        }
        fix_statuses[run_id] = final
        save_fix(final)

    except Exception as e:
        print(f"[GitHub Agent] Error: {e}")
        fix_statuses[run_id] = {"pipeline_id": run_id, "status": "error", "root_cause": str(e), "platform": "github"}


def _update_status(pipeline_id: str, updates: dict):
    if pipeline_id in fix_statuses:
        fix_statuses[pipeline_id].update(updates)
    else:
        fix_statuses[pipeline_id] = updates


def _build_mr_description(parsed: dict, fix_result: dict, security: dict, optimizer: list) -> str:
    vuln_section = ""
    if security.get("vulnerabilities"):
        vuln_section = "\n### 🔒 Vulnerabilities Found\n"
        for v in security["vulnerabilities"]:
            vuln_section += f"- **{v['package']}** {v['current_version']}: {v['cve']} ({v['severity']}) — {v['description']}\n"

    secret_section = ""
    if security.get("secrets_found"):
        secret_section = "\n### ⚠️ Secrets Detected in Logs\n"
        for s in security["secrets_found"]:
            secret_section += f"- **{s['type']}** found in `{s['source']}` (line {s['line']}) — {s['recommendation']}\n"

    optimizer_section = ""
    if optimizer:
        optimizer_section = "\n### ⚡ Optimization Suggestions\n"
        for o in optimizer[:3]:
            optimizer_section += f"- **{o['title']}** (impact: {o['impact']}) — saves {o['estimated_saving']}\n"

    return f"""## 🤖 Auto-fix by Fix My CI Agent

### Root Cause
{parsed.get('root_cause', 'Unknown')}

### Fix Applied
{fix_result.get('description', 'See diff')}

### Explanation
{fix_result.get('explanation', '')}

### Confidence
{(fix_result.get('confidence') or 0) * 100:.0f}%
{vuln_section}{secret_section}{optimizer_section}
---
*Auto-generated by [Fix My CI](https://github.com/SamarpitaBDas/fix-my-ci). Please review before merging.*
"""


if __name__ == "__main__":
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=True)
