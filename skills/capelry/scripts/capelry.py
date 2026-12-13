#!/usr/bin/env python3
"""Small stdlib-only client for the Capelry capability registry."""

from __future__ import annotations

import argparse
from functools import lru_cache
import hashlib
import io
import json
import os
import re
import shlex
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any, Callable

CAPELRY_SKILL_VERSION = "2.4.0"
DEFAULT_REGISTRY = "https://capelry.com"
SELF_GITHUB_REPOSITORY = "capelry-ai/capelry-skills"
SELF_SOURCE_PATH = "skills/capelry"
SELF_DEFAULT_REF = "main"
API_SEARCH_LIMIT_MIN = 1
API_SEARCH_LIMIT_MAX = 100
DEFAULT_QUERY_BUDGET = 4
MAX_QUERY_BUDGET = 10
DEFAULT_DISCOVERY_TOP = 3
DEFAULT_DISCOVERY_SEARCH_LIMIT = 10
ARD_SKILL_MEDIA_TYPES = (
    "application/vnd.capelry.skill+zip",
    "application/vnd.capelry.skill-source+json",
    "application/agent-skills+zip",
    "application/agent-skills+json",
)
ArchiveReader = Callable[[str], bytes]
AIR_PART = r"(?:[a-zA-Z0-9._~!$&'()*+,;=@/-]|%[0-9a-fA-F]{2})+"
AIR_IDENTIFIER = re.compile(rf"urn:air:[a-zA-Z0-9.-]+:({AIR_PART})(?::{AIR_PART})?")
ARD_PACKAGE_TYPE_MEDIA_TYPES = {
    "skill": ARD_SKILL_MEDIA_TYPES,
}
ARD_PACKAGE_TYPE_FILTER = "metadata.com.capelry.packageType"
ARD_TRUST_STATE_FILTER = "metadata.com.capelry.trustState"
ARD_SOURCE_REPOSITORY_FILTER = "metadata.com.capelry.sourceRepository"
ARD_SOURCE_REPOSITORY_FULL_NAME_FILTER = "metadata.com.capelry.sourceRepositoryFullName"
ARD_SLUG_FILTER = "metadata.com.capelry.slug"
ARD_CATALOG_PATH_FILTER = "metadata.com.capelry.catalogPath"
ARD_CATALOG_SLUG_FILTER = "metadata.com.capelry.catalogSlug"
ARD_CATALOG_URL_FILTER = "metadata.com.capelry.catalogUrl"
ARD_TRUST_STATE_METADATA = "com.capelry.trustState"
ARD_PACKAGE_TYPE_METADATA = "com.capelry.packageType"
ARD_SLUG_METADATA = "com.capelry.slug"
ARD_CATALOG_PATH_METADATA = "com.capelry.catalogPath"
ARD_CATALOG_SLUG_METADATA = "com.capelry.catalogSlug"
ARD_CATALOG_URL_METADATA = "com.capelry.catalogUrl"
ARD_SOURCE_REPOSITORY_METADATA = "com.capelry.sourceRepository"
ARD_SOURCE_REPOSITORY_FULL_NAME_METADATA = "com.capelry.sourceRepositoryFullName"
DEFAULT_HTTP_USER_AGENT = "capelry-client"
DEFAULT_HTTP_TIMEOUT_SECONDS = 30
HTTP_USER_AGENT = DEFAULT_HTTP_USER_AGENT

TARGETS: dict[str, dict[str, str]] = {
    "agents-project": {
        "root": ".agents/skills",
        "harness": "Portable Agent Skills",
        "aliases": "codex pi opencode gemini cursor copilot vscode roo junie factory openhands",
        "scope": "project",
        "next": "Reload or restart the active harness, then confirm {name} appears in its skills list.",
    },
    "agents-global": {
        "root": "~/.agents/skills",
        "harness": "Portable Agent Skills",
        "aliases": "codex pi opencode gemini cursor copilot vscode roo junie factory openhands",
        "scope": "global",
        "next": "Reload or restart the active harness, then confirm {name} appears in its skills list.",
    },
    "pi-project": {
        "root": ".pi/skills",
        "harness": "Pi",
        "scope": "project",
        "next": "In Pi, run /reload and then /skill:{name}.",
    },
    "pi-global": {
        "root": "~/.pi/agent/skills",
        "harness": "Pi",
        "scope": "global",
        "next": "In Pi, run /reload and then /skill:{name}.",
    },
    "claude-project": {
        "root": ".claude/skills",
        "harness": "Claude Code",
        "scope": "project",
        "next": "In Claude Code, invoke /{name}; restart only if the .claude/skills directory was created after startup.",
    },
    "claude-global": {
        "root": "~/.claude/skills",
        "harness": "Claude Code",
        "scope": "global",
        "next": "In Claude Code, invoke /{name}; restart only if the ~/.claude/skills directory was created after startup.",
    },
    "codex-project": {
        "root": ".agents/skills",
        "harness": "OpenAI Codex",
        "scope": "project",
        "next": "Codex detects skill changes automatically; use /skills or ${name}, and restart Codex only if it is absent.",
    },
    "codex-global": {
        "root": "~/.agents/skills",
        "harness": "OpenAI Codex",
        "scope": "global",
        "next": "Codex detects skill changes automatically; use /skills or ${name}, and restart Codex only if it is absent.",
    },
    "opencode-project": {
        "root": ".opencode/skills",
        "harness": "OpenCode",
        "scope": "project",
        "next": "Restart OpenCode if needed, then confirm its skill tool lists {name} and permissions allow it.",
    },
    "opencode-global": {
        "root": "~/.config/opencode/skills",
        "harness": "OpenCode",
        "scope": "global",
        "next": "Restart OpenCode if needed, then confirm its skill tool lists {name} and permissions allow it.",
    },
    "gemini-project": {
        "root": ".gemini/skills",
        "harness": "Gemini CLI",
        "scope": "project",
        "next": "In Gemini CLI, run /skills reload and then /skills list; activation asks for consent.",
    },
    "gemini-global": {
        "root": "~/.gemini/skills",
        "harness": "Gemini CLI",
        "scope": "global",
        "next": "In Gemini CLI, run /skills reload and then /skills list; activation asks for consent.",
    },
    "cursor-project": {
        "root": ".cursor/skills",
        "harness": "Cursor",
        "scope": "project",
        "next": "In Cursor, open Customize > Skills or invoke /{name} in Agent chat.",
    },
    "cursor-global": {
        "root": "~/.cursor/skills",
        "harness": "Cursor",
        "scope": "global",
        "next": "In Cursor, open Customize > Skills or invoke /{name} in Agent chat.",
    },
    "windsurf-project": {
        "root": ".windsurf/skills",
        "harness": "Windsurf Cascade",
        "scope": "project",
        "next": "In Cascade, invoke @{name}; reopen Cascade if the skill is not listed.",
    },
    "windsurf-global": {
        "root": "~/.codeium/windsurf/skills",
        "harness": "Windsurf Cascade",
        "scope": "global",
        "next": "In Cascade, invoke @{name}; reopen Cascade if the skill is not listed.",
    },
    "copilot-project": {
        "root": ".github/skills",
        "harness": "GitHub Copilot and VS Code",
        "scope": "project",
        "next": "In Copilot CLI, run /skills reload and /skills info {name}; repository skills also load in supported Copilot agents.",
    },
    "copilot-global": {
        "root": "~/.copilot/skills",
        "harness": "GitHub Copilot and VS Code",
        "scope": "global",
        "next": "In Copilot CLI, run /skills reload and /skills info {name}.",
    },
    "cline-project": {
        "root": ".cline/skills",
        "harness": "Cline",
        "scope": "project",
        "next": "In Cline, confirm {name} is enabled in the Skills menu or invoke /{name}.",
    },
    "cline-global": {
        "root": "~/.cline/skills",
        "harness": "Cline",
        "scope": "global",
        "next": "In Cline, confirm {name} is enabled in the Skills menu or invoke /{name}.",
    },
    "roo-project": {
        "root": ".roo/skills",
        "harness": "Roo Code",
        "scope": "project",
        "next": "Roo watches SKILL.md changes; confirm {name} is available in the current mode.",
    },
    "roo-global": {
        "root": "~/.roo/skills",
        "harness": "Roo Code",
        "scope": "global",
        "next": "Roo watches SKILL.md changes; confirm {name} is available in the current mode.",
    },
    "junie-project": {
        "root": ".junie/skills",
        "harness": "JetBrains Junie",
        "scope": "project",
        "next": "In Junie, invoke /{name} or ${name}; restart the session if it is not suggested.",
    },
    "junie-global": {
        "root": "~/.junie/skills",
        "harness": "JetBrains Junie",
        "scope": "global",
        "next": "In Junie, invoke /{name} or ${name}; restart the session if it is not suggested.",
    },
    "kiro-project": {
        "root": ".kiro/skills",
        "harness": "Kiro",
        "scope": "project",
        "next": "Restart the Kiro agent if needed and invoke /{name}; custom agents must include the skill:// resource.",
    },
    "kiro-global": {
        "root": "~/.kiro/skills",
        "harness": "Kiro",
        "scope": "global",
        "next": "Restart the Kiro agent if needed and invoke /{name}; custom agents must include the skill:// resource.",
    },
    "factory-project": {
        "root": ".factory/skills",
        "harness": "Factory Droid",
        "scope": "project",
        "next": "Start a new Droid session if needed, then invoke /{name}.",
    },
    "factory-global": {
        "root": "~/.factory/skills",
        "harness": "Factory Droid",
        "scope": "global",
        "next": "Start a new Droid session if needed, then invoke /{name}.",
    },
}

TARGET_ROOTS = {name: details["root"] for name, details in TARGETS.items()}
AGENT_SKILL_NAME_PATTERN = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
YAML_NON_STRING_PLAIN_PATTERN = re.compile(
    r"^[+-]?(?:[0-9][0-9_]*(?::[0-5]?[0-9])+(?:\.[0-9_]*)?|"
    r"[0-9][0-9_]*(?:\.[0-9_]*)?(?:[eE][+-]?[0-9_]+)?|"
    r"0[xX][0-9a-fA-F_]+|0[oO][0-7_]+|0[bB][01_]+|\.(?:[0-9_]+(?:[eE][+-]?[0-9_]+)?|inf|nan)|"
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}(?:[Tt ].*)?)$",
    re.IGNORECASE,
)
YAML_BLOCK_SCALAR_PATTERN = re.compile(r"^[>|](?:(?:[1-9][+-]?)|(?:[+-][1-9]?))?$")
YAML_FORBIDDEN_PLAIN_PREFIXES = ("@", "`", "!", "&", "*", "#", "%", ",", "[", "]", "{", "}", "|", ">")
AGENT_SKILL_FRONTMATTER_FIELDS = {
    "name",
    "description",
    "license",
    "compatibility",
    "metadata",
    "allowed-tools",
}

STOP_WORDS = {
    "a",
    "an",
    "and",
    "as",
    "for",
    "in",
    "into",
    "of",
    "on",
    "or",
    "the",
    "to",
    "with",
    "capability",
    "capabilities",
    "skill",
    "skills",
}

PRODUCTION_READINESS_QUERIES = (
    "devops rollout",
    "deployment preflight",
    "hardening docker",
    "container image hardening",
    "rbac hardening",
    "backup integrity",
    "observability",
    "SRE",
    "incident response",
    "preflight",
    "rollout",
    "hardening",
    "production",
    "readiness",
)

FEATURE_PLANNING_QUERIES = (
    "feature planning",
    "feature",
    "prd",
    "product requirements document",
    "implementation plan",
    "specification",
    "roadmap",
)

TERM_EXPANSIONS = {
    "backup": ("backup integrity", "recovery", "ransomware backup"),
    "container": ("container image hardening", "docker", "trivy"),
    "containers": ("container image hardening", "docker", "trivy"),
    "deploy": ("deployment", "preflight", "rollout"),
    "deployment": ("preflight", "rollout", "release plan"),
    "devops": ("rollout", "preflight", "SRE"),
    "docker": ("hardening docker", "container image hardening", "docker bench security", "trivy"),
    "feature": FEATURE_PLANNING_QUERIES,
    "features": FEATURE_PLANNING_QUERIES,
    "hardening": ("container image hardening", "hardening docker", "rbac hardening", "kubernetes"),
    "incident": ("incident response", "incident response playbook"),
    "k8s": ("kubernetes", "rbac hardening", "platform sre kubernetes"),
    "kubernetes": ("k8s", "rbac hardening", "platform sre kubernetes", "azure kubernetes readiness"),
    "observability": ("monitoring", "SRE"),
    "planning": FEATURE_PLANNING_QUERIES,
    "prd": FEATURE_PLANNING_QUERIES,
    "prod": PRODUCTION_READINESS_QUERIES,
    "production": PRODUCTION_READINESS_QUERIES,
    "readiness": PRODUCTION_READINESS_QUERIES,
    "recovery": ("backup", "backup integrity", "incident response"),
    "release": ("rollout", "deployment", "preflight"),
    "rollout": ("devops rollout", "release plan", "deployment"),
    "security": ("hardening", "trivy", "rbac hardening"),
    "sre": ("SRE", "observability", "kubernetes", "incident response"),
}


def eprint(*parts: object) -> None:
    print(*parts, file=sys.stderr)


def registry_base(args: argparse.Namespace) -> str:
    return (args.registry or os.environ.get("CAPELRY_REGISTRY_URL") or DEFAULT_REGISTRY).rstrip("/")


def api_url(base: str, path: str) -> str:
    return f"{base}{path if path.startswith('/') else '/' + path}"


def normalize_header_value(value: str) -> str:
    return " ".join(value.strip().split())


def capelry_user_agent(default: str = DEFAULT_HTTP_USER_AGENT) -> str:
    override = normalize_header_value(os.environ.get("CAPELRY_USER_AGENT", ""))
    if override:
        return override
    suffix = normalize_header_value(os.environ.get("CAPELRY_USER_AGENT_SUFFIX", ""))
    if suffix:
        return f"{default} {suffix}"
    return default


def http_timeout_seconds() -> int:
    raw = os.environ.get("CAPELRY_HTTP_TIMEOUT", str(DEFAULT_HTTP_TIMEOUT_SECONDS)).strip()
    try:
        timeout = int(raw)
    except ValueError as error:
        raise SystemExit("CAPELRY_HTTP_TIMEOUT must be an integer from 1 to 300 seconds") from error
    if not 1 <= timeout <= 300:
        raise SystemExit("CAPELRY_HTTP_TIMEOUT must be an integer from 1 to 300 seconds")
    return timeout


def network_error_reason(error: BaseException) -> object:
    return getattr(error, "reason", error)


def http_error_body(error: urllib.error.HTTPError) -> str:
    try:
        return error.read().decode("utf-8", errors="replace")
    except (TimeoutError, socket.timeout):
        return "<response body timed out>"


def http_headers(url: str, *, user_agent: str = DEFAULT_HTTP_USER_AGENT) -> dict[str, str]:
    headers = {"User-Agent": capelry_user_agent(user_agent)}
    parsed = urllib.parse.urlparse(url)
    if parsed.netloc.lower() == "api.github.com":
        token = (
            os.environ.get("CAPELRY_GITHUB_TOKEN")
            or os.environ.get("GITHUB_TOKEN")
            or os.environ.get("GH_TOKEN")
            or ""
        ).strip()
        if token:
            headers["Authorization"] = f"Bearer {token}"
    return headers


def fetch_bytes(url: str) -> bytes:
    request = urllib.request.Request(url, headers=http_headers(url))
    try:
        with urllib.request.urlopen(request, timeout=http_timeout_seconds()) as response:
            return response.read()
    except urllib.error.HTTPError as error:
        body = http_error_body(error)
        raise SystemExit(f"HTTP {error.code} for {url}\n{body}") from error
    except (urllib.error.URLError, TimeoutError, socket.timeout) as error:
        raise SystemExit(f"Unable to reach {url}: {network_error_reason(error)}") from error


