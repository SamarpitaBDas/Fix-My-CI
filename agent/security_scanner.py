import re
import aiohttp
import json
import os
from typing import Optional


SECRET_PATTERNS = [
    {"name": "gitlab_token",      "pattern": r"glpat-[A-Za-z0-9_\-]{20,}",          "severity": "critical"},
    {"name": "github_token",      "pattern": r"gh[pousr]_[A-Za-z0-9_]{36,}",         "severity": "critical"},
    {"name": "anthropic_key",     "pattern": r"sk-ant-[A-Za-z0-9\-_]{40,}",          "severity": "critical"},
    {"name": "openai_key",        "pattern": r"sk-[A-Za-z0-9]{48}",                   "severity": "critical"},
    {"name": "openrouter_key",    "pattern": r"sk-or-[A-Za-z0-9\-_]{40,}",           "severity": "critical"},
    {"name": "aws_access_key",    "pattern": r"AKIA[0-9A-Z]{16}",                     "severity": "critical"},
    {"name": "aws_secret",        "pattern": r"(?i)aws.{0,20}secret.{0,20}['\"][0-9a-zA-Z/+]{40}['\"]", "severity": "critical"},
    {"name": "private_key",       "pattern": r"-----BEGIN (RSA |EC |OPENSSH )?PRIVATE KEY-----", "severity": "critical"},
    {"name": "generic_password",  "pattern": r"(?i)(password|passwd|pwd)\s*[:=]\s*['\"]([^'\"]{8,})['\"]", "severity": "high"},
    {"name": "generic_secret",    "pattern": r"(?i)(secret|token|api_key|apikey)\s*[:=]\s*['\"]([^'\"]{8,})['\"]", "severity": "high"},
    {"name": "jwt_token",         "pattern": r"eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}", "severity": "medium"},
    {"name": "connection_string", "pattern": r"(mongodb|postgres|mysql|redis):\/\/[^\s]+:[^\s]+@", "severity": "high"},
]

KNOWN_VULN_PACKAGES = {
    "requests": [{"version_lt": "2.20.0", "cve": "CVE-2018-18074", "severity": "medium", "description": "CRLF injection vulnerability"}],
    "pillow": [{"version_lt": "9.0.0", "cve": "CVE-2022-22817", "severity": "high", "description": "Buffer overflow via crafted image"}],
    "pyyaml": [{"version_lt": "6.0", "cve": "CVE-2020-14343", "severity": "critical", "description": "Arbitrary code execution via YAML"}],
    "urllib3": [{"version_lt": "1.26.5", "cve": "CVE-2021-33503", "severity": "high", "description": "ReDoS via crafted HTTP response"}],
    "cryptography": [{"version_lt": "41.0.0", "cve": "CVE-2023-23931", "severity": "medium", "description": "Memory corruption vulnerability"}],
    "werkzeug": [{"version_lt": "2.3.8", "cve": "CVE-2023-46136", "severity": "high", "description": "Remote code execution via crafted multipart"}],
    "flask": [{"version_lt": "2.3.0", "cve": "CVE-2023-30861", "severity": "high", "description": "Session cookie leakage"}],
    "django": [{"version_lt": "4.2.8", "cve": "CVE-2023-46695", "severity": "high", "description": "Potential DoS via crafted username"}],
    "numpy": [{"version_lt": "1.22.0", "cve": "CVE-2021-41495", "severity": "medium", "description": "Null pointer dereference"}],
    "paramiko": [{"version_lt": "2.10.1", "cve": "CVE-2022-24302", "severity": "medium", "description": "Race condition in private key creation"}],
}


class SecurityScanner:
    """
    Scans for:
    1. Exposed secrets in CI logs and file content
    2. Known vulnerable package versions in requirements files
    """

    def scan_secrets(self, content: str, source: str = "logs") -> list[dict]:
        """Scan text for accidentally exposed secrets."""
        found = []
        for pat in SECRET_PATTERNS:
            matches = re.finditer(pat["pattern"], content)
            for match in matches:
                matched_text = match.group(0)
                redacted = matched_text[:6] + "..." + matched_text[-4:] if len(matched_text) > 12 else "***"
                found.append({
                    "type": pat["name"],
                    "severity": pat["severity"],
                    "source": source,
                    "redacted_value": redacted,
                    "line": content[:match.start()].count("\n") + 1,
                    "recommendation": f"Revoke this {pat['name'].replace('_', ' ')} immediately and rotate it.",
                })
        return found

    def scan_requirements(self, requirements_txt: str) -> list[dict]:
        """Check requirements.txt for known vulnerable package versions."""
        vulns = []
        for line in requirements_txt.splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            match = re.match(r"^([a-zA-Z0-9_\-]+)==([0-9\.]+)", line)
            if not match:
                continue
            pkg = match.group(1).lower()
            version_str = match.group(2)
            if pkg in KNOWN_VULN_PACKAGES:
                for vuln in KNOWN_VULN_PACKAGES[pkg]:
                    if self._version_lt(version_str, vuln["version_lt"]):
                        vulns.append({
                            "package": pkg,
                            "current_version": version_str,
                            "fix_version": vuln["version_lt"],
                            "cve": vuln["cve"],
                            "severity": vuln["severity"],
                            "description": vuln["description"],
                            "recommendation": f"Upgrade {pkg} to >={vuln['version_lt']}",
                        })
        return vulns

    def scan_all(self, logs: str, file_changes: list[dict]) -> dict:
        """Run all scans across logs and changed files."""
        secrets = self.scan_secrets(logs, source="ci_logs")
        vulns = []

        for fc in file_changes:
            path = fc.get("path", "")
            content = fc.get("content", "")
            secrets += self.scan_secrets(content, source=path)
            if "requirements" in path and path.endswith(".txt"):
                vulns += self.scan_requirements(content)

        return {
            "secrets_found": secrets,
            "vulnerabilities": vulns,
            "has_issues": bool(secrets or vulns),
            "critical_count": sum(1 for s in secrets if s["severity"] == "critical") +
                              sum(1 for v in vulns if v["severity"] == "critical"),
        }

    def _version_lt(self, v1: str, v2: str) -> bool:
        """Compare version strings. Returns True if v1 < v2."""
        try:
            v1_parts = [int(x) for x in v1.split(".")]
            v2_parts = [int(x) for x in v2.split(".")]
            for a, b in zip(v1_parts, v2_parts):
                if a < b:
                    return True
                if a > b:
                    return False
            return len(v1_parts) < len(v2_parts)
        except Exception:
            return False
