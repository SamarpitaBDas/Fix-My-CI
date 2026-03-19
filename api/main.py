from fastapi import FastAPI, HTTPException, BackgroundTasks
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
from utils.gitlab_api import GitLabAPI

app = FastAPI(title="Fix My CI", version="1.0.0")

# Mount assets folder
if os.path.exists("assets"):
    app.mount("/assets", StaticFiles(directory="assets"), name="assets")

# Mount frontend static files (only if directory exists)
if os.path.exists("frontend/static"):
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


class FixStatus(BaseModel):
    pipeline_id: str
    status: str
    root_cause: Optional[str] = None
    fix_description: Optional[str] = None
    mr_url: Optional[str] = None
    confidence: Optional[float] = None


# In-memory store for demo (use Redis/DB in production)
fix_statuses: dict[str, FixStatus] = {}


@app.get("/", response_class=HTMLResponse)
async def root():
    with open("frontend/index.html", encoding="utf-8") as f:
        return f.read()


@app.post("/webhook/gitlab")
async def gitlab_webhook(payload: WebhookPayload, background_tasks: BackgroundTasks):
    """
    Receives GitLab pipeline failure webhooks and kicks off the fix agent.
    Configure in GitLab: Settings > Webhooks > Pipeline events
    """
    if payload.object_kind != "pipeline":
        return {"status": "ignored", "reason": "not a pipeline event"}

    attrs = payload.object_attributes
    if attrs.get("status") != "failed":
        return {"status": "ignored", "reason": "pipeline not failed"}

    pipeline_id = str(attrs.get("id"))
    project_id = str(payload.project.get("id"))

    fix_statuses[pipeline_id] = FixStatus(
        pipeline_id=pipeline_id,
        status="analyzing"
    )

    background_tasks.add_task(run_fix_agent, project_id, pipeline_id)

    return {"status": "accepted", "pipeline_id": pipeline_id, "message": "Fix agent started"}


@app.post("/fix/manual")
async def manual_fix(request: ManualFixRequest, background_tasks: BackgroundTasks):
    """Trigger a fix manually by providing pipeline details."""
    fix_statuses[request.pipeline_id] = FixStatus(
        pipeline_id=request.pipeline_id,
        status="analyzing"
    )

    background_tasks.add_task(
        run_fix_agent,
        request.project_id,
        request.pipeline_id,
        request.gitlab_token,
        request.gitlab_url
    )

    return {"status": "accepted", "pipeline_id": request.pipeline_id}


@app.get("/fix/status/{pipeline_id}")
async def get_fix_status(pipeline_id: str):
    """Poll for the fix status of a given pipeline."""
    if pipeline_id not in fix_statuses:
        raise HTTPException(status_code=404, detail="Pipeline not found")
    return fix_statuses[pipeline_id]


@app.get("/fix/all")
async def get_all_fixes():
    """Get all tracked pipeline fix statuses."""
    return list(fix_statuses.values())


@app.get("/health")
async def health():
    return {"status": "ok", "service": "fix-my-ci"}


async def run_fix_agent(
    project_id: str,
    pipeline_id: str,
    gitlab_token: str = None,
    gitlab_url: str = "https://gitlab.com"
):
    """Core agent workflow: fetch → parse → fix → MR"""
    try:
        token = gitlab_token or os.getenv("GITLAB_TOKEN", "")
        gitlab = GitLabAPI(gitlab_url, token)
        listener = PipelineListener(gitlab)
        parser = LogParser()
        generator = FixGenerator()

        # Step 1: Fetch pipeline data and logs
        print(f"[Agent] Fetching logs for pipeline {pipeline_id}...")
        pipeline_data = await listener.get_pipeline_data(project_id, pipeline_id)
        logs = await listener.get_failed_job_logs(project_id, pipeline_id)
        ci_config = await listener.get_ci_config(project_id, pipeline_data.get("sha", ""))

        # Step 2: Parse the error
        print(f"[Agent] Parsing error from logs...")
        parsed = parser.parse(logs)

        fix_statuses[pipeline_id] = FixStatus(
            pipeline_id=pipeline_id,
            status="generating_fix",
            root_cause=parsed.get("root_cause")
        )

        # Step 3: Generate fix
        print(f"[Agent] Generating fix...")
        fix_result = await generator.generate_fix(
            logs=logs,
            ci_config=ci_config,
            parsed_error=parsed,
            project_id=project_id
        )

        fix_statuses[pipeline_id] = FixStatus(
            pipeline_id=pipeline_id,
            status="creating_mr",
            root_cause=parsed.get("root_cause"),
            fix_description=fix_result.get("description"),
            confidence=fix_result.get("confidence")
        )

        # Step 4: Create MR with the fix
        print(f"[Agent] Creating merge request...")
        branch_name = f"fix/ci-pipeline-{pipeline_id}"
        mr_url = await gitlab.create_fix_mr(
            project_id=project_id,
            branch_name=branch_name,
            file_changes=fix_result.get("file_changes", []),
            title=f"fix: {fix_result.get('description', 'auto CI fix')} [auto-fix]",
            description=build_mr_description(parsed, fix_result),
            source_branch=pipeline_data.get("ref", "main")
        )

        fix_statuses[pipeline_id] = FixStatus(
            pipeline_id=pipeline_id,
            status="mr_created",
            root_cause=parsed.get("root_cause"),
            fix_description=fix_result.get("description"),
            mr_url=mr_url,
            confidence=fix_result.get("confidence")
        )

        print(f"[Agent] Done! MR created: {mr_url}")

    except Exception as e:
        print(f"[Agent] Error: {e}")
        fix_statuses[pipeline_id] = FixStatus(
            pipeline_id=pipeline_id,
            status="error",
            root_cause=str(e)
        )


def build_mr_description(parsed: dict, fix_result: dict) -> str:
    return f"""## 🤖 Auto-fix by Fix My CI Agent

### Root Cause
{parsed.get('root_cause', 'Unknown')}

### Fix Applied
{fix_result.get('description', 'See diff below')}

### Confidence
{fix_result.get('confidence', 0) * 100:.0f}%

---
*This MR was automatically generated by the Fix My CI agent.*
*Please review the changes before merging.*
"""


if __name__ == "__main__":
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=True)