def github_headers(accept: str | None = "application/vnd.github+json") -> dict[str, str]:
    headers = {"User-Agent": capelry_user_agent(f"{DEFAULT_HTTP_USER_AGENT} self-update")}
    if accept:
        headers["Accept"] = accept
    token = (
        os.environ.get("CAPELRY_GITHUB_TOKEN")
        or os.environ.get("GITHUB_TOKEN")
        or os.environ.get("GH_TOKEN")
        or ""
    ).strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def fetch_github_json(url: str, *, allow_404: bool = False) -> Any:
    request = urllib.request.Request(url, headers=github_headers())
    try:
        with urllib.request.urlopen(request, timeout=http_timeout_seconds()) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        if allow_404 and error.code == 404:
            return None
        body = http_error_body(error)
        raise SystemExit(f"HTTP {error.code} for {url}\n{body}") from error
    except (urllib.error.URLError, TimeoutError, socket.timeout) as error:
        raise SystemExit(f"Unable to reach {url}: {network_error_reason(error)}") from error


def fetch_github_bytes(url: str) -> bytes:
    request = urllib.request.Request(url, headers=github_headers("application/octet-stream"))
    try:
        with urllib.request.urlopen(request, timeout=http_timeout_seconds()) as response:
            return response.read()
    except urllib.error.HTTPError as error:
        body = http_error_body(error)
        raise SystemExit(f"HTTP {error.code} for {url}\n{body}") from error
    except (urllib.error.URLError, TimeoutError, socket.timeout) as error:
        raise SystemExit(f"Unable to reach {url}: {network_error_reason(error)}") from error


class ArdApiError(SystemExit):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


def ard_error_message(url: str, status: int, body_text: str) -> str:
    try:
        payload = json.loads(body_text)
    except json.JSONDecodeError:
        payload = None
    if isinstance(payload, dict):
        code = payload.get("errorCode")
        message = payload.get("message")
        if isinstance(code, str) and isinstance(message, str):
            return f"ARD {code} for {url}: {message}"
        error = payload.get("error")
        if isinstance(error, dict):
            code = error.get("errorCode") or error.get("code")
            message = error.get("message")
            if isinstance(code, str) and isinstance(message, str):
                return f"ARD {code} for {url}: {message}"
    return f"HTTP {status} for {url}\n{body_text}"


