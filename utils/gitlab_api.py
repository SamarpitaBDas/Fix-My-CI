import aiohttp
import base64
from typing import Optional


class GitLabAPI:
    """
    Async wrapper around the GitLab REST API v4.
    Handles auth, pagination, and the operations Fix My CI needs.
    """

    def __init__(self, base_url: str = "https://gitlab.com", token: str = ""):
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.api_base = f"{self.base_url}/api/v4"

    @property
    def _headers(self) -> dict:
        return {
            "PRIVATE-TOKEN": self.token,
            "Content-Type": "application/json",
        }

    async def get(self, path: str) -> dict | list:
        """GET JSON from GitLab API."""
        url = f"{self.api_base}{path}"
        async with aiohttp.ClientSession() as session:
            async with session.get(url, headers=self._headers) as resp:
                resp.raise_for_status()
                return await resp.json()

    async def get_raw(self, path: str) -> str:
        """GET raw text (e.g. job trace logs)."""
        url = f"{self.api_base}{path}"
        async with aiohttp.ClientSession() as session:
            async with session.get(url, headers=self._headers) as resp:
                resp.raise_for_status()
                return await resp.text()

    async def post(self, path: str, body: dict) -> dict:
        """POST JSON to GitLab API."""
        url = f"{self.api_base}{path}"
        async with aiohttp.ClientSession() as session:
            async with session.post(url, headers=self._headers, json=body) as resp:
                resp.raise_for_status()
                return await resp.json()

    async def create_branch(self, project_id: str, branch_name: str, ref: str) -> dict:
        """Create a new branch from ref."""
        return await self.post(
            f"/projects/{project_id}/repository/branches",
            {"branch": branch_name, "ref": ref}
        )

    async def update_file(
        self,
        project_id: str,
        file_path: str,
        content: str,
        branch: str,
        commit_message: str,
    ) -> dict:
        """Commit a file change to a branch."""
        import urllib.parse
        encoded_path = urllib.parse.quote(file_path, safe="")

        # Check if file exists to decide between create and update
        try:
            await self.get(f"/projects/{project_id}/repository/files/{encoded_path}?ref={branch}")
            action = "update"
        except Exception:
            action = "create"

        url = f"{self.api_base}/projects/{project_id}/repository/files/{encoded_path}"
        body = {
            "branch": branch,
            "content": content,
            "commit_message": commit_message,
            "encoding": "text",
        }

        async with aiohttp.ClientSession() as session:
            method = session.put if action == "update" else session.post
            async with method(url, headers=self._headers, json=body) as resp:
                resp.raise_for_status()
                return await resp.json()

    async def create_merge_request(
        self,
        project_id: str,
        source_branch: str,
        target_branch: str,
        title: str,
        description: str,
    ) -> dict:
        """Open a merge request."""
        return await self.post(
            f"/projects/{project_id}/merge_requests",
            {
                "source_branch": source_branch,
                "target_branch": target_branch,
                "title": title,
                "description": description,
                "labels": "auto-fix,ci-fix",
                "remove_source_branch": True,
            }
        )

    async def create_fix_mr(
        self,
        project_id: str,
        branch_name: str,
        file_changes: list[dict],
        title: str,
        description: str,
        source_branch: str = "main",
    ) -> str:
        """
        Full workflow: create branch → commit file changes → open MR.
        Returns the MR web URL.
        """
        # 1. Create fix branch
        await self.create_branch(project_id, branch_name, ref=source_branch)

        # 2. Commit each changed file
        for change in file_changes:
            await self.update_file(
                project_id=project_id,
                file_path=change["path"],
                content=change["content"],
                branch=branch_name,
                commit_message=f"fix: auto-fix CI for {change['path']}",
            )

        # 3. Open MR
        mr = await self.create_merge_request(
            project_id=project_id,
            source_branch=branch_name,
            target_branch=source_branch,
            title=title,
            description=description,
        )

        return mr.get("web_url", "")

    async def retry_pipeline(self, project_id: str, pipeline_id: str) -> dict:
        """Trigger a pipeline retry."""
        return await self.post(
            f"/projects/{project_id}/pipelines/{pipeline_id}/retry", {}
        )

    async def get_project(self, project_id: str) -> dict:
        return await self.get(f"/projects/{project_id}")
