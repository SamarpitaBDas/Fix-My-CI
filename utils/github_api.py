import aiohttp
import base64
from typing import Optional


class GitHubAPI:
    """
    Async wrapper around the GitHub REST API v3.
    Mirrors the interface of GitLabAPI so FixGenerator works with both.
    Handles: workflow runs, job logs, file commits, pull requests.
    """

    def __init__(self, token: str = "", base_url: str = "https://api.github.com"):
        self.token = token
        self.base_url = base_url.rstrip("/")

    @property
    def _headers(self) -> dict:
        return {
            "Authorization": f"Bearer {self.token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }

    async def get(self, path: str) -> dict | list:
        url = f"{self.base_url}{path}"
        async with aiohttp.ClientSession() as session:
            async with session.get(url, headers=self._headers) as resp:
                resp.raise_for_status()
                return await resp.json()

    async def get_raw(self, url: str) -> str:
        async with aiohttp.ClientSession() as session:
            async with session.get(url, headers=self._headers) as resp:
                resp.raise_for_status()
                return await resp.text()

    async def post(self, path: str, body: dict) -> dict:
        url = f"{self.base_url}{path}"
        async with aiohttp.ClientSession() as session:
            async with session.post(url, headers=self._headers, json=body) as resp:
                resp.raise_for_status()
                return await resp.json()

    async def patch(self, path: str, body: dict) -> dict:
        url = f"{self.base_url}{path}"
        async with aiohttp.ClientSession() as session:
            async with session.patch(url, headers=self._headers, json=body) as resp:
                resp.raise_for_status()
                return await resp.json()

    async def put(self, path: str, body: dict) -> dict:
        url = f"{self.base_url}{path}"
        async with aiohttp.ClientSession() as session:
            async with session.put(url, headers=self._headers, json=body) as resp:
                resp.raise_for_status()
                return await resp.json()

    async def get_workflow_run(self, owner: str, repo: str, run_id: str) -> dict:
        return await self.get(f"/repos/{owner}/{repo}/actions/runs/{run_id}")

    async def get_failed_job_logs(self, owner: str, repo: str, run_id: str) -> str:
        jobs = await self.get(f"/repos/{owner}/{repo}/actions/runs/{run_id}/jobs")
        failed_jobs = [j for j in jobs.get("jobs", []) if j.get("conclusion") == "failure"]

        all_logs = []
        for job in failed_jobs[:3]:
            job_id = job["id"]
            job_name = job["name"]
            try:
                log_url_resp = await self.get(f"/repos/{owner}/{repo}/actions/jobs/{job_id}/logs")
                log_text = await self.get_raw(str(log_url_resp))
                all_logs.append(f"=== Job: {job_name} ===\n{log_text}")
            except Exception as e:
                all_logs.append(f"=== Job: {job_name} (could not fetch logs: {e}) ===")

        return "\n\n".join(all_logs)

    async def get_ci_config(self, owner: str, repo: str, ref: str = "main") -> str:
        """Fetch .github/workflows/*.yml — returns the first workflow file found."""
        try:
            files = await self.get(f"/repos/{owner}/{repo}/contents/.github/workflows?ref={ref}")
            yml_files = [f for f in files if f["name"].endswith(".yml") or f["name"].endswith(".yaml")]
            if not yml_files:
                return ""
            file_data = await self.get(f"/repos/{owner}/{repo}/contents/{yml_files[0]['path']}?ref={ref}")
            return base64.b64decode(file_data["content"]).decode("utf-8")
        except Exception as e:
            print(f"[GitHubAPI] Could not fetch workflow: {e}")
            return ""

    async def get_file_sha(self, owner: str, repo: str, path: str, branch: str) -> Optional[str]:
        try:
            data = await self.get(f"/repos/{owner}/{repo}/contents/{path}?ref={branch}")
            return data.get("sha")
        except Exception:
            return None

    async def create_branch(self, owner: str, repo: str, branch_name: str, from_ref: str = "main") -> dict:
        ref_data = await self.get(f"/repos/{owner}/{repo}/git/ref/heads/{from_ref}")
        sha = ref_data["object"]["sha"]
        return await self.post(f"/repos/{owner}/{repo}/git/refs", {
            "ref": f"refs/heads/{branch_name}",
            "sha": sha,
        })

    async def update_file(
        self,
        owner: str,
        repo: str,
        path: str,
        content: str,
        branch: str,
        commit_message: str,
    ) -> dict:
        sha = await self.get_file_sha(owner, repo, path, branch)
        body = {
            "message": commit_message,
            "content": base64.b64encode(content.encode()).decode(),
            "branch": branch,
        }
        if sha:
            body["sha"] = sha
        return await self.put(f"/repos/{owner}/{repo}/contents/{path}", body)

    async def create_pull_request(
        self,
        owner: str,
        repo: str,
        head: str,
        base: str,
        title: str,
        body: str,
    ) -> dict:
        return await self.post(f"/repos/{owner}/{repo}/pulls", {
            "title": title,
            "body": body,
            "head": head,
            "base": base,
        })

    async def create_fix_pr(
        self,
        owner: str,
        repo: str,
        branch_name: str,
        file_changes: list[dict],
        title: str,
        description: str,
        base_branch: str = "main",
    ) -> str:
        """
        Full workflow: create branch → commit changes → open PR.
        Returns the PR HTML URL.
        """
        await self.create_branch(owner, repo, branch_name, from_ref=base_branch)

        for change in file_changes:
            await self.update_file(
                owner=owner,
                repo=repo,
                path=change["path"],
                content=change["content"],
                branch=branch_name,
                commit_message=f"fix: auto-fix CI for {change['path']}",
            )

        pr = await self.create_pull_request(
            owner=owner,
            repo=repo,
            head=branch_name,
            base=base_branch,
            title=title,
            body=description,
        )
        return pr.get("html_url", "")

    async def rerun_failed_jobs(self, owner: str, repo: str, run_id: str) -> dict:
        """Retry failed jobs in a workflow run."""
        return await self.post(
            f"/repos/{owner}/{repo}/actions/runs/{run_id}/rerun-failed-jobs", {}
        )