def fetch_ard_json(url: str) -> Any:
    request = urllib.request.Request(url, headers={**http_headers(url), "Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=http_timeout_seconds()) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        body_text = http_error_body(error)
        raise ArdApiError(error.code, ard_error_message(url, error.code, body_text)) from error
    except (urllib.error.URLError, TimeoutError, socket.timeout) as error:
        raise SystemExit(f"Unable to reach {url}: {network_error_reason(error)}") from error


def post_ard_json(url: str, payload: dict[str, Any]) -> Any:
    body = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=body,
        headers={
            **http_headers(url),
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=http_timeout_seconds()) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        body_text = http_error_body(error)
        raise ArdApiError(error.code, ard_error_message(url, error.code, body_text)) from error
    except (urllib.error.URLError, TimeoutError, socket.timeout) as error:
        raise SystemExit(f"Unable to reach {url}: {network_error_reason(error)}") from error


def print_json(payload: Any) -> None:
    print(json.dumps(payload, indent=2, ensure_ascii=False))


def clamp_api_search_limit(value: int | None) -> int | None:
    if value is None:
        return None
    return min(max(value, API_SEARCH_LIMIT_MIN), API_SEARCH_LIMIT_MAX)


def result_limit(value: int) -> int:
    return max(value, API_SEARCH_LIMIT_MIN)


def query_budget(value: int) -> int:
    return min(max(value, 1), MAX_QUERY_BUDGET)


def search_cost_metrics(queries: list[str], per_request_limit: int) -> dict[str, int]:
    return {
        "requestCount": len(queries),
        "perRequestLimit": per_request_limit,
        "candidateEnvelope": len(queries) * per_request_limit,
    }


def split_arg_values(values: list[str] | None) -> list[str]:
    result: list[str] = []
    for value in values or []:
        result.extend(part.strip() for part in value.split(","))
    return dedupe([part for part in result if part])


def ard_media_types_for_package_type(package_type: str) -> list[str]:
    normalized = package_type.strip().lower()
    mapped = ARD_PACKAGE_TYPE_MEDIA_TYPES.get(normalized)
    if mapped:
        return list(mapped)
    safe = re.sub(r"[^a-z0-9-]+", "-", normalized).strip("-")
    if not safe:
        return []
    return [f"application/vnd.capelry.{safe}+zip", f"application/vnd.capelry.{safe}-source+json"]


def add_ard_filter(filters: dict[str, list[str]], field: str, values: list[str] | str | None) -> None:
    if values is None:
        return
    value_list = [values] if isinstance(values, str) else values
    cleaned = [str(value).strip() for value in value_list if str(value).strip()]
    if not cleaned:
        return
    filters[field] = dedupe(filters.get(field, []) + cleaned)


def parse_ard_filter_arg(value: str) -> tuple[str, list[str]]:
    field, separator, raw_value = value.partition("=")
    if not separator or not field.strip() or not raw_value.strip():
        raise SystemExit("ARD filters must use FIELD=VALUE, for example --filter tags=ard")
    return field.strip(), split_arg_values([raw_value])


def source_value_is_url(value: str) -> bool:
    raw = value.strip()
    parsed = urllib.parse.urlparse(raw)
    return bool(parsed.scheme) or raw.lower().startswith("git@") or "github.com" in raw.lower()


def github_full_name_filter(value: str | None) -> str | None:
    if not value:
        return None
    raw = value.strip().removesuffix(".git").strip("/")
    if source_value_is_url(raw):
        return None
    if re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", raw):
        return raw.lower()
    return None


def add_source_filter(filters: dict[str, list[str]], value: str | None) -> None:
    if not value:
        return
    cleaned = value.strip()
    full_name = github_full_name_filter(cleaned)
    if full_name:
        add_ard_filter(filters, ARD_SOURCE_REPOSITORY_FULL_NAME_FILTER, full_name)
    else:
        add_ard_filter(filters, ARD_SOURCE_REPOSITORY_FILTER, cleaned)


def build_ard_filter(args: argparse.Namespace) -> dict[str, list[str]]:
    filters: dict[str, list[str]] = {}
    package_type = getattr(args, "package_type", None)
    if package_type:
        add_ard_filter(filters, "type", ard_media_types_for_package_type(package_type))
    add_ard_filter(filters, "type", split_arg_values(getattr(args, "media_type", None)))
    add_ard_filter(filters, "publisher", split_arg_values(getattr(args, "publisher", None)))
    add_ard_filter(filters, ARD_TRUST_STATE_FILTER, split_arg_values(getattr(args, "trust_state", None)))
    add_source_filter(filters, getattr(args, "source", None))
    add_ard_filter(filters, ARD_CATALOG_PATH_FILTER, split_arg_values(getattr(args, "catalog", None)))
    add_ard_filter(filters, ARD_CATALOG_SLUG_FILTER, split_arg_values(getattr(args, "catalog_slug", None)))
    add_ard_filter(filters, ARD_CATALOG_URL_FILTER, split_arg_values(getattr(args, "catalog_url", None)))
    add_ard_filter(filters, ARD_SLUG_FILTER, split_arg_values(getattr(args, "slug", None)))
    for raw_filter in getattr(args, "ard_filter", None) or []:
        field, values = parse_ard_filter_arg(raw_filter)
        add_ard_filter(filters, field, values)
    return filters


def warn_unsupported_legacy_filters(args: argparse.Namespace) -> None:
    unsupported = []
    for flag, attr in (("--status", "status"), ("--domain", "domain"), ("--phase", "phase")):
        value = getattr(args, attr, None)
        if value:
            unsupported.append(flag)
    if unsupported:
        eprint(
            "warning: current public ARD routes do not expose "
            + ", ".join(unsupported)
            + " filters; they were not sent. Use --type, --trust-state, --catalog, --source, or --filter on supported ARD fields."
        )


def ard_search_payload(args: argparse.Namespace, query: str, page_size: int | None = None) -> dict[str, Any]:
    payload: dict[str, Any] = {"query": {"text": query}, "federation": getattr(args, "federation", "none")}
    filters = build_ard_filter(args)
    if filters:
        payload["query"]["filter"] = filters
    clamped_page_size = clamp_api_search_limit(page_size)
    if clamped_page_size is not None:
        payload["pageSize"] = clamped_page_size
    return payload


def ard_search_entries(base: str, args: argparse.Namespace, query: str, page_size: int | None = None) -> list[dict[str, Any]]:
    payload = post_ard_json(api_url(base, "/search"), ard_search_payload(args, query, page_size=page_size))
    results = payload.get("results", []) if isinstance(payload, dict) else []
    return results if isinstance(results, list) else []


def ard_explore_payload(args: argparse.Namespace) -> dict[str, Any]:
    payload: dict[str, Any] = {}
    query: dict[str, Any] = {}
    if getattr(args, "query", None):
        query["text"] = args.query
    filters = build_ard_filter(args)
    if filters:
        query["filter"] = filters
    if query:
        payload["query"] = query
    fields = split_arg_values(getattr(args, "field", None)) or [
        "type",
        ARD_PACKAGE_TYPE_FILTER,
        ARD_TRUST_STATE_FILTER,
        ARD_CATALOG_PATH_FILTER,
        ARD_SOURCE_REPOSITORY_FULL_NAME_FILTER,
    ]
    payload["resultType"] = {
        "facets": [{"field": field, "limit": clamp_api_search_limit(getattr(args, "limit", None)) or 10} for field in fields]
    }
    return payload


def ard_explore_facets(base: str, args: argparse.Namespace) -> dict[str, Any]:
    payload = post_ard_json(api_url(base, "/explore"), ard_explore_payload(args))
    facets = payload.get("facets", {}) if isinstance(payload, dict) else {}
    return facets if isinstance(facets, dict) else {}


def print_ard_facets(facets: dict[str, Any]) -> None:
    for field, value in facets.items():
        print(f"{field}:")
        buckets = value.get("buckets", []) if isinstance(value, dict) else []
        if not isinstance(buckets, list) or not buckets:
            print("  (no buckets)")
            continue
        for bucket in buckets:
            if not isinstance(bucket, dict):
                continue
            print(f"  {bucket.get('value', '?')}: {bucket.get('count', 0)}")
        other_count = value.get("otherCount") if isinstance(value, dict) else None
        if isinstance(other_count, int) and other_count > 0:
            print(f"  other: {other_count}")


def ard_quote_filter_value(value: str) -> str:
    return "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"


def ard_agents_entries(base: str, *, field: str, value: str, page_size: int = 1) -> list[dict[str, Any]]:
    params = urllib.parse.urlencode(
        {
            "filter": f"{field} = {ard_quote_filter_value(value)}",
            "pageSize": str(clamp_api_search_limit(page_size) or 1),
        }
    )
    payload = fetch_ard_json(api_url(base, f"/agents?{params}"))
    items = payload.get("items", []) if isinstance(payload, dict) else []
    return items if isinstance(items, list) else []


def ard_metadata(entry: dict[str, Any]) -> dict[str, Any]:
    metadata = entry.get("metadata")
    return metadata if isinstance(metadata, dict) else {}


def ard_trust_state(entry: dict[str, Any]) -> str | None:
    metadata = ard_metadata(entry)
    trust_state = metadata.get(ARD_TRUST_STATE_METADATA) or metadata.get(ARD_TRUST_STATE_FILTER) or entry.get("trustState")
    return trust_state if isinstance(trust_state, str) and trust_state else None


def ard_entry_media_type(entry: dict[str, Any]) -> str:
    media_type = entry.get("type") or entry.get("mediaType")
    return media_type if isinstance(media_type, str) and media_type else "?"


def ard_metadata_value(entry: dict[str, Any], *keys: str) -> str | None:
    metadata = ard_metadata(entry)
    for key in keys:
        value = metadata.get(key)
        if isinstance(value, str) and value:
            return value
    return None


def ard_slug(entry: dict[str, Any]) -> str | None:
    return ard_metadata_value(entry, ARD_SLUG_METADATA, ARD_SLUG_FILTER)


def ard_catalog_path(entry: dict[str, Any]) -> str | None:
    return ard_metadata_value(entry, ARD_CATALOG_PATH_METADATA, ARD_CATALOG_PATH_FILTER)


def ard_catalog_slug(entry: dict[str, Any]) -> str | None:
    return ard_metadata_value(entry, ARD_CATALOG_SLUG_METADATA, ARD_CATALOG_SLUG_FILTER)


def ard_catalog_url(entry: dict[str, Any]) -> str | None:
    return ard_metadata_value(entry, ARD_CATALOG_URL_METADATA, ARD_CATALOG_URL_FILTER)


def ard_package_type(entry: dict[str, Any]) -> str | None:
    return ard_metadata_value(entry, ARD_PACKAGE_TYPE_METADATA, ARD_PACKAGE_TYPE_FILTER)


def ard_source_repository(entry: dict[str, Any]) -> str | None:
    source = entry.get("source")
    return source if isinstance(source, str) and source else ard_metadata_value(entry, ARD_SOURCE_REPOSITORY_METADATA, ARD_SOURCE_REPOSITORY_FILTER)


def ard_source_repository_full_name(entry: dict[str, Any]) -> str | None:
    return ard_metadata_value(entry, ARD_SOURCE_REPOSITORY_FULL_NAME_METADATA, ARD_SOURCE_REPOSITORY_FULL_NAME_FILTER)


def quoted_slug_path(slug: str) -> str:
    return "/".join(urllib.parse.quote(part, safe="") for part in slug.split("/"))


def ard_page_url(base: str, entry: dict[str, Any]) -> str | None:
    slug = ard_slug(entry)
    if not slug or len([part for part in slug.split("/") if part]) != 3:
        return None
    return api_url(base, f"/c/{quoted_slug_path(slug)}")


def ard_entry_output(
    entry: dict[str, Any],
    base: str | None = None,
    *,
    install_target: str | None = None,
    query: str | None = None,
    explain_relevance: bool = False,
) -> dict[str, Any]:
    identifier = entry.get("identifier")
    slug = ard_slug(entry)
    output = {
        "identifier": identifier,
        "displayName": entry.get("displayName"),
        "version": entry.get("version"),
        "mediaType": ard_entry_media_type(entry),
        "packageType": ard_package_type(entry),
        "description": entry.get("description"),
        "score": entry.get("score"),
        "source": ard_source_repository(entry),
        "sourceRepositoryFullName": ard_source_repository_full_name(entry),
        "trustState": ard_trust_state(entry),
        "slug": slug,
        "catalogPath": ard_catalog_path(entry),
        "catalogSlug": ard_catalog_slug(entry),
        "catalogUrl": ard_catalog_url(entry),
        "page": ard_page_url(base, entry) if base else None,
    }
    matched_queries = entry.get("_capelryMatchedQueries")
    if isinstance(matched_queries, list) and matched_queries:
        output["matchedQueries"] = matched_queries
    if install_target and (slug or isinstance(identifier, str)):
        output["installSnippet"] = install_snippet(slug or str(identifier), install_target)
    if explain_relevance and query:
        output["relevance"] = ard_relevance_reason(entry, query)
    return {key: value for key, value in output.items() if value is not None}


def print_ard_entries(
    entries: list[dict[str, Any]],
    *,
    install_target: str | None = None,
    query: str | None = None,
    explain_relevance: bool = False,
) -> None:
    for entry in entries:
        identifier = entry.get("identifier") or "?"
        display_name = entry.get("displayName") or ""
        version = entry.get("version") or "?"
        media_type = ard_entry_media_type(entry)
        print(f"{identifier}@{version} [{media_type}] {display_name}")
        metadata = []
        if entry.get("score") is not None:
            metadata.append(f"score={entry['score']}")
        source = ard_source_repository(entry)
        if source:
            metadata.append(f"source={source}")
        catalog_path = ard_catalog_path(entry)
        if catalog_path:
            metadata.append(f"catalog={catalog_path}")
        trust_state = ard_trust_state(entry)
        if trust_state:
            metadata.append(f"trust={trust_state}")
        slug = ard_slug(entry)
        if slug:
            metadata.append(f"slug={slug}")
        if metadata:
            print("  " + " ".join(str(item) for item in metadata))
        description = entry.get("description")
        if isinstance(description, str) and description:
            print(f"  {description}")
        if explain_relevance and query:
            print(f"  relevance: {ard_relevance_reason(entry, query)}")
        slug = ard_slug(entry)
        identifier = entry.get("identifier")
        if install_target and (slug or isinstance(identifier, str)):
            print(f"  install: {install_snippet(slug or str(identifier), install_target)}")


def is_ard_identifier(value: str) -> bool:
    return value.startswith(("urn:air:", "urn:ai:"))


def ard_resolution_field(value: str) -> str:
    return "identifier" if is_ard_identifier(value) else ARD_SLUG_FILTER


def ard_detail_summary(entry: dict[str, Any], install_target: str | None = None, base: str | None = None) -> dict[str, Any]:
    metadata = ard_metadata(entry)
    descriptor = ard_source_descriptor(entry)
    trust_manifest = entry.get("trustManifest")
    trust_manifest = trust_manifest if isinstance(trust_manifest, dict) else {}
    provenance = trust_manifest.get("provenance")
    provenance = provenance[:3] if isinstance(provenance, list) else []
    identifier = entry.get("identifier") if isinstance(entry.get("identifier"), str) else "?"
    slug = ard_slug(entry)
    detail_url = metadata.get("com.capelry.detailUrl") or metadata.get("metadata.com.capelry.detailUrl")
    source = source_descriptor_value(
        descriptor,
        entry,
        "repository",
        "sourceRepository",
        "com.capelry.sourceRepository",
        "metadata.com.capelry.sourceRepository",
    ) or ard_source_repository(entry)
    source_path = source_descriptor_value(
        descriptor,
        entry,
        "path",
        "sourcePath",
        "com.capelry.sourcePath",
        "metadata.com.capelry.sourcePath",
    )
    source_ref = source_descriptor_value(
        descriptor,
        entry,
        "ref",
        "sourceRef",
        "defaultBranch",
        "com.capelry.sourceRef",
        "metadata.com.capelry.sourceRef",
    )
    source_archive_url = source_descriptor_value(
        descriptor,
        entry,
        "archiveUrl",
        "com.capelry.sourceArchiveUrl",
    )
    source_checksum = source_descriptor_value(
        descriptor,
        entry,
        "archiveChecksumSha256",
        "checksumSha256",
        "com.capelry.sourceArchiveChecksumSha256",
        "metadata.com.capelry.sourceArchiveChecksumSha256",
    ) or ard_archive_checksum(entry)
    page = detail_url if isinstance(detail_url, str) and detail_url else (ard_page_url(base, entry) if base else None)
    output = {
        "identifier": identifier,
        "name": slug or identifier,
        "displayName": entry.get("displayName") or identifier,
        "version": entry.get("version") or "?",
        "mediaType": ard_entry_media_type(entry),
        "summary": entry.get("description") or entry.get("displayName") or "",
        "source": source,
        "sourceRepositoryFullName": ard_source_repository_full_name(entry),
        "sourcePath": source_path,
        "sourceRef": source_ref,
        "sourceArchiveUrl": source_archive_url,
        "catalogPath": ard_catalog_path(entry),
        "catalogSlug": ard_catalog_slug(entry),
        "catalogUrl": ard_catalog_url(entry),
        "page": page,
        "score": entry.get("score"),
        "trustState": ard_trust_state(entry),
        "trustIdentity": trust_manifest.get("identity"),
        "trustIdentityType": trust_manifest.get("identityType"),
        "provenance": provenance or None,
        "checksum": source_checksum,
        "checksumEvidence": "advertised; verified only during download" if source_checksum else None,
        "slug": slug,
    }
    if install_target:
        output["installCommand"] = install_snippet(slug or identifier, install_target)
    return {key: value for key, value in output.items() if value is not None}


def print_ard_detail_summaries(summaries: list[dict[str, Any]]) -> None:
    for index, item in enumerate(summaries, start=1):
        print(f"{index}. {item['identifier']}@{item.get('version', '?')}")
        if item.get("displayName") and item["displayName"] != item["identifier"]:
            print(f"   name: {item['displayName']}")
        print(f"   type: {item.get('mediaType', '?')}")
        print(f"   summary: {item.get('summary') or ''}")
        if item.get("source"):
            print(f"   source: {item['source']}")
        if item.get("sourceRepositoryFullName"):
            print(f"   source ref: {item['sourceRepositoryFullName']}")
        if item.get("catalogPath"):
            print(f"   catalog: {item['catalogPath']}")
        if item.get("page"):
            print(f"   page: {item['page']}")
        if item.get("score") is not None:
            print(f"   score: {item['score']}")
        if item.get("trustState"):
            print(f"   trust: {item['trustState']}")
        if item.get("trustIdentity"):
            identity_type = f" ({item['trustIdentityType']})" if item.get("trustIdentityType") else ""
            print(f"   trust identity: {item['trustIdentity']}{identity_type}")
        for provenance in item.get("provenance") or []:
            if not isinstance(provenance, dict):
                continue
            relation = provenance.get("relation") or "provenance"
            source_id = provenance.get("sourceId") or provenance.get("url") or provenance.get("source")
            if source_id:
                print(f"   provenance: {relation} {source_id}")
        if item.get("checksum"):
            print(f"   checksum (advertised): {item['checksum']}")
        if item.get("sourceArchiveUrl"):
            print(f"   source archive: {item['sourceArchiveUrl']}")
        if item.get("sourcePath"):
            source_ref = f"@{item['sourceRef']}" if item.get("sourceRef") else ""
            print(f"   source path: {item['sourcePath']}{source_ref}")
        elif item.get("sourceRef"):
            print(f"   source ref: {item['sourceRef']}")
        if item.get("slug"):
            print(f"   slug: {item['slug']}")
        if item.get("installCommand"):
            print(f"   install: {item['installCommand']}")


def tokenize(value: str) -> list[str]:
    return [token for token in re.findall(r"[a-z0-9]+", value.lower()) if token not in STOP_WORDS]


def dedupe(values: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        normalized = re.sub(r"\s+", " ", value.strip())
        key = normalized.lower()
        if normalized and key not in seen:
            seen.add(key)
            result.append(normalized)
    return result


def ard_relevance_reason(entry: dict[str, Any], query: str) -> str:
    fields = [
        entry.get("displayName") or "",
        entry.get("description") or "",
        ard_slug(entry) or "",
        ard_catalog_path(entry) or "",
        ard_source_repository(entry) or "",
    ]
    searchable = " ".join(str(field).lower() for field in fields if field)
    matched_terms = dedupe([token for token in tokenize(query) if token in searchable])
    reasons = ["matches " + ", ".join(matched_terms[:6])] if matched_terms else []
    matched_queries = entry.get("_capelryMatchedQueries")
    if isinstance(matched_queries, list) and len(matched_queries) > 1:
        reasons.append("found via " + ", ".join(str(item) for item in matched_queries[:4]))
    return "; ".join(reasons) if reasons else "returned by registry search"


def expanded_queries(query: str) -> list[str]:
    """Return related search terms; callers apply their explicit request budget."""
    seeds = [query]
    tokens = tokenize(query)
    lower = query.lower()

    if "production readiness" in lower or {"production", "readiness"}.issubset(set(tokens)):
        seeds.extend(PRODUCTION_READINESS_QUERIES)
    if "feature planning" in lower or {"feature", "planning"}.issubset(set(tokens)):
        seeds.extend(FEATURE_PLANNING_QUERIES)

    for token in tokens:
        seeds.extend(TERM_EXPANSIONS.get(token, ()))
        if len(token) > 2:
            seeds.append(token)

    # Keep network use predictable while still covering common adjacent terms.
    return dedupe(seeds)[:16]


def script_invocation() -> str:
    script = sys.argv[0] or "scripts/capelry.py"
    return f"python3 {shlex.quote(script)}"


def install_snippet(ref: str, target: str) -> str:
    return f"{script_invocation()} install {shlex.quote(ref)} --target {shlex.quote(target)}"


def parse_ref_list(values: list[str]) -> list[str]:
    refs: list[str] = []
    for value in values:
        refs.extend(part.strip() for part in value.split(","))
    result = dedupe([ref for ref in refs if ref])
    if not result:
        raise SystemExit("At least one ARD identifier or slug is required")
    if len(result) > 25:
        raise SystemExit("Bulk detail accepts at most 25 unique refs")
    return result


def ard_search_rank(entry: dict[str, Any]) -> tuple[float, int]:
    score = entry.get("score")
    numeric_score = float(score) if isinstance(score, (int, float)) else float("-inf")
    matched_queries = entry.get("_capelryMatchedQueries")
    query_count = len(matched_queries) if isinstance(matched_queries, list) else 0
    return numeric_score, query_count


def collect_ard_search_results(base: str, args: argparse.Namespace, queries: list[str], per_query_limit: int | None = None) -> list[dict[str, Any]]:
    entries_by_identifier: dict[str, dict[str, Any]] = {}
    for query in queries:
        for entry in ard_search_entries(base, args, query, page_size=per_query_limit):
            identifier = entry.get("identifier")
            if not isinstance(identifier, str) or not identifier:
                continue
            existing = entries_by_identifier.get(identifier)
            if existing is None:
                existing = dict(entry)
                existing["_capelryMatchedQueries"] = []
                entries_by_identifier[identifier] = existing
            elif ard_search_rank(entry)[0] > ard_search_rank(existing)[0]:
                existing["score"] = entry.get("score")
            matched_queries = existing["_capelryMatchedQueries"]
            if query not in matched_queries:
                matched_queries.append(query)
    return sorted(entries_by_identifier.values(), key=ard_search_rank, reverse=True)


def command_search(args: argparse.Namespace) -> None:
    base = registry_base(args)
    warn_unsupported_legacy_filters(args)
    queries = expanded_queries(args.query)[: query_budget(args.max_queries)] if args.expand else [args.query]
    display_limit = min(result_limit(args.limit), API_SEARCH_LIMIT_MAX)
    metrics = search_cost_metrics(queries, display_limit)

    entries = collect_ard_search_results(base, args, queries, per_query_limit=display_limit)
    limited_entries = entries[:display_limit]
    if args.json_output:
        print_json(
            {
                "registry": base,
                "api": "ard",
                "query": args.query,
                "queries": queries,
                "request": ard_search_payload(args, args.query, page_size=display_limit),
                "metrics": metrics,
                "count": len(entries),
                "limit": display_limit,
                "suggestedQueries": expanded_queries(args.query)[1 : query_budget(args.max_queries)],
                "entries": [
                    ard_entry_output(
                        entry,
                        base,
                        install_target=args.install_snippet,
                        query=args.query,
                        explain_relevance=args.explain_relevance,
                    )
                    for entry in limited_entries
                ],
            }
        )
        return
    if not entries:
        print("No ARD entries found.")
        return
    print_ard_entries(
        limited_entries,
        install_target=args.install_snippet,
        query=args.query,
        explain_relevance=args.explain_relevance,
    )


def command_explore(args: argparse.Namespace) -> None:
    base = registry_base(args)
    warn_unsupported_legacy_filters(args)
    facets = ard_explore_facets(base, args)
    if args.json_output:
        print_json({"registry": base, "api": "ard", "request": ard_explore_payload(args), "facets": facets})
        return
    if not facets:
        print("No ARD facet buckets found.")
        return
    print_ard_facets(facets)


def command_info(args: argparse.Namespace) -> None:
    base = registry_base(args)
    entries = ard_agents_entries(base, field=ard_resolution_field(args.ref), value=args.ref, page_size=1)
    if not entries:
        raise SystemExit(f"No ARD entry found for {args.ref}")
    entry = entries[0]
    if args.json_output:
        output = ard_entry_output(entry, base, install_target=args.install_snippet)
        detail = ard_detail_summary(entry, args.install_snippet, base)
        for key in (
            "source",
            "sourcePath",
            "sourceRef",
            "sourceArchiveUrl",
            "trustIdentity",
            "trustIdentityType",
            "provenance",
            "checksum",
            "checksumEvidence",
        ):
            if key in detail:
                output[key] = detail[key]
        print_json({"registry": base, "api": "ard", "entry": output})
        return
    print_ard_detail_summaries([ard_detail_summary(entry, args.install_snippet, base)])


def command_bulk_info(args: argparse.Namespace) -> None:
    base = registry_base(args)
    refs = parse_ref_list(args.refs)
    summaries: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    for ref in refs:
        try:
            entries = ard_agents_entries(base, field=ard_resolution_field(ref), value=ref, page_size=1)
        except ArdApiError as error:
            errors.append({"ref": ref, "code": f"HTTP_{error.status}", "message": str(error)})
            continue
        if not entries:
            errors.append({"ref": ref, "code": "not_found", "message": "No ARD entry found"})
            continue
        summaries.append(ard_detail_summary(entries[0], args.install_snippet, base))

    if args.json_output:
        print_json({"registry": base, "api": "ard", "refs": refs, "shortlist": summaries, "errors": errors})
        return

    if summaries:
        print_ard_detail_summaries(summaries)
    for error in errors:
        print(f"error: {error.get('ref', '?')}: {error.get('code', '?')} - {error.get('message', '')}")


def compact_query(query: str) -> str:
    parts = []
    for part in query.split():
        plain_word = re.sub(r"^[^\w]+|[^\w]+$", "", part, flags=re.UNICODE).casefold()
        if plain_word not in STOP_WORDS:
            parts.append(part)
    return " ".join(parts) or query.strip()


def discover_queries(
    query: str,
    extra_queries: list[str] | None,
    expand: bool,
    max_queries: int = DEFAULT_QUERY_BUDGET,
) -> list[str]:
    seeds = [compact_query(query)]
    for extra in extra_queries or []:
        seeds.extend(compact_query(part) for part in extra.split(","))
    if expand:
        seeds.extend(expanded_queries(query)[1:])
    return dedupe(seeds)[: query_budget(max_queries)]


def command_discover(args: argparse.Namespace) -> None:
    base = registry_base(args)
    warn_unsupported_legacy_filters(args)
    queries = discover_queries(
        args.query,
        args.extra_query,
        expand=not args.no_expand,
        max_queries=args.max_queries,
    )
    top = min(max(args.top, 1), 25)
    api_limit = clamp_api_search_limit(max(args.search_limit, top)) or top
    metrics = search_cost_metrics(queries, api_limit)

    entries = collect_ard_search_results(base, args, queries, per_query_limit=api_limit)
    shortlist = entries[:top]
    summaries = [ard_detail_summary(entry, args.install_snippet, base) for entry in shortlist]
    if args.json_output:
        print_json(
            {
                "registry": base,
                "api": "ard",
                "query": args.query,
                "queries": queries,
                "filters": build_ard_filter(args),
                "metrics": metrics,
                "entries": [
                    ard_entry_output(entry, base, install_target=args.install_snippet)
                    for entry in shortlist
                ],
                "shortlist": summaries,
            }
        )
        return

    print("Queries: " + "; ".join(queries))
    print(
        f"Search budget: {metrics['requestCount']} request(s) x "
        f"{metrics['perRequestLimit']} results (max {metrics['candidateEnvelope']} candidates)"
    )
    if not shortlist:
        print("No ARD entries found.")
        return

    print_ard_detail_summaries(summaries)


def normalized_archive_path(filename: str) -> PurePosixPath:
    normalized = filename.replace("\\", "/")
    path = PurePosixPath(normalized)
    if (
        "\x00" in normalized
        or path.is_absolute()
        or ".." in path.parts
        or any(PureWindowsPath(part).drive for part in path.parts)
    ):
        raise SystemExit(f"Unsafe archive path: {filename}")
    return path


def safe_zip_members(zf: zipfile.ZipFile):
    for member in zf.infolist():
        if member.is_dir():
            continue
        normalized_archive_path(member.filename)
        yield member


def skill_prefix_in_archive(zf: zipfile.ZipFile) -> str | None:
    names = [member.filename.rstrip("/") for member in safe_zip_members(zf)]
    if "SKILL.md" in names:
        return ""
    skill_files = [name for name in names if name.endswith("/SKILL.md")]
    if len(skill_files) == 1:
        return skill_files[0][: -len("SKILL.md")]
    return None


def prepare_dest(dest: Path, force: bool) -> None:
    if dest.exists() or dest.is_symlink():
        if not force:
            raise SystemExit(f"Destination already exists: {dest}\nUse --force to replace it.")
        if dest.is_dir() and not dest.is_symlink():
            shutil.rmtree(dest)
        else:
            dest.unlink()
    dest.mkdir(parents=True, exist_ok=True)


def extract_skill_archive(archive: bytes, dest: Path, force: bool) -> bool:
    with zipfile.ZipFile(io.BytesIO(archive)) as zf:
        prefix = skill_prefix_in_archive(zf)
        if prefix is None:
            return False
        prepare_dest(dest, force)
        for member in safe_zip_members(zf):
            filename = member.filename
            if prefix:
                if not filename.startswith(prefix):
                    continue
                rel = filename[len(prefix) :].lstrip("/")
            else:
                rel = filename
            if not rel:
                continue
            out = dest / rel
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(zf.read(member))
    return True


def github_parts(repository: str) -> tuple[str, str] | None:
    match = re.search(r"github\.com[:/](?P<owner>[^/]+)/(?P<repo>[^/]+?)(?:\.git)?/?$", repository)
    if not match:
        return None
    return match.group("owner"), match.group("repo")


def github_archive_url(owner: str, repo: str, ref: str) -> str:
    return f"https://codeload.github.com/{owner}/{repo}/zip/{urllib.parse.quote(ref)}"


def normalize_github_source_path(path: str) -> str:
    normalized = path.strip().replace("\\", "/").strip("/")
    if normalized in ("", "."):
        return ""
    parts = [part for part in normalized.split("/") if part and part != "."]
    if any(part == ".." for part in parts):
        raise SystemExit(f"Unsafe GitHub source path: {path}")
    return "/".join(parts)


def github_archive_member_rel(member: zipfile.ZipInfo) -> str:
    """Return a GitHub zip member path relative to the archive root directory."""
    parts = normalized_archive_path(member.filename).parts
    if len(parts) <= 1:
        return ""
    return PurePosixPath(*parts[1:]).as_posix()


def github_archive_rel_members(zf: zipfile.ZipFile) -> dict[str, zipfile.ZipInfo]:
    rel_members: dict[str, zipfile.ZipInfo] = {}
    for member in safe_zip_members(zf):
        rel = github_archive_member_rel(member)
        if rel:
            rel_members[rel] = member
    return rel_members


def download_github_archive_path(owner: str, repo: str, path: str, ref: str, dest: Path, force: bool, *, read_archive: ArchiveReader | None = None) -> None:
    source_path_value = normalize_github_source_path(path)
    archive = (read_archive or fetch_bytes)(github_archive_url(owner, repo, ref))

    with zipfile.ZipFile(io.BytesIO(archive)) as zf:
        rel_members = github_archive_rel_members(zf)
        if source_path_value:
            direct_file = rel_members.get(source_path_value)
            skill_marker = f"{source_path_value}/SKILL.md"
        else:
            direct_file = None
            skill_marker = "SKILL.md"
        if direct_file is None and skill_marker not in rel_members:
            display_path = source_path_value or "."
            raise SystemExit(f"GitHub archive did not contain source path: {display_path}")

        prepare_dest(dest, force)
        if direct_file is not None:
            target = dest / Path(source_path_value).name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(zf.read(direct_file))
        else:
            prefix = f"{source_path_value}/" if source_path_value else ""
            for rel, member in rel_members.items():
                if prefix and not rel.startswith(prefix):
                    continue
                output_rel = rel[len(prefix) :] if prefix else rel
                if not output_rel:
                    continue
                out = dest / output_rel
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_bytes(zf.read(member))

    if not (dest / "SKILL.md").exists():
        shutil.rmtree(dest, ignore_errors=True)
        raise SystemExit("GitHub archive fallback completed but did not produce SKILL.md")


def github_archive_file_bytes(owner: str, repo: str, path: str, ref: str) -> bytes:
    source_path_value = normalize_github_source_path(path)
    if not source_path_value:
        raise SystemExit("GitHub archive file path cannot be repository root")
    archive = fetch_bytes(github_archive_url(owner, repo, ref))
    with zipfile.ZipFile(io.BytesIO(archive)) as zf:
        rel_members = github_archive_rel_members(zf)
        member = rel_members.get(source_path_value)
        if member is None:
            raise SystemExit(f"GitHub archive did not contain file: {source_path_value}")
        return zf.read(member)


def github_api_url(owner: str, repo: str, path: str, ref: str) -> str:
    quoted_path = urllib.parse.quote(path.strip("/"))
    return f"https://api.github.com/repos/{owner}/{repo}/contents/{quoted_path}?ref={urllib.parse.quote(ref)}"


def source_relative_path(entry_path: str, root_path: str) -> str:
    if entry_path == root_path:
        return Path(entry_path).name
    try:
        return Path(entry_path).relative_to(root_path).as_posix()
    except ValueError:
        return Path(entry_path).name


def download_github_path(
    owner: str,
    repo: str,
    path: str,
    ref: str,
    dest: Path,
    root_path: str | None = None,
) -> None:
    root_path = root_path or path.rstrip("/")
    payload = fetch_github_json(github_api_url(owner, repo, path, ref))
    if isinstance(payload, dict):
        if payload.get("type") != "file":
            raise SystemExit(f"Unsupported GitHub content type at {path}: {payload.get('type')}")
        target = dest / source_relative_path(path, root_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(fetch_github_bytes(payload["download_url"]))
        return

    if not isinstance(payload, list):
        raise SystemExit(f"Unexpected GitHub API response for {path}")

    for entry in payload:
        entry_type = entry.get("type")
        entry_path = entry.get("path")
        if not isinstance(entry_path, str):
            continue
        rel = source_relative_path(entry_path, root_path)
        if entry_type == "file":
            out = dest / rel
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(fetch_github_bytes(entry["download_url"]))
        elif entry_type == "dir":
            download_github_path(owner, repo, entry_path, ref, dest, root_path)


def resolve_install_dest(args: argparse.Namespace, capability_name: str) -> Path:
    if args.dest:
        return Path(args.dest).expanduser()
    root = TARGET_ROOTS[args.target]
    return Path(root).expanduser() / (args.name or capability_name)


def is_yaml_block_scalar(value: str) -> bool:
    return bool(YAML_BLOCK_SCALAR_PATTERN.fullmatch(strip_yaml_inline_comment(value)))


def yaml_block_scalar_indent(value: str) -> int | None:
    match = re.search(r"[1-9]", strip_yaml_inline_comment(value))
    return int(match.group()) if match else None


def yaml_plain_scalar_has_forbidden_prefix(value: str) -> bool:
    if value.startswith(YAML_FORBIDDEN_PLAIN_PREFIXES):
        return True
    return bool(re.match(r"^[-?:](?:\s|$)", value))


def strip_yaml_inline_comment(value: str) -> str:
    value = value.strip()
    quote: str | None = None
    index = 0
    while index < len(value):
        char = value[index]
        if quote == "'":
            if char == "'" and index + 1 < len(value) and value[index + 1] == "'":
                index += 2
                continue
            if char == "'":
                quote = None
        elif quote == '"':
            if char == "\\" and index + 1 < len(value):
                index += 2
                continue
            if char == '"':
                quote = None
        elif index == 0 and char in {"'", '"'}:
            quote = char
        elif char == "#" and (index == 0 or value[index - 1] in {" ", "\t"}):
            return value[:index].rstrip(" \t")
        index += 1
    return value


def parse_yaml_double_quoted(value: str) -> str:
    escapes = {
        "0": "\0",
        "a": "\a",
        "b": "\b",
        "t": "\t",
        "n": "\n",
        "v": "\v",
        "f": "\f",
        "r": "\r",
        "e": "\x1b",
        " ": " ",
        '"': '"',
        "/": "/",
        "\\": "\\",
        "N": "\x85",
        "_": "\xa0",
        "L": "\u2028",
        "P": "\u2029",
    }
    inner = value[1:-1]
    result: list[str] = []
    index = 0
    while index < len(inner):
        char = inner[index]
        if char == '"':
            raise ValueError("contains an unescaped double quote")
        if char != "\\":
            result.append(char)
            index += 1
            continue
        index += 1
        if index >= len(inner):
            raise ValueError("ends with an incomplete escape")
        escape = inner[index]
        if escape in escapes:
            result.append(escapes[escape])
            index += 1
            continue
        if escape not in "xuU":
            raise ValueError(f"contains unsupported escape \\{escape}")
        width = {"x": 2, "u": 4, "U": 8}[escape]
        digits = inner[index + 1 : index + 1 + width]
        if len(digits) != width or not all(char in "0123456789abcdefABCDEF" for char in digits):
            raise ValueError(f"contains an invalid \\{escape} escape")
        codepoint = int(digits, 16)
        if codepoint > 0x10FFFF or 0xD800 <= codepoint <= 0xDFFF:
            raise ValueError(f"contains an invalid Unicode code point in \\{escape}")
        result.append(chr(codepoint))
        index += width + 1
    return "".join(result)


def valid_yaml_double_quoted(value: str) -> bool:
    try:
        parse_yaml_double_quoted(value)
    except ValueError:
        return False
    return True


def split_yaml_mapping_entry(value: str) -> tuple[str, str] | None:
    quote: str | None = None
    index = 0
    while index < len(value):
        char = value[index]
        if quote == "'":
            if char == "'" and index + 1 < len(value) and value[index + 1] == "'":
                index += 2
                continue
            if char == "'":
                quote = None
        elif quote == '"':
            if char == "\\" and index + 1 < len(value):
                index += 2
                continue
            if char == '"':
                quote = None
        elif char in {"'", '"'} and not value[:index].strip():
            quote = char
        elif char == ":" and (index + 1 == len(value) or value[index + 1].isspace()):
            key = value[:index].strip()
            item_value = value[index + 1 :].strip()
            return (key, item_value) if key and item_value else None
        index += 1
    return None


def parse_yaml_scalar(value: str) -> str:
    value = strip_yaml_inline_comment(value)
    if len(value) >= 2 and value[0] == value[-1] == "'":
        inner = value[1:-1]
        if "'" in inner.replace("''", ""):
            raise ValueError("contains an unescaped apostrophe in a single-quoted YAML scalar; escape it as ''")
        return inner.replace("''", "'")
    if len(value) >= 2 and value[0] == value[-1] == '"':
        return parse_yaml_double_quoted(value)
    return value


def render_yaml_block_scalar(marker: str, continuation: list[str]) -> str:
    marker = strip_yaml_inline_comment(marker)
    nonblank = [line for line in continuation if line.strip()]
    explicit = yaml_block_scalar_indent(marker)
    required = explicit or (len(nonblank[0]) - len(nonblank[0].lstrip()) if nonblank else 0)
    content = [line[required:] if line.strip() else "" for line in continuation]
    trailing_blank = 0
    while content and not content[-1]:
        trailing_blank += 1
        content.pop()
    separator = "\n" if marker.startswith("|") else " "
    rendered = separator.join(content)
    if content:
        rendered += "\n" * (trailing_blank + 1)
    elif continuation:
        rendered = "\n" * len(continuation)
    if "-" in marker:
        return rendered.rstrip("\n")
    if "+" in marker:
        return rendered
    clipped = rendered.rstrip("\n")
    return f"{clipped}\n" if clipped else ""


def frontmatter_value(raw: str, continuation: list[str]) -> str:
    marker = strip_yaml_inline_comment(raw)
    if is_yaml_block_scalar(marker):
        return render_yaml_block_scalar(marker, continuation)
    content = [line.strip() for line in continuation if line.strip() and not line.lstrip().startswith("#")]
    value = parse_yaml_scalar(marker)
    if content:
        suffix = " ".join(content)
        value = f"{value} {suffix}".strip()
    return value


def block_scalar_indentation_error(marker: str, continuation: list[str]) -> str | None:
    required_indent = yaml_block_scalar_indent(marker)
    for line in continuation:
        if not line.strip():
            continue
        prefix = line[: len(line) - len(line.lstrip(" \t"))]
        if "\t" in prefix:
            return "must use spaces, not tabs, for indentation"
        indent = len(prefix)
        if required_indent is None:
            required_indent = indent
        elif indent < required_indent:
            return f"must use at least {required_indent} spaces established by its first content line"
    return None


def parse_skill_frontmatter(text: str) -> dict[str, Any]:
    clean_text = text[1:] if text.startswith("\ufeff") else text
    lines = (
        clean_text.replace("\r\n", "\n")
        .replace("\r", "\n")
        .replace("\x85", "\n")
        .replace("\u2028", "\n")
        .replace("\u2029", "\n")
        .split("\n")
    )
    errors: list[str] = []
    warnings: list[str] = []
    if re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x84\x86-\x9f\ufffe\uffff]", clean_text):
        return {"fields": {}, "rawFields": {}, "body": "", "errors": ["SKILL.md contains YAML-forbidden control characters"], "warnings": warnings}
    if not lines or lines[0] != "---":
        return {
            "fields": {},
            "rawFields": {},
            "body": "",
            "errors": ["SKILL.md must start with YAML frontmatter delimited by ---"],
            "warnings": warnings,
        }
    try:
        closing = next(index for index, line in enumerate(lines[1:], start=1) if line == "---")
    except StopIteration:
        return {
            "fields": {},
            "rawFields": {},
            "body": "",
            "errors": ["SKILL.md frontmatter is missing its closing --- delimiter"],
            "warnings": warnings,
        }

    raw_fields: dict[str, tuple[str, list[str]]] = {}
    current_key: str | None = None
    field_pattern = re.compile(r"^(?P<key>[A-Za-z0-9_-]+):(?:[ \t]+(?P<value>.*))?$")
    for line_number, line in enumerate(lines[1:closing], start=2):
        if not line.strip():
            if current_key is not None:
                raw_fields[current_key][1].append(line)
            continue
        if line.lstrip().startswith("#"):
            if line.startswith((" ", "\t")) and current_key is not None:
                raw_value, continuation = raw_fields[current_key]
                if is_yaml_block_scalar(raw_value):
                    explicit = yaml_block_scalar_indent(raw_value)
                    prior = [item for item in continuation if item.strip()]
                    required = explicit or (
                        len(prior[0]) - len(prior[0].lstrip(" \t")) if prior else None
                    )
                    indent = len(line) - len(line.lstrip(" \t"))
                    if required is None or indent >= required:
                        continuation.append(line)
            continue
        if line.startswith((" ", "\t")):
            if current_key is None:
                errors.append(f"frontmatter line {line_number} is indented without a parent field")
            else:
                raw_value, continuation = raw_fields[current_key]
                if raw_value.strip() and not is_yaml_block_scalar(raw_value):
                    errors.append(
                        f"frontmatter line {line_number} cannot continue non-block scalar field '{current_key}'; "
                        "use | or > for multiline values"
                    )
                else:
                    continuation.append(line)
            continue
        match = field_pattern.match(line)
        if not match:
            errors.append(f"frontmatter line {line_number} is not a top-level YAML field")
            current_key = None
            continue
        key = match.group("key")
        if key in raw_fields:
            errors.append(f"frontmatter field '{key}' is declared more than once")
            current_key = key
            continue
        raw_fields[key] = (match.group("value") or "", [])
        current_key = key

    fields: dict[str, Any] = {}
    for key, (raw, continuation) in raw_fields.items():
        if is_yaml_block_scalar(raw):
            indentation_error = block_scalar_indentation_error(raw, continuation)
            if indentation_error:
                errors.append(f"block scalar field '{key}' {indentation_error}")
        try:
            fields[key] = frontmatter_value(raw, continuation)
        except ValueError as error:
            fields[key] = ""
            errors.append(f"frontmatter field '{key}' {error}")
    unknown = sorted(set(fields) - AGENT_SKILL_FRONTMATTER_FIELDS)
    if unknown:
        warnings.append(
            "non-standard frontmatter fields may not work in every harness or Claude upload: " + ", ".join(unknown)
        )
    body = "\n".join(lines[closing + 1 :]).strip()
    if not body:
        warnings.append("SKILL.md has no instruction body")
    return {
        "fields": fields,
        "rawFields": raw_fields,
        "body": body,
        "errors": errors,
        "warnings": warnings,
    }


def validate_scalar_shape(
    raw_fields: dict[str, tuple[str, list[str]]],
    key: str,
    errors: list[str],
) -> None:
    if key not in raw_fields:
        return
    raw, continuation = raw_fields[key]
    value = strip_yaml_inline_comment(raw)
    if value and not is_yaml_block_scalar(value):
        quoted = len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}
        mismatched_quote = value.startswith(("'", '"')) or value.endswith(("'", '"'))
        invalid_double_quote = False
        if quoted and value.startswith('"'):
            invalid_double_quote = not valid_yaml_double_quoted(value)
        invalid_plain = not quoted and (
            yaml_plain_scalar_has_forbidden_prefix(value)
            or value.casefold() in {"null", "true", "false", "yes", "no", "on", "off", "y", "n", "~"}
            or bool(YAML_NON_STRING_PLAIN_PATTERN.fullmatch(value))
            or bool(re.search(r":(?:\s|$)", value))
        )
        if invalid_double_quote or (mismatched_quote and not quoted) or invalid_plain:
            errors.append(f"frontmatter field '{key}' must be a YAML string scalar; quote it or use a block scalar")
    if not value:
        meaningful = [line.strip() for line in continuation if line.strip() and not line.lstrip().startswith("#")]
        if any(line.startswith("- ") or re.match(r"^[^:#]+:\s", line) for line in meaningful):
            errors.append(f"frontmatter field '{key}' must be a string, not a sequence or mapping")
        else:
            errors.append(f"frontmatter field '{key}' must be a YAML string scalar; quote an empty string explicitly")


def validate_metadata_mapping(
    raw_metadata: tuple[str, list[str]] | None,
    errors: list[str],
) -> None:
    if raw_metadata is None:
        return
    raw, lines = raw_metadata
    if raw.strip():
        errors.append("metadata must use an indented YAML mapping from string keys to string values")
        return
    entries = [line for line in lines if line.strip() and not line.lstrip().startswith("#")]
    if not entries:
        errors.append("metadata must contain at least one string key/value entry")
        return
    entry_indent: int | None = None
    seen: set[str] = set()
    for line in entries:
        stripped = line.strip()
        prefix = line[: len(line) - len(line.lstrip(" \t"))]
        if stripped.startswith("- "):
            errors.append("metadata must be a mapping, not a sequence")
            return
        if "\t" in prefix:
            errors.append("metadata entries must use spaces, not tabs, for indentation")
            return
        indent = len(prefix)
        if entry_indent is None:
            entry_indent = indent
        elif indent != entry_indent:
            errors.append("metadata must be a flat string-to-string mapping with consistent indentation")
            return
        item = split_yaml_mapping_entry(stripped)
        if item is None:
            errors.append("metadata must contain string key/value entries")
            return
        key, item_value = item
        value = strip_yaml_inline_comment(item_value)
        if not value:
            errors.append(f"metadata value for '{key}' must be a YAML string scalar")
            return
        key_quoted = len(key) >= 2 and key[0] == key[-1] and key[0] in {"'", '"'}
        invalid_key_single = key_quoted and key.startswith("'") and "'" in key[1:-1].replace("''", "")
        invalid_key_double = False
        if key_quoted and key.startswith('"'):
            invalid_key_double = not valid_yaml_double_quoted(key)
        invalid_key_plain = not key_quoted and (
            yaml_plain_scalar_has_forbidden_prefix(key)
            or key.casefold() in {"null", "true", "false", "yes", "no", "on", "off", "y", "n", "~"}
            or bool(YAML_NON_STRING_PLAIN_PATTERN.fullmatch(key))
        )
        mismatched_key_quote = (key.startswith(("'", '"')) or key.endswith(("'", '"'))) and not key_quoted
        if invalid_key_single or invalid_key_double or invalid_key_plain or mismatched_key_quote:
            errors.append(f"metadata key '{key}' must be a YAML string scalar")
            return
        try:
            resolved_key = parse_yaml_scalar(key)
        except ValueError:
            errors.append(f"metadata key '{key}' must be a YAML string scalar")
            return
        if resolved_key in seen:
            errors.append(f"metadata key '{resolved_key}' is declared more than once")
            return
        seen.add(resolved_key)
        quoted = len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}
        invalid_single_quote = quoted and value.startswith("'") and "'" in value[1:-1].replace("''", "")
        invalid_double_quote = False
        if quoted and value.startswith('"'):
            invalid_double_quote = not valid_yaml_double_quoted(value)
        invalid_plain = not quoted and (
            yaml_plain_scalar_has_forbidden_prefix(value)
            or value.casefold() in {"null", "true", "false", "yes", "no", "on", "off", "y", "n", "~"}
            or bool(YAML_NON_STRING_PLAIN_PATTERN.fullmatch(value))
            or bool(re.search(r":(?:\s|$)", value))
        )
        mismatched_quote = (value.startswith(("'", '"')) or value.endswith(("'", '"'))) and not quoted
        if invalid_single_quote or invalid_double_quote or invalid_plain or mismatched_quote:
            errors.append(f"metadata value for '{key}' must be a YAML string scalar")
            return


def validate_skill_directory(skill_dir: Path, expected_name: str | None = None) -> dict[str, Any]:
    skill_dir = skill_dir.expanduser()
    skill_file = skill_dir if skill_dir.name == "SKILL.md" and skill_dir.is_file() else skill_dir / "SKILL.md"
    directory = skill_file.parent
    errors: list[str] = []
    warnings: list[str] = []
    try:
        text = skill_file.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {
            "path": str(skill_file),
            "valid": False,
            "portable": False,
            "name": None,
            "descriptionLength": 0,
            "frontmatterFields": [],
            "errors": ["skill directory must contain a file named exactly SKILL.md"],
            "warnings": [],
        }
    except (OSError, UnicodeError) as error:
        return {
            "path": str(skill_file),
            "valid": False,
            "portable": False,
            "name": None,
            "descriptionLength": 0,
            "frontmatterFields": [],
            "errors": [f"SKILL.md must be readable UTF-8: {error}"],
            "warnings": [],
        }

    parsed = parse_skill_frontmatter(text)
    fields = parsed["fields"]
    errors.extend(parsed["errors"])
    warnings.extend(parsed["warnings"])
    name = fields.get("name", "")
    description = fields.get("description", "")
    compatibility = fields.get("compatibility")
    for scalar_field in ("name", "description", "license", "compatibility", "allowed-tools"):
        validate_scalar_shape(parsed["rawFields"], scalar_field, errors)

    if not name:
        errors.append("frontmatter field 'name' is required")
    elif len(name) > 64 or not AGENT_SKILL_NAME_PATTERN.fullmatch(name):
        errors.append("name must be 1-64 lowercase letters, numbers, or single hyphens")

    directory_name = expected_name if expected_name is not None else directory.name
    if name and directory_name and name != directory_name:
        errors.append(f"frontmatter name '{name}' must match parent directory '{directory_name}'")

    if not description:
        errors.append("frontmatter field 'description' is required and must be non-empty")
    elif len(description) > 1024:
        errors.append("description must not exceed 1024 characters")

    if compatibility is not None and (not compatibility or len(compatibility) > 500):
        errors.append("compatibility must contain 1-500 characters when provided")

    validate_metadata_mapping(parsed["rawFields"].get("metadata"), errors)

    unknown = sorted(set(fields) - AGENT_SKILL_FRONTMATTER_FIELDS)
    return {
        "path": str(skill_file),
        "valid": not errors,
        "portable": not errors and not unknown,
        "name": name or None,
        "descriptionLength": len(description),
        "frontmatterFields": sorted(fields),
        "bodyLines": len(parsed["body"].splitlines()) if parsed["body"] else 0,
        "errors": errors,
        "warnings": warnings,
    }


def require_valid_skill(skill_dir: Path, expected_name: str | None = None) -> dict[str, Any]:
    validation = validate_skill_directory(skill_dir, expected_name)
    if validation["valid"]:
        return validation
    details = "\n".join(f"- {message}" for message in validation["errors"])
    raise SystemExit(f"Skill is not compatible with the Agent Skills specification:\n{details}")


def target_next_step(target: str, skill_name: str) -> str:
    return TARGETS[target]["next"].format(name=skill_name)


def target_summary(target: str) -> dict[str, str]:
    details = TARGETS[target]
    return {
        "target": target,
        "harness": details["harness"],
        "scope": details["scope"],
        "root": details["root"],
        "resolvedRoot": str(Path(details["root"]).expanduser()),
    }


def command_targets(args: argparse.Namespace) -> None:
    names = sorted(TARGETS)
    if args.harness:
        needle = args.harness.casefold()
        names = [
            name
            for name in names
            if needle in name.casefold()
            or needle in TARGETS[name]["harness"].casefold()
            or needle in TARGETS[name].get("aliases", "").casefold()
        ]
    targets = [target_summary(name) for name in names]
    if args.scope:
        targets = [item for item in targets if item["scope"] == args.scope]
    if args.json_output:
        print_json({"default": "agents-project", "targets": targets})
        return
    print("Default target: agents-project (.agents/skills)")
    for item in targets:
        print(f"{item['target']:<20} {item['root']:<31} {item['harness']}")


def command_validate_skill(args: argparse.Namespace) -> None:
    path = Path(args.path).expanduser()
    validation = validate_skill_directory(path)
    if args.json_output:
        print_json(validation)
    else:
        status = "valid" if validation["valid"] else "invalid"
        print(f"{status}: {validation['path']}")
        if validation.get("name"):
            print(f"name: {validation['name']}")
        print(f"portable: {'yes' if validation['portable'] else 'no'}")
        for warning in validation["warnings"]:
            print(f"warning: {warning}")
        for error in validation["errors"]:
            print(f"error: {error}")
    if not validation["valid"]:
        raise SystemExit(1)


def normalize_sha256(value: str | None) -> str | None:
    if not isinstance(value, str):
        return None
    normalized = value.strip().lower()
    if normalized.startswith("sha256:"):
        normalized = normalized.split(":", 1)[1]
    return normalized if re.fullmatch(r"[a-f0-9]{64}", normalized) else None


def verify_archive_checksum(archive: bytes, expected: str | None) -> str | None:
    checksum = hashlib.sha256(archive).hexdigest()
    normalized_expected = normalize_sha256(expected)
    if isinstance(expected, str) and expected.strip() and normalized_expected is None:
        raise SystemExit(f"Invalid archive SHA-256 metadata: {expected}")
    if normalized_expected and checksum != normalized_expected:
        raise SystemExit(f"Archive SHA-256 mismatch: expected {normalized_expected}, got {checksum}")
    return checksum


def ard_metadata_string(entry: dict[str, Any], *keys: str) -> str | None:
    metadata = ard_metadata(entry)
    for key in keys:
        value = metadata.get(key)
        if isinstance(value, str) and value:
            return value
    return None


def ard_archive_url(entry: dict[str, Any]) -> str | None:
    value = ard_metadata_string(entry, "com.capelry.archiveUrl", "metadata.com.capelry.archiveUrl")
    if value:
        return value
    url = entry.get("url")
    return url if isinstance(url, str) and url else None


def ard_archive_checksum(entry: dict[str, Any]) -> str | None:
    value = ard_metadata_string(
        entry,
        "com.capelry.archiveChecksumSha256",
        "metadata.com.capelry.archiveChecksumSha256",
        "com.capelry.checksumSha256",
        "metadata.com.capelry.checksumSha256",
    )
    if value:
        return value
    checksum = entry.get("checksumSha256")
    return checksum if isinstance(checksum, str) else None


def slugify_install_name(value: str) -> str:
    slug = re.sub(r"[^a-z0-9-]+", "-", value.lower()).strip("-")
    return slug or "capelry-entry"


def ard_entry_install_name(entry: dict[str, Any], requested_ref: str) -> str:
    descriptor = ard_source_descriptor(entry)
    default_name = descriptor.get("defaultInstallName") if isinstance(descriptor, dict) else None
    if isinstance(default_name, str) and default_name.strip():
        return slugify_install_name(default_name)
    slug = ard_slug(entry)
    if slug and "/" in slug:
        return slugify_install_name(slug.rsplit("/", 1)[-1])
    identifier = entry.get("identifier")
    if isinstance(identifier, str) and identifier:
        match = AIR_IDENTIFIER.fullmatch(identifier)
        if match:
            return slugify_install_name(match.group(1).rsplit("/", 1)[-1])
        return slugify_install_name(identifier.rsplit(":", 1)[-1].rsplit("/", 1)[-1])
    display_name = entry.get("displayName")
    if isinstance(display_name, str) and display_name:
        return slugify_install_name(display_name)
    return slugify_install_name(requested_ref)


def source_descriptor_value(descriptor: dict[str, Any], entry: dict[str, Any], *keys: str) -> str | None:
    for key in keys:
        value = descriptor.get(key)
        if isinstance(value, str) and value:
            return value
    return ard_metadata_string(entry, *keys)


def download_archive_source_path(
    archive_url: str,
    source_path_value: str,
    dest: Path,
    force: bool,
    expected_checksum: str | None,
    *,
    read_archive: ArchiveReader | None = None,
) -> str:
    source_path_value = normalize_github_source_path(source_path_value)
    archive = (read_archive or fetch_bytes)(archive_url)
    checksum = verify_archive_checksum(archive, expected_checksum)
    with zipfile.ZipFile(io.BytesIO(archive)) as zf:
        rel_members = github_archive_rel_members(zf)
        skill_marker = f"{source_path_value}/SKILL.md" if source_path_value else "SKILL.md"
        if skill_marker not in rel_members:
            display_path = source_path_value or "."
            raise SystemExit(f"Source archive did not contain source path: {display_path}")
        prepare_dest(dest, force)
        prefix = f"{source_path_value}/" if source_path_value else ""
        for rel, member in rel_members.items():
            if prefix and not rel.startswith(prefix):
                continue
            output_rel = rel[len(prefix) :] if prefix else rel
            if not output_rel:
                continue
            out = dest / output_rel
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(zf.read(member))
    if not (dest / "SKILL.md").exists():
        shutil.rmtree(dest, ignore_errors=True)
        raise SystemExit("Source archive install completed but did not produce SKILL.md")
    return checksum


def ard_source_descriptor(entry: dict[str, Any]) -> dict[str, Any]:
    data = entry.get("data")
    if isinstance(data, dict):
        return data
    return {}


def print_ard_trust_summary(entry: dict[str, Any]) -> None:
    print(f"ARD entry: {entry.get('identifier', '?')}")
    print(f"type: {ard_entry_media_type(entry)}")
    trust_state = ard_trust_state(entry)
    if trust_state:
        print(f"trust: {trust_state}")
    checksum = ard_archive_checksum(entry)
    if checksum:
        print(f"checksum: {checksum}")
    trust_manifest = entry.get("trustManifest")
    if isinstance(trust_manifest, dict):
        identity = trust_manifest.get("identity")
        identity_type = trust_manifest.get("identityType")
        if identity:
            suffix = f" ({identity_type})" if identity_type else ""
            print(f"trust identity: {identity}{suffix}")
        provenance = trust_manifest.get("provenance")
        if isinstance(provenance, list):
            for item in provenance[:3]:
                if isinstance(item, dict):
                    relation = item.get("relation") or "provenance"
                    source_id = item.get("sourceId") or item.get("url") or item.get("source")
                    if source_id:
                        print(f"provenance: {relation} {source_id}")


def resolve_ard_entry_for_install(base: str, ref: str) -> dict[str, Any]:
    entries = ard_agents_entries(base, field=ard_resolution_field(ref), value=ref, page_size=1)
    if not entries:
        raise SystemExit(f"No ARD entry found for {ref}")
    return entries[0]


def install_ard_zip_entry(entry: dict[str, Any], dest: Path, force: bool, *, read_archive: ArchiveReader | None = None) -> tuple[str, str]:
    archive_url = ard_archive_url(entry)
    if not archive_url:
        raise SystemExit("ARD zip entry did not include an archive URL")
    archive = (read_archive or fetch_bytes)(archive_url)
    checksum = verify_archive_checksum(archive, ard_archive_checksum(entry))
    if not extract_skill_archive(archive, dest, force):
        raise SystemExit("ARD zip archive did not contain SKILL.md")
    return "ARD skill zip", checksum


def install_ard_source_entry(entry: dict[str, Any], dest: Path, force: bool, *, read_archive: ArchiveReader | None = None) -> tuple[str, str | None]:
    descriptor = ard_source_descriptor(entry)
    archive_url = source_descriptor_value(descriptor, entry, "archiveUrl", "com.capelry.sourceArchiveUrl")
    source_path_value = source_descriptor_value(descriptor, entry, "path", "sourcePath", "com.capelry.sourcePath", "metadata.com.capelry.sourcePath") or ""
    ref = source_descriptor_value(descriptor, entry, "ref", "sourceRef", "defaultBranch", "com.capelry.sourceRef", "metadata.com.capelry.sourceRef") or "main"
    repository = source_descriptor_value(descriptor, entry, "repository", "sourceRepository", "com.capelry.sourceRepository", "metadata.com.capelry.sourceRepository")
    archive_checksum = source_descriptor_value(
        descriptor,
        entry,
        "archiveChecksumSha256",
        "checksumSha256",
        "com.capelry.sourceArchiveChecksumSha256",
        "metadata.com.capelry.sourceArchiveChecksumSha256",
    ) or ard_archive_checksum(entry)

    if archive_url:
        checksum = download_archive_source_path(
            archive_url,
            source_path_value,
            dest,
            force,
            archive_checksum,
            read_archive=read_archive,
        )
        return f"ARD source archive descriptor at {ref}", checksum

    if repository:
        parts = github_parts(repository)
        if parts:
            owner, repo = parts
            download_github_archive_path(owner, repo, source_path_value, ref, dest, force, read_archive=read_archive)
            return f"ARD GitHub source descriptor at {ref}", None

    raise SystemExit("ARD source entry did not include a supported GitHub repository or source archive descriptor")


def unsupported_ard_install_message(entry: dict[str, Any]) -> str:
    url = entry.get("url")
    guidance = f" Open/connect manually: {url}" if isinstance(url, str) and url else " Inspect the entry and connect with its native protocol."
    return f"Unsupported ARD media type for automatic install: {ard_entry_media_type(entry)}.{guidance}"


def install_ard_entry(entry: dict[str, Any], dest: Path, force: bool, *, read_archive: ArchiveReader | None = None) -> tuple[str, str | None]:
    media_type = ard_entry_media_type(entry)
    if media_type in ("application/vnd.capelry.skill+zip", "application/agent-skills+zip"):
        installed_from, checksum = install_ard_zip_entry(entry, dest, force, read_archive=read_archive)
        return installed_from, checksum
    if media_type in ("application/vnd.capelry.skill-source+json", "application/agent-skills+json"):
        return install_ard_source_entry(entry, dest, force, read_archive=read_archive)
    raise SystemExit(unsupported_ard_install_message(entry))


def install_ard_entry_for_args(
    entry: dict[str, Any],
    args: argparse.Namespace,
    install_name: str,
    *,
    read_archive: ArchiveReader | None = None,
) -> tuple[Path, str, str | None, dict[str, Any]]:
    dest = resolve_install_dest(args, install_name)
    if path_exists(dest) and not args.force:
        raise SystemExit(f"Destination already exists: {dest}\nUse --force to replace it.")
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=f".{dest.name}.install-", dir=str(dest.parent)) as temp_root:
        candidate = Path(temp_root) / dest.name
        installed_from, checksum = install_ard_entry(entry, candidate, force=True, read_archive=read_archive)
        validation = require_valid_skill(candidate, expected_name=dest.name)
        replace_skill_dir(dest, candidate, keep_backup=False)
        validation = {**validation, "path": str(dest / "SKILL.md")}
    return dest, installed_from, checksum, validation


