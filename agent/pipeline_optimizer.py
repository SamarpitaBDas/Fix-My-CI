import re
from typing import Optional


class PipelineOptimizer:
    """
    Analyzes .gitlab-ci.yml and CI logs to suggest performance improvements.
    Targets: caching, parallelization, redundant steps, image optimization.
    """

    def analyze(self, ci_config: str, logs: str) -> list[dict]:
        suggestions = []

        if not ci_config:
            return suggestions

        suggestions += self._check_missing_cache(ci_config, logs)
        suggestions += self._check_image_optimization(ci_config)
        suggestions += self._check_redundant_installs(ci_config)
        suggestions += self._check_missing_parallel(ci_config)
        suggestions += self._check_artifacts(ci_config)
        suggestions += self._check_slow_installs(logs)

        return suggestions

    def apply_optimizations(self, ci_config: str, suggestions: list[dict]) -> Optional[str]:
        """
        Auto-apply safe optimizations to .gitlab-ci.yml.
        Returns updated config or None if no changes made.
        """
        updated = ci_config
        changed = False

        for s in suggestions:
            if s.get("auto_fix") and s.get("patch"):
                updated = s["patch"](updated)
                changed = True

        return updated if changed else None

    def _check_missing_cache(self, ci_config: str, logs: str) -> list[dict]:
        results = []

        pip_in_script = "pip install" in ci_config
        cache_defined = "cache:" in ci_config
        pip_cache_key = ".cache/pip" in ci_config or "pip cache" in ci_config.lower()

        if pip_in_script and not cache_defined:
            slow_install = self._detect_slow_install(logs, "pip")
            results.append({
                "type": "missing_pip_cache",
                "title": "No pip cache configured",
                "description": "pip install runs from scratch on every job." + (f" Detected install time: ~{slow_install}s." if slow_install else ""),
                "impact": "high",
                "estimated_saving": "1-3 min per pipeline",
                "suggestion": "Add a pip cache block to .gitlab-ci.yml",
                "code": """cache:
  paths:
    - .cache/pip
  key: "$CI_COMMIT_REF_SLUG"

variables:
  PIP_CACHE_DIR: "$CI_PROJECT_DIR/.cache/pip"
""",
                "auto_fix": True,
                "patch": lambda cfg: self._inject_cache_pip(cfg),
            })

        npm_in_script = "npm install" in ci_config or "npm ci" in ci_config
        npm_cache = "node_modules" in ci_config or ".npm" in ci_config

        if npm_in_script and not npm_cache:
            results.append({
                "type": "missing_npm_cache",
                "title": "No npm cache configured",
                "description": "npm install downloads packages fresh every run.",
                "impact": "high",
                "estimated_saving": "1-4 min per pipeline",
                "suggestion": "Cache node_modules or .npm directory",
                "code": """cache:
  paths:
    - node_modules/
  key:
    files:
      - package-lock.json
""",
                "auto_fix": False,
            })

        return results

    def _check_image_optimization(self, ci_config: str) -> list[dict]:
        results = []
        heavy_images = {
            "ubuntu:latest": "python:3.11-slim",
            "ubuntu:22.04": "python:3.11-slim",
            "python:3.11": "python:3.11-slim",
            "python:3.10": "python:3.10-slim",
            "node:18": "node:18-alpine",
            "node:20": "node:20-alpine",
        }
        for heavy, slim in heavy_images.items():
            if heavy in ci_config:
                results.append({
                    "type": "heavy_image",
                    "title": f"Using large base image: {heavy}",
                    "description": f"{heavy} is significantly larger than needed for most CI tasks.",
                    "impact": "medium",
                    "estimated_saving": "30-90s pull time per job",
                    "suggestion": f"Switch to {slim} — same functionality, much smaller",
                    "code": f"image: {slim}",
                    "auto_fix": False,
                })
        return results

    def _check_redundant_installs(self, ci_config: str) -> list[dict]:
        results = []
        pip_count = ci_config.count("pip install")
        if pip_count >= 3:
            results.append({
                "type": "redundant_pip_install",
                "title": f"pip install called {pip_count} times across jobs",
                "description": "Installing dependencies in every job wastes time. Use artifacts or caching to share installed packages.",
                "impact": "high",
                "estimated_saving": f"~{pip_count - 1} min per pipeline",
                "suggestion": "Install once in a dedicated job, share via artifacts or cache",
                "code": """install:
  stage: install
  script:
    - pip install -r requirements.txt
  artifacts:
    paths:
      - venv/
""",
                "auto_fix": False,
            })
        return results

    def _check_missing_parallel(self, ci_config: str) -> list[dict]:
        results = []
        test_count = len(re.findall(r"^\s*(test|spec|unit|integration)[^:]*:", ci_config, re.MULTILINE | re.IGNORECASE))
        if test_count == 1 and ("pytest" in ci_config or "jest" in ci_config):
            results.append({
                "type": "missing_parallel",
                "title": "Tests not parallelized",
                "description": "Running all tests in a single job is slower than splitting them.",
                "impact": "medium",
                "estimated_saving": "Depends on test count — can halve test time",
                "suggestion": "Use parallel: N to split test suite across runners",
                "code": """test:
  parallel: 4
  script:
    - pytest tests/ --splits $CI_NODE_TOTAL --group $CI_NODE_INDEX
""",
                "auto_fix": False,
            })
        return results

    def _check_artifacts(self, ci_config: str) -> list[dict]:
        results = []
        if "artifacts:" in ci_config and "expire_in:" not in ci_config:
            results.append({
                "type": "artifacts_no_expiry",
                "title": "Artifacts have no expiry set",
                "description": "Artifacts without expiry accumulate and consume storage quota.",
                "impact": "low",
                "estimated_saving": "Reduces storage usage",
                "suggestion": "Add expire_in to all artifact blocks",
                "code": """artifacts:
  expire_in: 1 week
""",
                "auto_fix": False,
            })
        return results

    def _check_slow_installs(self, logs: str) -> list[dict]:
        results = []
        match = re.search(r"Downloading .+ \((\d+\.\d+) MB\)", logs)
        if match:
            size_mb = float(match.group(1))
            if size_mb > 50:
                results.append({
                    "type": "large_download",
                    "title": f"Large package download detected ({size_mb:.0f} MB)",
                    "description": "A package over 50MB is being downloaded every run. Caching will help significantly.",
                    "impact": "high",
                    "estimated_saving": "2-5 min per pipeline",
                    "suggestion": "Enable dependency caching (see missing cache suggestion above)",
                    "code": "",
                    "auto_fix": False,
                })
        return results

    def _detect_slow_install(self, logs: str, tool: str) -> Optional[int]:
        patterns = {
            "pip": r"Successfully installed.+in (\d+)s",
            "npm": r"added \d+ packages? in (\d+)s",
        }
        if tool in patterns:
            match = re.search(patterns[tool], logs)
            if match:
                return int(match.group(1))
        return None

    def _inject_cache_pip(self, cfg: str) -> str:
        cache_block = """
cache:
  paths:
    - .cache/pip
  key: "$CI_COMMIT_REF_SLUG"

variables:
  PIP_CACHE_DIR: "$CI_PROJECT_DIR/.cache/pip"

"""
        if "stages:" in cfg:
            return cfg.replace("stages:", cache_block + "stages:", 1)
        return cache_block + cfg
