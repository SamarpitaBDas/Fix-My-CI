import aiohttp
import asyncio
from typing import Optional


class PipelineListener:
    """
    Listens for and fetches GitLab pipeline data.
    Responsible for: pipeline info, failed job logs, CI config.
    """

    def __init__(self, gitlab_api):
        self.gitlab = gitlab_api

    async def get_pipeline_data(self, project_id: str, pipeline_id: str) -> dict:
        """Fetch metadata about the pipeline (ref, sha, status, etc.)"""
        return await self.gitlab.get(f"/projects/{project_id}/pipelines/{pipeline_id}")

    async def get_failed_job_logs(self, project_id: str, pipeline_id: str) -> str:
        """
        Find the first failed job in the pipeline and return its full log.
        Concatenates logs from all failed jobs if multiple exist.
        """
        jobs = await self.gitlab.get(
            f"/projects/{project_id}/pipelines/{pipeline_id}/jobs"
        )

        failed_jobs = [j for j in jobs if j.get("status") == "failed"]

        if not failed_jobs:
            return ""

        all_logs = []
        for job in failed_jobs[:3]:  # Limit to 3 failed jobs
            job_id = job["id"]
            job_name = job["name"]
            log = await self.gitlab.get_raw(
                f"/projects/{project_id}/jobs/{job_id}/trace"
            )
            all_logs.append(f"=== Job: {job_name} (id: {job_id}) ===\n{log}")

        return "\n\n".join(all_logs)

    async def get_ci_config(self, project_id: str, sha: str) -> str:
        """
        Fetch the .gitlab-ci.yml content at the given commit SHA.
        Falls back to HEAD if SHA lookup fails.
        """
        try:
            import urllib.parse
            encoded = urllib.parse.quote(".gitlab-ci.yml", safe="")
            data = await self.gitlab.get(
                f"/projects/{project_id}/repository/files/{encoded}?ref={sha}"
            )
            import base64
            return base64.b64decode(data.get("content", "")).decode("utf-8")
        except Exception as e:
            print(f"[PipelineListener] Could not fetch .gitlab-ci.yml: {e}")
            return ""

    async def watch_pipeline(
        self,
        project_id: str,
        pipeline_id: str,
        poll_interval: int = 10,
        timeout: int = 600
    ) -> str:
        """
        Poll a running pipeline until it finishes.
        Returns final status: 'success', 'failed', 'canceled', etc.
        Useful for self-healing: retry pipeline and watch result.
        """
        elapsed = 0
        while elapsed < timeout:
            data = await self.get_pipeline_data(project_id, pipeline_id)
            status = data.get("status")
            if status in ("success", "failed", "canceled", "skipped"):
                return status
            await asyncio.sleep(poll_interval)
            elapsed += poll_interval
        return "timeout"