GIT_ARCHIVE_LIMIT = 32 * 1024 * 1024
GIT_SKILL_LIMIT = 16 * 1024 * 1024


def git_link(url: str, ref: str | None, path: str | None) -> tuple[str, str, str | None]:
    try:
        parsed = urllib.parse.urlsplit(url)
        host = parsed.hostname
        port = parsed.port
    except ValueError:
        raise SystemExit("Invalid HTTPS Git URL.") from None
    if (parsed.scheme != "https" or not host or parsed.username is not None or
            not re.fullmatch(r"[A-Za-z0-9.-]+", host) or port == 0 or "?" in url or "#" in url or
            "\\" in url or any(ord(c) <= 32 for c in url)):
        raise SystemExit("Use a public HTTPS Git URL without credentials, query or fragment.")
    parts = parsed.path.strip("/").split("/")
    if (host == "github.com" and len(parts) < 2) or any(
            p in ("", ".", "..") or not re.fullmatch(r"[\w.@+~-]+", p) for p in parts):
        raise SystemExit("Expected the HTTPS clone URL of a Git repository.")
    if host == "github.com" and len(parts) > 2:
        if len(parts) < 4 or parts[2] != "tree" or ref is not None or path is not None:
            raise SystemExit("Use a GitHub tree URL alone or a repository URL with --ref and --path.")
        ref = parts[3]
        path = "/".join(parts[4:]) or "."
        parts = parts[:2]
    if ref is None:
        ref = "HEAD"
    if (not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9._/-]*", ref) or ".." in ref
            or "//" in ref or ref.endswith(("/", "."))):
        raise SystemExit("Expected a branch, tag or commit for --ref.")
    if path is not None and path != ".":
        if not path or "\\" in path or normalized_archive_path(path).as_posix() != path:
            raise SystemExit("Use a relative skill directory for --path.")
    return "https://" + parsed.netloc + "/" + "/".join(parts), ref, path


