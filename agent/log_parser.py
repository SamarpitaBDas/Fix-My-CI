import re
from typing import Optional


# Known error patterns with instant fixes (no LLM needed)
KNOWN_PATTERNS = [
    {
        "name": "missing_python_package",
        "pattern": r"ModuleNotFoundError: No module named '([^']+)'",
        "root_cause_template": "Missing Python package: {0}",
        "fix_hint": "pip install {0}",
        "category": "dependency",
    },
    {
        "name": "pip_version_conflict",
        "pattern": r"ERROR: No matching distribution found for ([^\s]+)",
        "root_cause_template": "Incompatible package version: {0}",
        "fix_hint": "Update version pin for {0}",
        "category": "dependency",
    },
    {
        "name": "pip_python_requires",
        "pattern": r"requires python_requires '([^']+)'",
        "root_cause_template": "Package incompatible with current Python: requires {0}",
        "fix_hint": "Upgrade package or change Python version",
        "category": "dependency",
    },
    {
        "name": "npm_missing_package",
        "pattern": r"Cannot find module '([^']+)'",
        "root_cause_template": "Missing npm package: {0}",
        "fix_hint": "npm install {0}",
        "category": "dependency",
    },
    {
        "name": "node_version",
        "pattern": r"error node: The engine \"node\" is incompatible with this module",
        "root_cause_template": "Node.js version incompatibility",
        "fix_hint": "Update .nvmrc or node version in .gitlab-ci.yml",
        "category": "environment",
    },
    {
        "name": "docker_not_found",
        "pattern": r"docker: command not found",
        "root_cause_template": "Docker not available in CI runner",
        "fix_hint": "Add 'docker:dind' service or use a Docker-enabled runner",
        "category": "environment",
    },
    {
        "name": "env_var_missing",
        "pattern": r"(?:KeyError|undefined variable|NameError).*['\"]([A-Z_]{3,})['\"]",
        "root_cause_template": "Missing environment variable: {0}",
        "fix_hint": "Add {0} to CI/CD variables in GitLab settings",
        "category": "environment",
    },
    {
        "name": "port_in_use",
        "pattern": r"address already in use.*:(\d+)",
        "root_cause_template": "Port {0} already in use",
        "fix_hint": "Kill process on port {0} or change port in config",
        "category": "environment",
    },
    {
        "name": "permission_denied",
        "pattern": r"Permission denied.*'([^']+)'",
        "root_cause_template": "Permission denied: {0}",
        "fix_hint": "Add chmod +x {0} to before_script",
        "category": "permissions",
    },
    {
        "name": "test_failure",
        "pattern": r"(\d+) (?:test|spec)s? failed",
        "root_cause_template": "{0} test(s) failed",
        "fix_hint": "Review failing tests — send to LLM for analysis",
        "category": "tests",
    },
    {
        "name": "out_of_memory",
        "pattern": r"(?:Out of memory|OOMKilled|Killed)",
        "root_cause_template": "Runner ran out of memory",
        "fix_hint": "Increase runner memory or reduce parallel jobs",
        "category": "resources",
    },
    {
        "name": "ssh_key_missing",
        "pattern": r"(?:Host key verification failed|Permission denied \(publickey\))",
        "root_cause_template": "SSH authentication failed",
        "fix_hint": "Add SSH key to CI/CD variables and configure known_hosts",
        "category": "auth",
    },
    {
        "name": "registry_auth",
        "pattern": r"(?:unauthorized: authentication required|403 Forbidden).*registry",
        "root_cause_template": "Docker registry authentication failed",
        "fix_hint": "Add CI_REGISTRY_USER and CI_REGISTRY_PASSWORD to CI variables",
        "category": "auth",
    },
]


class LogParser:
    """
    Extracts structured error information from raw CI job logs.
    Uses pattern matching for known errors (fast path),
    and returns raw context for LLM analysis (slow path).
    """

    def parse(self, raw_logs: str) -> dict:
        """
        Main entry point. Returns a structured dict with:
        - root_cause: human-readable description
        - category: dependency | environment | tests | permissions | auth | resources | unknown
        - fix_hint: quick suggestion (may be empty for LLM)
        - error_lines: the specific lines that triggered the match
        - known_pattern: True if matched a known pattern (instant fix possible)
        - raw_context: trimmed log snippet for LLM prompt
        """
        if not raw_logs:
            return self._unknown("No logs available")

        # Try known patterns first
        for pattern_def in KNOWN_PATTERNS:
            match = re.search(pattern_def["pattern"], raw_logs, re.IGNORECASE)
            if match:
                groups = match.groups()
                root_cause = pattern_def["root_cause_template"].format(*groups) if groups else pattern_def["root_cause_template"]
                fix_hint = pattern_def["fix_hint"].format(*groups) if groups else pattern_def["fix_hint"]
                return {
                    "root_cause": root_cause,
                    "category": pattern_def["category"],
                    "fix_hint": fix_hint,
                    "error_lines": self._extract_error_lines(raw_logs),
                    "known_pattern": True,
                    "pattern_name": pattern_def["name"],
                    "raw_context": self._trim_logs(raw_logs),
                }

        # Unknown — return trimmed logs for LLM
        error_lines = self._extract_error_lines(raw_logs)
        root_cause = error_lines[0] if error_lines else "Unknown CI failure"

        return {
            "root_cause": root_cause,
            "category": "unknown",
            "fix_hint": "",
            "error_lines": error_lines,
            "known_pattern": False,
            "pattern_name": None,
            "raw_context": self._trim_logs(raw_logs),
        }

    def _extract_error_lines(self, logs: str) -> list[str]:
        """Pull lines containing ERROR, FATAL, Exception, or 'exit code'."""
        error_lines = []
        for line in logs.splitlines():
            line = line.strip()
            if not line:
                continue
            lower = line.lower()
            if any(kw in lower for kw in ["error", "fatal", "exception", "traceback", "exit code 1", "failed"]):
                error_lines.append(line)
        return error_lines[:10]  # Cap at 10

    def _trim_logs(self, logs: str, max_chars: int = 4000) -> str:
        """
        Return the last max_chars of logs — the tail usually has the error.
        """
        if len(logs) <= max_chars:
            return logs
        return "...[truncated]...\n" + logs[-max_chars:]

    def _unknown(self, reason: str) -> dict:
        return {
            "root_cause": reason,
            "category": "unknown",
            "fix_hint": "",
            "error_lines": [],
            "known_pattern": False,
            "pattern_name": None,
            "raw_context": "",
        }
