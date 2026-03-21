import os
import json
import re
import aiohttp
from typing import Optional


ANTHROPIC_API_URL = "https://api.anthropic.com/v1/messages"
OPENROUTER_API_URL = "https://openrouter.ai/api/v1/chat/completions"


class FixGenerator:
    """
    Sends CI failure context to an LLM and parses the returned fix.
    Supports Claude (Anthropic) and OpenRouter (free models).
    Set ANTHROPIC_API_KEY or OPENROUTER_API_KEY in your environment.
    """

    def __init__(self):
        self.anthropic_key = os.getenv("ANTHROPIC_API_KEY", "")
        self.openrouter_key = os.getenv("OPENROUTER_API_KEY", "")

        if self.anthropic_key:
            self.provider = "anthropic"
        elif self.openrouter_key:
            self.provider = "openrouter"
        else:
            self.provider = "mock"  # Demo mode — returns a canned response
            print("[FixGenerator] No API key found. Running in mock/demo mode.")

    async def generate_fix(
        self,
        logs: str,
        ci_config: str,
        parsed_error: dict,
        project_id: str,
    ) -> dict:
        """
        Main entry point. Returns:
        {
          description: str,         # Short description of the fix
          confidence: float,        # 0.0 - 1.0
          file_changes: [           # List of file patches to apply
            { path: str, content: str, change_type: "modify" | "create" }
          ],
          explanation: str,         # Longer human-readable explanation
        }
        """

        # Fast path: known pattern with a clear fix hint
        if parsed_error.get("known_pattern") and parsed_error.get("fix_hint"):
            fast_result = self._apply_known_fix(parsed_error, ci_config)
            if fast_result:
                return fast_result

        # Slow path: LLM
        prompt = self._build_prompt(logs, ci_config, parsed_error)
        raw_response = await self._call_llm(prompt)
        return self._parse_llm_response(raw_response, parsed_error)

    def _apply_known_fix(self, parsed_error: dict, ci_config: str) -> Optional[dict]:
        """
        Apply instant fixes for well-known patterns without LLM.
        Returns None if can't handle, so caller falls back to LLM.
        """
        pattern = parsed_error.get("pattern_name", "")
        hint = parsed_error.get("fix_hint", "")

        if pattern == "missing_python_package":
            pkg = re.search(r"pip install (.+)", hint)
            if pkg:
                pkg_name = pkg.group(1)
                if "before_script" in ci_config:
                    new_config = ci_config.replace(
                        "before_script:",
                        f"before_script:\n  - pip install {pkg_name}"
                    )
                else:
                    new_config = f"before_script:\n  - pip install {pkg_name}\n\n" + ci_config

                return {
                    "description": f"Add missing pip package: {pkg_name}",
                    "confidence": 0.92,
                    "file_changes": [{"path": ".gitlab-ci.yml", "content": new_config, "change_type": "modify"}],
                    "explanation": f"The pipeline failed because '{pkg_name}' is not installed. Added 'pip install {pkg_name}' to before_script.",
                }

        if pattern == "permission_denied":
            return {
                "description": "Add chmod +x to before_script",
                "confidence": 0.88,
                "file_changes": [{"path": ".gitlab-ci.yml", "content": ci_config, "change_type": "modify"}],
                "explanation": hint,
            }

        return None  # Fall through to LLM

    def _build_prompt(self, logs: str, ci_config: str, parsed_error: dict) -> str:
        with open(os.path.join(os.path.dirname(__file__), "../prompts/fix_ci_prompt.txt")) as f:
            template = f.read()

        return template.format(
            logs=parsed_error.get("raw_context", logs)[:3000],
            ci_config=ci_config[:2000] if ci_config else "(not available)",
            root_cause=parsed_error.get("root_cause", "Unknown"),
            category=parsed_error.get("category", "unknown"),
            error_lines="\n".join(parsed_error.get("error_lines", [])),
        )

    async def _call_llm(self, prompt: str) -> str:
        if self.provider == "anthropic":
            return await self._call_anthropic(prompt)
        elif self.provider == "openrouter":
            return await self._call_openrouter(prompt)
        else:
            return self._mock_response()

    async def _call_anthropic(self, prompt: str) -> str:
        headers = {
            "x-api-key": self.anthropic_key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        }
        body = {
            "model": "claude-opus-4-5",
            "max_tokens": 1500,
            "messages": [{"role": "user", "content": prompt}],
        }
        async with aiohttp.ClientSession() as session:
            async with session.post(ANTHROPIC_API_URL, headers=headers, json=body) as resp:
                data = await resp.json()
                return data["content"][0]["text"]

    async def _call_openrouter(self, prompt: str) -> str:
        headers = {
            "Authorization": f"Bearer {self.openrouter_key}",
            "Content-Type": "application/json",
        }
        body = {
            "model": "mistralai/mistral-7b-instruct:free",
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": 1500,
        }
        async with aiohttp.ClientSession() as session:
            async with session.post(OPENROUTER_API_URL, headers=headers, json=body) as resp:
                data = await resp.json()
                # Handle API errors gracefully
                if "choices" not in data:
                    error = data.get("error", {}).get("message", str(data))
                    raise Exception(f"OpenRouter API error: {error}")
                return data["choices"][0]["message"]["content"]

    def _mock_response(self) -> str:
        """Demo response when no API key is configured."""
        return json.dumps({
            "description": "Upgrade pandas to Python 3.11 compatible version",
            "confidence": 0.96,
            "explanation": "The CI runner uses Python 3.11 but requirements.txt pins pandas==1.4.0 which only supports up to Python 3.10. Upgrading to pandas>=2.1.0 resolves the incompatibility.",
            "file_changes": [
                {
                    "path": "requirements.txt",
                    "change_type": "modify",
                    "patch": "- pandas==1.4.0\n+ pandas==2.1.0"
                }
            ]
        })

    def _parse_llm_response(self, raw: str, parsed_error: dict) -> dict:
        """Parse LLM output. Expects JSON but gracefully handles plain text."""
        # Try JSON block first
        json_match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", raw, re.DOTALL)
        if json_match:
            try:
                return json.loads(json_match.group(1))
            except Exception:
                pass

        # Try raw JSON
        try:
            return json.loads(raw)
        except Exception:
            pass

        # Fallback: treat whole response as explanation
        return {
            "description": parsed_error.get("root_cause", "CI fix"),
            "confidence": 0.7,
            "file_changes": [],
            "explanation": raw[:1000],
        }