def git_archive(repository: str, ref: str, work: Path) -> bytes:
    parsed = urllib.parse.urlsplit(repository)
    if parsed.netloc.lower() == "github.com":
        owner, repo = parsed.path.strip("/").split("/")
        url = github_archive_url(owner, repo.removesuffix(".git"), ref)
        request = urllib.request.Request(url, headers=http_headers(url))
        try:
            with urllib.request.urlopen(request, timeout=http_timeout_seconds()) as response:
                data = response.read(GIT_ARCHIVE_LIMIT + 1)
        except (OSError, urllib.error.URLError) as error:
            raise SystemExit("Unable to download the public GitHub archive. Check the repository and ref.") from error
    else:
        # Fetch into a private bare repo. Do not check out, recurse, use ambient
        # credentials, inherit Git configuration, run hooks or follow redirects.
        env = {key: os.environ[key] for key in ("PATH", "SYSTEMROOT") if key in os.environ}
        env.update(HOME=str(work), GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
                   GIT_ALLOW_PROTOCOL="https", GIT_TERMINAL_PROMPT="0")

        def git(*args: str) -> None:
            try:
                subprocess.run(["git", "-c", "http.followRedirects=false", *args],
                               cwd=work, env=env, stdin=subprocess.DEVNULL,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               timeout=http_timeout_seconds(), check=True)
            except FileNotFoundError:
                raise SystemExit("This host requires Git on PATH. GitHub links also work with Python alone.") from None
            except (OSError, subprocess.SubprocessError) as error:
                raise SystemExit("Could not read public HTTPS Git source. Check the clone URL, ref and timeout.") from error

        git("init", "--bare", "--template=")
        git("fetch", "--depth=1", "--no-tags", "--no-recurse-submodules", "--", repository, ref)
        git("archive", "--format=zip", "--prefix=source/", "--output=source.zip", "FETCH_HEAD")
        with (work / "source.zip").open("rb") as source:
            data = source.read(GIT_ARCHIVE_LIMIT + 1)
    if len(data) > GIT_ARCHIVE_LIMIT:
        raise SystemExit("Git archive exceeds 32 MiB.")
    return data


