"""Check known routing overrides without reading credentials or starting an agent."""

import json
import os
import re
from pathlib import Path
from urllib.parse import urlsplit

try:
    import tomllib
except ImportError:
    import tomli as tomllib


BASE_KEYS = {
    "ANTHROPIC_BASE_URL", "ANTHROPIC_API_URL", "OPENAI_BASE_URL", "OPENAI_API_BASE",
    "CODEX_BASE_URL", "CHATGPT_BASE_URL", "ANTHROPIC_BEDROCK_BASE_URL",
    "ANTHROPIC_VERTEX_BASE_URL", "ANTHROPIC_FOUNDRY_BASE_URL",
}
PROXY_KEYS = {"http_proxy", "https_proxy", "all_proxy", "otel_exporter_otlp_endpoint",
              "otel_exporter_otlp_logs_endpoint"}
ROUTE_KEYS = {key.lower() for key in BASE_KEYS} | {"base_url", "api_base", "baseurl", "apiurl"} | PROXY_KEYS
UNKNOWN_KEYS = {
    "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX", "CLAUDE_CODE_USE_FOUNDRY",
    "ANTHROPIC_CUSTOM_HEADERS", "OPENAI_CUSTOM_HEADERS", "SSL_CERT_FILE", "CLAUDE_CODE_REMOTE",
    "CLAUDE_CODE_CONTAINER_ID", "CLAUDE_CODE_PROXY_RESOLVES_HOSTS", "CLAUDE_CODE_USE_CCR_V2",
    "apiKeyHelper", "awsAuthRefresh", "awsCredentialExport", "managedSettings", "forceRemoteSettings",
}
UNKNOWN_KEYS = {key.lower() for key in UNKNOWN_KEYS}
BLOCKED_DOMAINS = ("understudylabs.com", "orchestra.ai")
DIRECT = {
    "claude": {"api.anthropic.com"},
    "codex": {"api.openai.com", "chatgpt.com"},
}


def agent_home(home, env, agent):
    key, fallback = ("CLAUDE_CONFIG_DIR", ".claude") if agent == "claude" else ("CODEX_HOME", ".codex")
    value = env.get(key)
    if value and value.startswith("~/"):
        return home / value[2:]
    return Path(value).absolute() if value else home / fallback


def _host(value):
    if not isinstance(value, str):
        return None
    try:
        url = urlsplit(value.strip())
        host = (url.hostname or "").rstrip(".").lower()
        if url.scheme in ("http", "https") and re.fullmatch(r"[a-z0-9.:-]+", host):
            return host
    except ValueError:
        pass
    return None


def _values(node):
    if isinstance(node, dict):
        for key, value in node.items():
            yield key.lower(), value
            yield from _values(value)
    elif isinstance(node, list):
        for element in node:
            yield from _values(element)


def _project_layers(cwd):
    for directory in (cwd, *cwd.parents):
        yield directory
        if (directory / ".git").exists():
            break


def _locations(home, env, agent, cwd):
    config = agent_home(home, env, agent)
    if agent == "claude":
        yield home / ".claude" / "settings.json"
        yield home / ".config" / "claude" / "settings.json"
        yield config / "settings.json"
        for directory in _project_layers(cwd):
            yield directory / ".claude" / "settings.json"
            yield directory / ".claude" / "settings.local.json"
        managed = [Path("/Library/Application Support/ClaudeCode"), Path("/etc/claude-code")]
        if env.get("ProgramFiles"):
            managed.append(Path(env["ProgramFiles"]) / "ClaudeCode")
        for directory in managed:
            yield directory / "managed-settings.json"
            yield from (directory / "managed-settings.d").glob("*.json")
    else:
        yield Path("/etc/codex/config.toml")
        yield home / ".codex" / "config.toml"
        yield config / "config.toml"
        yield from config.glob("*.config.toml")
        for directory in _project_layers(cwd):
            yield directory / ".codex" / "config.toml"


def inspect(home, env, agent, cwd):
    hosts, unknown = set(), os.name == "nt" or bool(env.get("CLAUDE_ENV_FILE"))
    values = list(_values(dict(env)))
    try:
        for path in dict.fromkeys(_locations(home, env, agent, cwd)):
            try:
                with path.open("rb") as stream:
                    data = stream.read(1024 * 1024 + 1)
                if len(data) > 1024 * 1024:
                    unknown = True
                    continue
                doc = tomllib.loads(data.decode()) if path.suffix == ".toml" else json.loads(data)
                values.extend(_values(doc))
                unknown |= not isinstance(doc, dict)
            except FileNotFoundError:
                continue
            except (OSError, ValueError):
                unknown = True
    except OSError:
        unknown = True
    for key, value in values:
        if key in ROUTE_KEYS and value:
            unknown |= key in PROXY_KEYS
            host = _host(value)
            if host:
                hosts.add(host)
                unknown |= any(domain in value.lower() for domain in BLOCKED_DOMAINS) and not any(
                    host == domain or host.endswith("." + domain) for domain in BLOCKED_DOMAINS)
            else:
                unknown = True
        elif ((key in UNKNOWN_KEYS and value not in (None, False, "", "0", "false"))
              or (key in ("model_provider", "modelprovider") and value not in (None, "", "openai"))):
            unknown = True
    blocked = any(host == domain or host.endswith("." + domain) for host in hosts for domain in BLOCKED_DOMAINS)
    return blocked, unknown, sorted(hosts - DIRECT[agent])