def portable_git_component(part: str) -> bool:
    if part.casefold() == ".git" or part.endswith((" ", ".")) or re.search(r'[\x00-\x1f<>:"|?*]', part):
        return False
    # Check Windows device names on every host, including when packaging on Linux.
    return not re.fullmatch(r"CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[1-9¹²³]",
                            part.partition(".")[0].rstrip(), re.IGNORECASE)


def extract_git_skill(data: bytes, path: str | None, candidate: Path) -> str:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        files: dict[str, zipfile.ZipInfo] = {}
        roots: set[str] = set()
        for member in safe_zip_members(archive):
            parts = normalized_archive_path(member.filename).parts
            if len(parts) < 2 or "\\" in member.filename:
                raise SystemExit("Expected one repository archive root.")
            roots.add(parts[0])
            rel = "/".join(parts[1:])
            if rel in files or len(roots) != 1:
                raise SystemExit("Ambiguous repository archive.")
            files[rel] = member
        if path is None:
            paths = [str(PurePosixPath(name).parent) for name in files if PurePosixPath(name).name == "SKILL.md"]
            if len(paths) != 1:
                raise SystemExit("Expected one SKILL.md. Select a skill directory with --path (use . for root).")
            path = paths[0]
        prefix = "" if path == "." else path + "/"
        if prefix + "SKILL.md" not in files:
            raise SystemExit("The selected Git directory must contain SKILL.md.")
        total = 0
        seen: set[str] = set()
        for name, member in files.items():
            if not name.startswith(prefix):
                continue
            relative = name[len(prefix):]
            parts = relative.split("/")
            kind = (member.external_attr >> 16) & 0o170000
            if (kind not in (0, 0o100000) or relative.casefold() in seen or
                    not all(portable_git_component(part) for part in parts)):
                raise SystemExit("Unsupported link, special file or non-portable Git path.")
            seen.add(relative.casefold())
            total += member.file_size
            if total > GIT_SKILL_LIMIT or len(seen) > 2000:
                raise SystemExit("Selected skill exceeds 16 MiB or 2,000 files.")
            target = candidate / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("xb") as output:
                output.write(archive.read(member))
            if os.name != "nt" and member.create_system == 3 and kind == 0o100000:
                # Honor the local umask. Only grant execution to existing readers.
                mode = target.stat().st_mode & 0o666
                executable = (member.external_attr >> 16) & 0o111
                if executable:
                    target.chmod(mode | (executable & (mode >> 2)))
        return path


def install_git_link(args: argparse.Namespace) -> None:
    repository, ref, path = git_link(args.ref, args.git_ref, args.git_path)
    with tempfile.TemporaryDirectory(prefix="capelry-git-") as directory:
        work = Path(directory)
        data = git_archive(repository, ref, work)
        candidate = work / "candidate"
        try:
            path = extract_git_skill(data, path, candidate)
        except (OSError, zipfile.BadZipFile, RuntimeError) as error:
            raise SystemExit("Could not extract the selected skill from the Git archive.") from error
        # The destination is inferred only after frontmatter validation.
        validation = require_valid_skill(candidate, expected_name="")
        name = validation["name"]
        dest = resolve_install_dest(args, name)
        if dest.name != name or (args.name is not None and args.name != name):
            raise SystemExit("Install directory name must match the SKILL.md name.")
        exists = path_exists(dest)
        if not args.dry_run:
            if exists and not args.force:
                raise SystemExit(f"Destination already exists: {dest}\nUse --force to replace it.")
            if exists and (dest.is_symlink() or not (dest / "SKILL.md").is_file()):
                raise SystemExit("Refusing to replace a link or a directory without SKILL.md.")
            dest.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(prefix=f".{name}.install-", dir=str(dest.parent)) as stage:
                staged = shutil.copytree(candidate, Path(stage) / name)
                require_valid_skill(staged)
                replace_skill_dir(dest, staged, keep_backup=False)
    result = {"api": "git", "repository": repository, "ref": ref, "path": path, "skillName": name,
              "destination": str(dest), "target": None if args.dest else args.target,
              "dryRun": args.dry_run, "destinationExists": exists, "trustState": "unverified",
              "validation": {**validation, "path": str(dest / "SKILL.md")},
              "checksumSha256": hashlib.sha256(data).hexdigest(),
              "next": "Review the source and pin a commit before installation." if args.dry_run else
              (target_next_step(args.target, name) if not args.dest else "Reload the active harness.")}
    if args.json_output:
        print_json(result)
        return
    print(f"Unverified Git source {repository} at {ref}, directory {path}")
    print(f"{'Would install' if args.dry_run else 'Installed'} {name} to {dest}")
    if args.dry_run and exists:
        print("Destination exists. Replacement requires --force.")
    print(result["next"])


def command_install(args: argparse.Namespace) -> None:
    if not args.ref.startswith(("urn:ai:", "urn:air:")) and ("://" in args.ref or args.ref.startswith("git@")):
        install_git_link(args)
        return
    if getattr(args, "git_ref", None) is not None or getattr(args, "git_path", None) is not None or getattr(args, "dry_run", False):
        raise SystemExit("--ref, --path and --dry-run require an HTTPS Git link for single installs.")
    base = registry_base(args)
    entry = resolve_ard_entry_for_install(base, args.ref)
    media_type = ard_entry_media_type(entry)
    if not args.json_output:
        print_ard_trust_summary(entry)

    install_name = ard_entry_install_name(entry, args.ref)
    dest, installed_from, checksum, validation = install_ard_entry_for_args(entry, args, install_name)
    skill_name = str(validation["name"])
    result = {
        "registry": base,
        "api": "ard",
        "ref": args.ref,
        "identifier": entry.get("identifier"),
        "slug": ard_slug(entry),
        "mediaType": media_type,
        "trustState": ard_trust_state(entry),
        "target": args.target if not args.dest else None,
        "destination": str(dest),
        "installedFrom": installed_from,
        "skillName": skill_name,
        "validation": validation,
        "next": target_next_step(args.target, skill_name) if not args.dest else "Reload or restart the active harness and confirm the skill is listed.",
    }
    if checksum:
        result["checksumSha256"] = checksum
    if args.json_output:
        print_json({key: value for key, value in result.items() if value is not None})
        return

    print(f"Installed {entry.get('identifier', args.ref)} to {dest}")
    print(f"source: {installed_from}")
    print(f"Validated Agent Skills metadata: {skill_name} ({validation['descriptionLength']} description characters)")
    for warning in validation["warnings"]:
        print(f"warning: {warning}")
    print("Next: " + str(result["next"]))


def confirm_bulk_install(args: argparse.Namespace, count: int, target: str) -> None:
    if args.yes or args.dry_run:
        return
    if not sys.stdin.isatty():
        raise SystemExit("Refusing non-interactive catalog install without --yes")
    answer = input(f"Install {count} ARD entries into {target}? [y/N] ").strip().lower()
    if answer not in {"y", "yes"}:
        raise SystemExit("Catalog install cancelled")


def catalog_install_entries(base: str, catalog: str, limit: int) -> list[dict[str, Any]]:
    entries = ard_agents_entries(base, field=ARD_CATALOG_PATH_FILTER, value=catalog, page_size=limit)
    return [entry for entry in entries if ard_entry_media_type(entry) in ARD_SKILL_MEDIA_TYPES]


def read_ard_workflow(path: Path, limit: int) -> list[dict[str, Any]]:
    """Read a user-selected ARD document. Never discover install instructions implicitly."""
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise SystemExit(f"Cannot read ARD file {path}: {error}") from error
    entries = document.get("entries") if isinstance(document, dict) else None
    if not isinstance(entries, list) or not 1 <= len(entries) <= limit:
        raise SystemExit(f"ARD file must contain between 1 and {limit} entries")
    seen: set[str] = set()
    for index, entry in enumerate(entries, start=1):
        if not isinstance(entry, dict):
            raise SystemExit(f"Invalid ARD entry {index}")
        identifier = entry.get("identifier")
        if not isinstance(identifier, str) or not AIR_IDENTIFIER.fullmatch(identifier) or identifier in seen:
            raise SystemExit(f"Expected a unique urn:air identifier at entry {index}")
        seen.add(identifier)
        name = entry.get("displayName")
        if not isinstance(name, str) or not name.strip() or ("data" in entry) == ("url" in entry):
            raise SystemExit(f"Entry {index} requires displayName and exactly one of data or url")
        media_type = ard_entry_media_type(entry)
        if media_type not in ARD_SKILL_MEDIA_TYPES:
            raise SystemExit(unsupported_ard_install_message(entry))
        if media_type.endswith("+zip"):
            url = ard_archive_url(entry)
            if not isinstance(entry.get("url"), str) or url != entry["url"]:
                raise SystemExit(f"Entry {index} requires a direct skill ZIP url")
        else:
            data = ard_source_descriptor(entry)
            if not data or not (data.get("archiveUrl") or github_parts(str(data.get("repository") or ""))):
                raise SystemExit(f"Entry {index} requires an inline skill source descriptor")
            url = source_descriptor_value(data, entry, "archiveUrl", "com.capelry.sourceArchiveUrl")
        if url is not None and (not isinstance(url, str) or not re.fullmatch(r"https://[^/\s]+/[^\s]+", url)):
            raise SystemExit(f"Entry {index} requires an HTTPS archive URL")
    return entries


def command_install_catalog(args: argparse.Namespace) -> None:
    base = registry_base(args)
    limit = clamp_api_search_limit(args.limit) or API_SEARCH_LIMIT_MAX
    if args.ard_file:
        entries = read_ard_workflow(args.ard_file, limit)
        args.catalog = str(args.ard_file)
    else:
        entries = catalog_install_entries(base, args.catalog, limit)
    destinations: set[str] = set()
    planned: list[dict[str, Any]] = []
    for entry in entries:
        ref = ard_slug(entry) or str(entry.get("identifier") or "")
        dest = resolve_install_dest(args, ard_entry_install_name(entry, ref))
        key = str(dest).casefold()
        if key in destinations:
            raise SystemExit(f"Multiple entries target the same destination: {dest}")
        destinations.add(key)
        planned.append(
            {
                "ref": ref,
                "identifier": entry.get("identifier"),
                "slug": ard_slug(entry),
                "mediaType": ard_entry_media_type(entry),
                "trustState": ard_trust_state(entry),
                "destination": str(dest),
                "skillName": dest.name,
                "wouldReplace": dest.exists(),
            }
        )

    confirm_bulk_install(args, len(planned), args.target)
    if args.dry_run:
        payload = {
            "registry": base,
            "api": "ard",
            "catalog": args.catalog,
            "target": args.target,
            "targetDetails": target_summary(args.target),
            "count": len(planned),
            "limit": limit,
            "dryRun": True,
            "entries": planned,
        }
        if args.json_output:
            print_json(payload)
        else:
            print(f"Would install {len(planned)} supported skill entries from {args.catalog} to {args.target}.")
            for item in planned:
                marker = "replace" if item["wouldReplace"] else "install"
                print(f"- {marker}: {item['slug'] or item['identifier']} -> {item['destination']}")
        return

    results: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    # Cache bytes for adjacent skills in the same repository, never across invocations.
    read_archive = lru_cache(maxsize=1)(fetch_bytes)
    for item, entry in zip(planned, entries):
        try:
            dest, installed_from, checksum, validation = install_ard_entry_for_args(
                entry,
                args,
                str(item["skillName"]),
                read_archive=read_archive,
            )
            result = {
                **item,
                "destination": str(dest),
                "skillName": validation["name"],
                "installed": True,
                "installedFrom": installed_from,
                "validation": validation,
                "next": target_next_step(args.target, str(validation["name"])),
            }
            if checksum:
                result["checksumSha256"] = checksum
            results.append(result)
        except SystemExit as error:
            errors.append({**item, "installed": False, "message": str(error)})
            if not args.keep_going:
                break

    payload = {
        "registry": base,
        "api": "ard",
        "catalog": args.catalog,
        "target": args.target,
        "targetDetails": target_summary(args.target),
        "count": len(results),
        "errorCount": len(errors),
        "limit": limit,
        "installed": results,
        "errors": errors,
    }
    if args.json_output:
        print_json(payload)
        if errors:
            raise SystemExit(1)
        return
    print(f"Installed {len(results)} supported skill entries from {args.catalog} to {args.target}.")
    for result in results:
        print(f"- {result['skillName']}: {result['slug'] or result['identifier']}")
    for error in errors:
        print(f"error: {error['slug'] or error['identifier']}: {error['message']}")
    if errors:
        raise SystemExit(1)
    print("Next: " + target_next_step(args.target, "<skill-name>"))


def strip_yaml_scalar(value: str) -> str:
    value = value.strip()
    if " #" in value:
        value = value.split(" #", 1)[0].strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
        return value[1:-1]
    return value


def yaml_section_value(text: str, section: str, key: str) -> str | None:
    in_section = False
    section_pattern = re.compile(rf"^{re.escape(section)}:\s*$")
    key_pattern = re.compile(rf"^\s+{re.escape(key)}:\s*(?P<value>.*?)\s*$")

    for line in text.splitlines():
        if section_pattern.match(line):
            in_section = True
            continue
        if in_section:
            if line and not line.startswith((" ", "\t")):
                break
            match = key_pattern.match(line)
            if match:
                return strip_yaml_scalar(match.group("value"))
    return None


def self_skill_dir() -> Path:
    return Path(__file__).resolve().parents[1]


def self_manifest_text(skill_dir: Path) -> str:
    manifest = skill_dir / "capability.yaml"
    try:
        return manifest.read_text(encoding="utf-8")
    except OSError as error:
        raise SystemExit(f"Unable to read {manifest}: {error}") from error


def self_manifest_value(skill_dir: Path, section: str, key: str) -> str | None:
    return yaml_section_value(self_manifest_text(skill_dir), section, key)


def self_local_version(skill_dir: Path) -> str:
    return self_manifest_value(skill_dir, "metadata", "version") or "unknown"


def split_github_slug(slug: str) -> tuple[str, str]:
    owner, _, repo = slug.partition("/")
    if not owner or not repo:
        raise SystemExit(f"Invalid GitHub repository slug: {slug}")
    return owner, repo


def semver_tuple(version: str) -> tuple[int, int, int] | None:
    match = re.match(r"^v?(\d+)\.(\d+)\.(\d+)(?:[-+].*)?$", version.strip())
    if not match:
        return None
    return tuple(int(part) for part in match.groups())


def is_self_release_tag(value: str) -> bool:
    return bool(re.match(r"^v\d+\.\d+\.\d+$", value.strip()))


def latest_self_ref() -> dict[str, str | None]:
    """Return the highest stable vX.X.X GitHub release/tag for this skill."""
    owner, repo = split_github_slug(SELF_GITHUB_REPOSITORY)
    candidates: list[dict[str, str | None]] = []

    releases = fetch_github_json(f"https://api.github.com/repos/{owner}/{repo}/releases?per_page=50", allow_404=True)
    if isinstance(releases, list):
        for release in releases:
            if not isinstance(release, dict) or release.get("draft") or release.get("prerelease"):
                continue
            tag = release.get("tag_name")
            if isinstance(tag, str) and is_self_release_tag(tag):
                candidates.append(
                    {
                        "ref": tag.strip(),
                        "source": "github-release",
                        "url": release.get("html_url") if isinstance(release.get("html_url"), str) else None,
                    }
                )

    tags = fetch_github_json(f"https://api.github.com/repos/{owner}/{repo}/tags?per_page=100", allow_404=True)
    if isinstance(tags, list):
        known_refs = {candidate["ref"] for candidate in candidates}
        for entry in tags:
            tag = entry.get("name") if isinstance(entry, dict) else None
            if isinstance(tag, str) and is_self_release_tag(tag) and tag.strip() not in known_refs:
                candidates.append(
                    {
                        "ref": tag.strip(),
                        "source": "github-tag",
                        "url": f"https://github.com/{SELF_GITHUB_REPOSITORY}/releases/tag/{urllib.parse.quote(tag.strip())}",
                    }
                )

    if candidates:
        return max(candidates, key=lambda item: semver_tuple(str(item["ref"])) or (-1, -1, -1))

    return {
        "ref": SELF_DEFAULT_REF,
        "source": "default-branch",
        "url": f"https://github.com/{SELF_GITHUB_REPOSITORY}/tree/{SELF_DEFAULT_REF}",
    }


def remote_self_manifest(ref: str) -> str:
    owner, repo = split_github_slug(SELF_GITHUB_REPOSITORY)
    manifest_path = f"{SELF_SOURCE_PATH}/capability.yaml"
    archive_error: BaseException | None = None
    try:
        return github_archive_file_bytes(owner, repo, manifest_path, ref).decode("utf-8")
    except (SystemExit, zipfile.BadZipFile) as error:
        archive_error = error

    try:
        payload = fetch_github_json(github_api_url(owner, repo, manifest_path, ref))
        if not isinstance(payload, dict) or payload.get("type") != "file" or not isinstance(payload.get("download_url"), str):
            raise SystemExit(f"Could not read capability.yaml from {SELF_GITHUB_REPOSITORY}@{ref}")
        return fetch_github_bytes(payload["download_url"]).decode("utf-8")
    except SystemExit as error:
        raise SystemExit(f"{error}\n\nGitHub archive manifest fallback also failed:\n{archive_error}") from error


def remote_self_version(ref: str) -> str:
    version = yaml_section_value(remote_self_manifest(ref), "metadata", "version")
    if not version:
        raise SystemExit(f"Remote capability.yaml at {SELF_GITHUB_REPOSITORY}@{ref} did not declare metadata.version")
    return version


def version_status(local_version: str, remote_version: str) -> str:
    if local_version == remote_version:
        return "current"
    local_semver = semver_tuple(local_version)
    remote_semver = semver_tuple(remote_version)
    if local_semver and remote_semver:
        if local_semver < remote_semver:
            return "update-available"
        if local_semver > remote_semver:
            return "local-newer"
        return "current"
    return "different"


def self_update_info(ref_override: str | None = None) -> dict[str, Any]:
    skill_dir = self_skill_dir()
    latest = (
        {
            "ref": ref_override,
            "source": "explicit-ref",
            "url": f"https://github.com/{SELF_GITHUB_REPOSITORY}/tree/{urllib.parse.quote(ref_override)}",
        }
        if ref_override
        else latest_self_ref()
    )
    ref = latest["ref"]
    if not isinstance(ref, str) or not ref:
        raise SystemExit("Unable to determine a GitHub ref for Capelry self-update")
    local_version = self_local_version(skill_dir)
    remote_version = remote_self_version(ref)
    return {
        "skillDir": str(skill_dir),
        "repository": f"https://github.com/{SELF_GITHUB_REPOSITORY}",
        "sourcePath": SELF_SOURCE_PATH,
        "localVersion": local_version,
        "remoteVersion": remote_version,
        "remoteRef": ref,
        "remoteRefSource": latest.get("source"),
        "remoteUrl": latest.get("url"),
        "status": version_status(local_version, remote_version),
    }


def print_self_update_info(info: dict[str, Any]) -> None:
    print(f"Capelry skill version: {info['localVersion']}")
    print(f"installed at: {info['skillDir']}")
    print(f"latest GitHub ref: {info['remoteRef']} ({info['remoteRefSource']})")
    print(f"latest skill version: {info['remoteVersion']}")
    print(f"status: {info['status']}")
    if info.get("remoteUrl"):
        print(f"release: {info['remoteUrl']}")
    if info["status"] == "update-available":
        print(f"update: {script_invocation()} self-update --yes")


def command_version(args: argparse.Namespace) -> None:
    info = self_update_info(args.ref)
    if args.json_output:
        print_json(info)
    else:
        print_self_update_info(info)
    if args.check and info["status"] == "update-available":
        raise SystemExit(1)


def confirm_self_update(args: argparse.Namespace, info: dict[str, Any]) -> None:
    if args.yes or args.dry_run:
        return
    if not sys.stdin.isatty():
        raise SystemExit("Refusing non-interactive self-update without --yes")
    answer = input(
        f"Replace {info['skillDir']} with Capelry {info['remoteVersion']} from {info['remoteRef']}? [y/N] "
    ).strip().lower()
    if answer not in {"y", "yes"}:
        raise SystemExit("Self-update cancelled")


def confirm_sync_install(args: argparse.Namespace, info: dict[str, Any]) -> None:
    if args.yes or args.dry_run:
        return
    if not sys.stdin.isatty():
        raise SystemExit("Refusing non-interactive local sync without --yes")
    answer = input(
        f"Replace {info['destDir']} with local Capelry skill from {info['sourceDir']}? [y/N] "
    ).strip().lower()
    if answer not in {"y", "yes"}:
        raise SystemExit("Local sync cancelled")


def validate_downloaded_self_skill(dest: Path) -> None:
    required = ["SKILL.md", "capability.yaml", "scripts/capelry.py", "scripts/bootstrap.py"]
    missing = [item for item in required if not (dest / item).exists()]
    if missing:
        raise SystemExit("Downloaded Capelry skill is incomplete; missing: " + ", ".join(missing))
    require_valid_skill(dest, expected_name="capelry")


def path_exists(path: Path) -> bool:
    return path.exists() or path.is_symlink()


def remove_path(path: Path) -> None:
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    else:
        path.unlink(missing_ok=True)


def backup_archive_path_for(dest: Path) -> Path:
    stamp = int(time.time())
    candidate = dest.parent / f".{dest.name}.backup-{stamp}.zip"
    index = 1
    while candidate.exists():
        candidate = dest.parent / f".{dest.name}.backup-{stamp}-{index}.zip"
        index += 1
    return candidate


def create_path_archive(source: Path, archive: Path) -> None:
    archive.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        if source.is_dir():
            for path in source.rglob("*"):
                if path.is_dir():
                    continue
                zf.write(path, Path(source.name) / path.relative_to(source))
        else:
            zf.write(source, source.name)


def replace_skill_dir(dest: Path, new_dir: Path, *, keep_backup: bool) -> Path | None:
    backup: Path | None = None
    temp_old_parent: Path | None = None
    temp_old: Path | None = None
    preserve_old_temp = False
    dest.parent.mkdir(parents=True, exist_ok=True)
    if path_exists(dest):
        if keep_backup:
            backup = backup_archive_path_for(dest)
            create_path_archive(dest, backup)
        temp_old_parent = Path(tempfile.mkdtemp(prefix=f".{dest.name}.old-", dir=str(dest.parent)))
        temp_old = temp_old_parent / dest.name
        shutil.move(str(dest), str(temp_old))
    try:
        shutil.move(str(new_dir), str(dest))
    except BaseException:
        try:
            if path_exists(dest):
                remove_path(dest)
            if temp_old and path_exists(temp_old):
                shutil.move(str(temp_old), str(dest))
        except BaseException as rollback_error:
            preserve_old_temp = bool(temp_old and path_exists(temp_old))
            location = str(temp_old) if preserve_old_temp else "unavailable"
            raise RuntimeError(
                f"Skill replacement and rollback both failed; the previous install is preserved at {location}"
            ) from rollback_error
        if backup and backup.exists():
            backup.unlink()
        raise
    finally:
        if temp_old_parent and temp_old_parent.exists() and not preserve_old_temp:
            shutil.rmtree(temp_old_parent, ignore_errors=True)
    return backup


def resolve_sync_install_dest(args: argparse.Namespace) -> Path:
    if args.dest:
        return Path(args.dest).expanduser()
    return Path(TARGET_ROOTS[args.target]).expanduser() / args.name


def sync_ignore(_directory: str, names: list[str]) -> set[str]:
    ignored = {"__pycache__", ".DS_Store"}
    ignored.update(name for name in names if name.endswith((".pyc", ".pyo")))
    return ignored.intersection(names)


def sync_install_info(args: argparse.Namespace) -> dict[str, Any]:
    source_dir = Path(args.source).expanduser().resolve() if args.source else self_skill_dir()
    dest_dir = resolve_sync_install_dest(args).resolve()
    if source_dir == dest_dir:
        raise SystemExit("Local sync source and destination are the same directory")
    validate_downloaded_self_skill(source_dir)
    if dest_dir.name != "capelry":
        raise SystemExit("Capelry must be installed in a directory named 'capelry' for cross-harness compatibility")
    dest_version = self_local_version(dest_dir) if dest_dir.exists() else None
    return {
        "sourceDir": str(source_dir),
        "destDir": str(dest_dir),
        "target": None if args.dest else args.target,
        "sourceVersion": self_local_version(source_dir),
        "destVersion": dest_version,
        "backupPolicy": "archive" if not args.no_backup else "none",
    }


def copy_local_skill_source(source_dir: Path, dest_dir: Path, *, keep_backup: bool) -> Path | None:
    dest_dir.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=f".{dest_dir.name}.sync-", dir=str(dest_dir.parent)) as temp_root:
        candidate = Path(temp_root) / "capelry"
        shutil.copytree(source_dir, candidate, ignore=sync_ignore)
        validate_downloaded_self_skill(candidate)
        return replace_skill_dir(dest_dir, candidate, keep_backup=keep_backup)


def source_checkout_root(skill_dir: Path) -> Path | None:
    for parent in skill_dir.parents:
        if (parent / ".git").exists() and (parent / SELF_SOURCE_PATH).resolve() == skill_dir:
            return parent
    return None


def command_self_update(args: argparse.Namespace) -> None:
    info = self_update_info(args.ref)
    if info["status"] != "update-available" and not args.force:
        message = "already current" if info["status"] == "current" else "remote ref is not newer"
        if args.json_output:
            print_json({**info, "updated": False, "message": message})
        else:
            print_self_update_info(info)
            print(f"No update applied: {message}. Use --force to install from GitHub anyway.")
        return

    confirm_self_update(args, info)
    if args.dry_run:
        if args.json_output:
            print_json({**info, "updated": False, "dryRun": True})
        else:
            print_self_update_info(info)
            print("Dry run only; no files changed.")
        return

    skill_dir = Path(info["skillDir"])
    checkout_root = source_checkout_root(skill_dir)
    if checkout_root and not args.allow_source_checkout:
        raise SystemExit(
            f"Refusing to self-update source checkout at {checkout_root}. "
            "Use git to update the repository, or pass --allow-source-checkout if you really want to replace it."
        )

    owner, repo = split_github_slug(SELF_GITHUB_REPOSITORY)
    skill_dir.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=f".{skill_dir.name}.update-", dir=str(skill_dir.parent)) as temp_root:
        candidate = Path(temp_root) / "capelry"
        archive_error: BaseException | None = None
        try:
            download_github_archive_path(owner, repo, SELF_SOURCE_PATH, str(info["remoteRef"]), candidate, force=True)
        except (SystemExit, zipfile.BadZipFile) as error:
            archive_error = error
            shutil.rmtree(candidate, ignore_errors=True)
            candidate.mkdir(parents=True, exist_ok=True)
            try:
                download_github_path(owner, repo, SELF_SOURCE_PATH, str(info["remoteRef"]), candidate, SELF_SOURCE_PATH)
            except SystemExit as api_error:
                shutil.rmtree(candidate, ignore_errors=True)
                raise SystemExit(f"{api_error}\n\nGitHub archive self-update download also failed:\n{archive_error}") from api_error
        validate_downloaded_self_skill(candidate)
        backup = replace_skill_dir(skill_dir, candidate, keep_backup=args.keep_backup)

    next_step = "Reload or restart the active harness and confirm capelry appears in its skills list."
    result = {**info, "updated": True, "backup": str(backup) if backup else None, "next": next_step}
    if args.json_output:
        print_json(result)
        return

    print(f"Updated Capelry skill to {info['remoteVersion']} from {info['remoteRef']}.")
    if backup:
        print(f"backup: {backup}")
    print("Next: " + next_step)


def command_sync_install(args: argparse.Namespace) -> None:
    info = sync_install_info(args)
    confirm_sync_install(args, info)
    if args.dry_run:
        if args.json_output:
            print_json({**info, "updated": False, "dryRun": True})
        else:
            print(f"Local Capelry source: {info['sourceDir']} ({info['sourceVersion']})")
            print(f"Destination: {info['destDir']} ({info['destVersion'] or 'not installed'})")
            print(f"Backup policy: {info['backupPolicy']}")
            print("Dry run only; no files changed.")
        return

    backup = copy_local_skill_source(
        Path(info["sourceDir"]),
        Path(info["destDir"]),
        keep_backup=not args.no_backup,
    )
    next_step = (
        target_next_step(args.target, "capelry")
        if not args.dest
        else "Reload or restart the active harness and confirm capelry appears in its skills list."
    )
    result = {**info, "updated": True, "backup": str(backup) if backup else None, "next": next_step}
    if args.json_output:
        print_json(result)
        return

    print(f"Synced local Capelry skill from {info['sourceDir']} to {info['destDir']}.")
    if backup:
        print(f"backup: {backup}")
    print("Next: " + next_step)


def add_json_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--json",
        dest="json_output",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Emit machine-readable JSON output",
    )


def add_install_snippet_argument(parser: argparse.ArgumentParser, default: str | None = None) -> None:
    parser.add_argument(
        "--install-snippet",
        nargs="?",
        const="agents-project",
        default=default,
        choices=sorted(TARGET_ROOTS),
        help="Include a python3 install command for the given target, e.g. pi-project",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Search, inspect, install, and update ARD resources from Capelry")
    parser.add_argument("--registry", help=f"Registry base URL (default: {DEFAULT_REGISTRY} or CAPELRY_REGISTRY_URL)")
    parser.add_argument("--json", dest="json_output", action="store_true", help="Emit machine-readable JSON output")
    parser.set_defaults(json_output=False)
    subparsers = parser.add_subparsers(dest="command", required=True)

    search = subparsers.add_parser("search", help="Search ARD resources")
    search.add_argument("query")
    search.add_argument("--limit", type=int, default=20)
    search.add_argument("--expand", action="store_true", help="Search related terms when an exact phrase is too narrow")
    search.add_argument(
        "--max-queries",
        type=int,
        default=DEFAULT_QUERY_BUDGET,
        help=f"Maximum requests used with --expand (default: {DEFAULT_QUERY_BUDGET}, max: {MAX_QUERY_BUDGET})",
    )
    search.add_argument("--type", dest="package_type", help="Filter by package type, e.g. skill, agent, prompt")
    search.add_argument("--media-type", action="append", help="ARD media type filter; repeat or comma-separate values")
    search.add_argument("--publisher", action="append", help="ARD publisher filter; repeat or comma-separate values")
    search.add_argument("--trust-state", action="append", help="ARD trust-state filter; repeat or comma-separate values")
    search.add_argument("--catalog", action="append", help="Catalog path filter namespace/catalog; repeat or comma-separate values")
    search.add_argument("--catalog-slug", action="append", help="Catalog slug filter; repeat or comma-separate values")
    search.add_argument("--catalog-url", action="append", help="Catalog URL filter; repeat or comma-separate values")
    search.add_argument("--slug", action="append", help="Exact resource slug namespace/catalog/resource; repeat or comma-separate values")
    search.add_argument("--filter", dest="ard_filter", action="append", help="Generic ARD filter FIELD=VALUE; repeat or comma-separate values")
    search.add_argument("--federation", choices=("none", "referrals", "auto"), default="none", help="ARD federation mode")
    search.add_argument("--source", help="Filter by source repository URL or GitHub owner/repo")
    search.add_argument("--status", help="Compatibility no-op: current public ARD routes do not expose status filters")
    search.add_argument("--domain", help="Compatibility no-op: use query terms or --filter on supported ARD fields")
    search.add_argument("--phase", help="Compatibility no-op: use query terms or --filter on supported ARD fields")
    add_install_snippet_argument(search)
    search.add_argument("--explain-relevance", action="store_true", help="Explain why each result may be relevant")
    add_json_argument(search)
    search.set_defaults(func=command_search)

    explore = subparsers.add_parser("explore", help="Explore ARD facet buckets from /explore")
    explore.add_argument("query", nargs="?", help="Optional text query for facet scoping")
    explore.add_argument("--field", action="append", help="Facet field; repeat or comma-separate values")
    explore.add_argument("--limit", type=int, default=10, help="Facet bucket limit")
    explore.add_argument("--type", dest="package_type", help="Filter by package type, e.g. skill, agent, prompt")
    explore.add_argument("--media-type", action="append", help="ARD media type filter; repeat or comma-separate values")
    explore.add_argument("--publisher", action="append", help="ARD publisher filter; repeat or comma-separate values")
    explore.add_argument("--trust-state", action="append", help="ARD trust-state filter; repeat or comma-separate values")
    explore.add_argument("--catalog", action="append", help="Catalog path filter namespace/catalog; repeat or comma-separate values")
    explore.add_argument("--catalog-slug", action="append", help="Catalog slug filter; repeat or comma-separate values")
    explore.add_argument("--catalog-url", action="append", help="Catalog URL filter; repeat or comma-separate values")
    explore.add_argument("--slug", action="append", help="Exact resource slug namespace/catalog/resource; repeat or comma-separate values")
    explore.add_argument("--source", help="Filter by source repository URL or GitHub owner/repo")
    explore.add_argument("--filter", dest="ard_filter", action="append", help="Generic ARD filter FIELD=VALUE; repeat or comma-separate values")
    explore.add_argument("--status", help="Compatibility no-op: current public ARD routes do not expose status filters")
    explore.add_argument("--domain", help="Compatibility no-op: use query terms or --filter on supported ARD fields")
    explore.add_argument("--phase", help="Compatibility no-op: use query terms or --filter on supported ARD fields")
    add_json_argument(explore)
    explore.set_defaults(func=command_explore)

    discover = subparsers.add_parser("discover", help="Search related ARD queries, rank results, and print a shortlist")
    discover.add_argument("query")
    discover.add_argument("--query", dest="extra_query", action="append", help="Additional related query; repeat or comma-separate")
    discover.add_argument(
        "--top",
        type=int,
        default=DEFAULT_DISCOVERY_TOP,
        help=f"Number of shortlist entries to return (default: {DEFAULT_DISCOVERY_TOP}, max: 25)",
    )
    discover.add_argument(
        "--search-limit",
        type=int,
        default=DEFAULT_DISCOVERY_SEARCH_LIMIT,
        help=f"Per-query result limit before dedupe (default: {DEFAULT_DISCOVERY_SEARCH_LIMIT})",
    )
    discover.add_argument(
        "--max-queries",
        type=int,
        default=DEFAULT_QUERY_BUDGET,
        help=f"Maximum search requests (default: {DEFAULT_QUERY_BUDGET}, max: {MAX_QUERY_BUDGET})",
    )
    discover.add_argument("--no-expand", action="store_true", help="Use only the compact user query plus explicit --query values")
    discover.add_argument("--type", dest="package_type", default="skill", help="Filter by package type (default: skill)")
    discover.add_argument("--media-type", action="append", help="ARD media type filter; repeat or comma-separate values")
    discover.add_argument("--publisher", action="append", help="ARD publisher filter; repeat or comma-separate values")
    discover.add_argument("--trust-state", action="append", help="ARD trust-state filter; repeat or comma-separate values")
    discover.add_argument("--catalog", action="append", help="Catalog path filter namespace/catalog; repeat or comma-separate values")
    discover.add_argument("--catalog-slug", action="append", help="Catalog slug filter; repeat or comma-separate values")
    discover.add_argument("--catalog-url", action="append", help="Catalog URL filter; repeat or comma-separate values")
    discover.add_argument("--slug", action="append", help="Exact resource slug namespace/catalog/resource; repeat or comma-separate values")
    discover.add_argument("--filter", dest="ard_filter", action="append", help="Generic ARD filter FIELD=VALUE; repeat or comma-separate values")
    discover.add_argument("--federation", choices=("none", "referrals", "auto"), default="none", help="ARD federation mode")
    discover.add_argument("--source", help="Filter by source repository URL or GitHub owner/repo")
    discover.add_argument("--status", help="Compatibility no-op: current public ARD routes do not expose status filters")
    discover.add_argument("--domain", help="Compatibility no-op: use query terms or --filter on supported ARD fields")
    discover.add_argument("--phase", help="Compatibility no-op: use query terms or --filter on supported ARD fields")
    add_install_snippet_argument(discover)
    add_json_argument(discover)
    discover.set_defaults(func=command_discover)

    info = subparsers.add_parser("info", help="Show ARD entry details")
    info.add_argument("ref", help="ARD slug namespace/catalog/resource or urn:air:... (legacy urn:ai:... accepted)")
    add_install_snippet_argument(info)
    add_json_argument(info)
    info.set_defaults(func=command_info)

    bulk_info = subparsers.add_parser(
        "bulk-info",
        aliases=["batch-info"],
        help="Bulk-inspect up to 25 ARD identifiers or slugs with /agents",
    )
    bulk_info.add_argument("refs", nargs="+", help="Refs as space-separated or comma-separated ARD identifiers or slugs")
    add_install_snippet_argument(bulk_info)
    add_json_argument(bulk_info)
    bulk_info.set_defaults(func=command_bulk_info)

    targets = subparsers.add_parser("targets", help="List verified coding-harness install targets and paths")
    targets.add_argument("--harness", help="Filter by harness or target name")
    targets.add_argument("--scope", choices=("project", "global"), help="Filter by install scope")
    add_json_argument(targets)
    targets.set_defaults(func=command_targets)

    validate_skill = subparsers.add_parser(
        "validate-skill",
        aliases=["validate"],
        help="Validate a skill directory against portable Agent Skills requirements",
    )
    validate_skill.add_argument("path", help="Skill directory or SKILL.md path")
    add_json_argument(validate_skill)
    validate_skill.set_defaults(func=command_validate_skill)

    install = subparsers.add_parser("install", help="Install an Agent Skill from ARD or public HTTPS Git")
    install.add_argument("ref", help="HTTPS Git URL, ARD slug namespace/catalog/resource or urn:air:... (legacy urn:ai:... accepted)")
    install.add_argument("--target", choices=sorted(TARGET_ROOTS), default="agents-project")
    install.add_argument("--dest", help="Exact destination directory")
    install.add_argument("--name", help="Install directory name override; must match SKILL.md name")
    install.add_argument("--force", action="store_true", help="Replace an existing destination")
    install.add_argument("--ref", dest="git_ref", help="HTTPS Git branch, tag or commit (default HEAD)")
    install.add_argument("--path", dest="git_path", help="Skill directory in the Git repository")
    install.add_argument("--dry-run", action="store_true", help="Preview a Git install without changing the destination")
    add_json_argument(install)
    install.set_defaults(func=command_install)

    install_catalog = subparsers.add_parser("install-catalog", help="Install all supported skills from an ARD catalog path")
    catalog_source = install_catalog.add_mutually_exclusive_group(required=True)
    catalog_source.add_argument("--ard-file", type=Path, help="Reviewed local ARD 0.91 JSON file of skill entries")
    catalog_source.add_argument("catalog", nargs="?", help="Catalog path namespace/catalog, e.g. y30k/ai-capabilities")
    install_catalog.add_argument("--target", choices=sorted(TARGET_ROOTS), default="agents-project")
    install_catalog.add_argument("--force", action="store_true", help="Replace existing skill directories")
    install_catalog.add_argument("--yes", "-y", action="store_true", help="Skip confirmation for non-interactive catalog installs")
    install_catalog.add_argument("--dry-run", action="store_true", help="Show what would be installed without writing files")
    install_catalog.add_argument("--limit", type=int, default=API_SEARCH_LIMIT_MAX, help="Maximum catalog entries to inspect (max 100)")
    install_catalog.add_argument("--keep-going", action="store_true", help="Continue installing after an individual entry fails")
    add_json_argument(install_catalog)
    install_catalog.set_defaults(func=command_install_catalog, dest=None, name=None)

    version = subparsers.add_parser(
        "version",
        aliases=["check-update"],
        help="Show this Capelry skill version and the latest GitHub vX.X.X release/tag",
    )
    version.add_argument("--ref", help="Compare against a specific GitHub ref or tag, e.g. vX.Y.Z")
    version.add_argument("--check", action="store_true", help="Exit with code 1 when an update is available")
    add_json_argument(version)
    version.set_defaults(func=command_version)

    self_update = subparsers.add_parser(
        "self-update",
        aliases=["update", "upgrade"],
        help="Replace this installed Capelry skill with the latest GitHub vX.X.X release/tag",
    )
    self_update.add_argument("--ref", help="Install a specific GitHub ref or tag, e.g. vX.Y.Z")
    self_update.add_argument("--yes", "-y", action="store_true", help="Skip confirmation for non-interactive updates")
    self_update.add_argument("--dry-run", action="store_true", help="Show what would change without writing files")
    self_update.add_argument("--force", action="store_true", help="Reinstall even when the remote ref is not newer")
    self_update.add_argument("--keep-backup", action="store_true", help="Keep the previous skill directory as a .zip archive backup")
    self_update.add_argument(
        "--allow-source-checkout",
        action="store_true",
        help="Allow replacing a checked-out capelry-skills source tree; normally use git instead",
    )
    add_json_argument(self_update)
    self_update.set_defaults(func=command_self_update)

    sync_install = subparsers.add_parser(
        "sync-install",
        aliases=["install-local", "dev-install"],
        help="Copy this local Capelry skill source to a project/global skill directory",
    )
    sync_install.add_argument(
        "--source",
        help="Local Capelry skill source directory (default: the directory containing this script)",
    )
    sync_install.add_argument(
        "--target",
        choices=sorted(TARGET_ROOTS),
        default="agents-project",
        help="Known install target when --dest is omitted",
    )
    sync_install.add_argument("--name", default="capelry", help="Install directory name under the target skills dir")
    sync_install.add_argument("--dest", help="Exact destination directory; overrides --target/name")
    sync_install.add_argument("--yes", "-y", action="store_true", help="Skip confirmation for non-interactive local sync")
    sync_install.add_argument("--dry-run", action="store_true", help="Show what would change without writing files")
    sync_install.add_argument("--no-backup", action="store_true", help="Do not keep a .zip archive backup of the previous destination")
    add_json_argument(sync_install)
    sync_install.set_defaults(func=command_sync_install)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    args.func(args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
