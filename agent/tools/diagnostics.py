"""Shell diagnostics and HTTP health-check tools."""
from __future__ import annotations

import asyncio
import shlex
import time

import httpx

from config import config

_HTTP_TIMEOUT = 15
_CMD_TIMEOUT = 20

# Map tool-visible command names to actual executables and allowed flags
_SAFE_COMMANDS: dict[str, str] = {
    "ping": "ping",
    "curl": "curl",
    "nslookup": "nslookup",
    "dig": "dig",
    "netstat": "netstat",
    "ss": "ss",
    "ps": "ps",
    "df": "df",
    "free": "free",
    "uptime": "uptime",
    "hostname": "hostname",
}


async def run_shell_command(command: str, args: list[str]) -> str:
    """Run a whitelisted diagnostic shell command."""
    if command not in _SAFE_COMMANDS:
        allowed = ", ".join(sorted(_SAFE_COMMANDS))
        return f"Command '{command}' is not allowed. Allowed commands: {allowed}"

    # Sanitize args — no shell metacharacters
    sanitized = []
    for arg in args[:20]:  # cap number of args
        s = str(arg).strip()
        # Reject anything that looks like shell injection
        if any(c in s for c in (";", "&", "|", "`", "$", "(", ")", ">", "<", "\n", "\r")):
            return f"Argument contains disallowed characters: {s!r}"
        sanitized.append(s)

    cmd = [_SAFE_COMMANDS[command]] + sanitized
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=_CMD_TIMEOUT)
        output = stdout.decode(errors="replace").strip()
        err = stderr.decode(errors="replace").strip()
        result = output or err or "(no output)"
        # Truncate to avoid flooding the context
        if len(result) > 3000:
            result = result[:3000] + f"\n... (truncated, {len(result)} total chars)"
        return f"$ {' '.join(cmd)}\n{result}"
    except asyncio.TimeoutError:
        return f"Command timed out after {_CMD_TIMEOUT}s: {' '.join(cmd)}"
    except FileNotFoundError:
        return f"Command not found on this system: {command}"
    except Exception as e:
        return f"Command execution error: {e}"


async def check_http_endpoint(url: str, method: str = "GET", timeout: int = 10) -> str:
    """Perform an HTTP health check against a URL."""
    method = method.upper()
    if method not in ("GET", "HEAD", "POST"):
        return f"Method {method!r} not allowed. Use GET, HEAD, or POST."

    try:
        start = time.monotonic()
        async with httpx.AsyncClient(follow_redirects=True) as client:
            resp = await client.request(method, url, timeout=min(timeout, _HTTP_TIMEOUT))
        elapsed_ms = (time.monotonic() - start) * 1000

        lines = [
            f"HTTP {method} {url}",
            f"Status: {resp.status_code} {resp.reason_phrase}",
            f"Latency: {elapsed_ms:.1f}ms",
        ]
        # Include a snippet of the response body for non-2xx
        if resp.status_code >= 400:
            body = resp.text[:500].strip()
            if body:
                lines.append(f"Body: {body}")
        # Key headers
        for h in ("content-type", "x-request-id", "x-trace-id", "server"):
            if h in resp.headers:
                lines.append(f"{h}: {resp.headers[h]}")
        return "\n".join(lines)
    except httpx.ConnectTimeout:
        return f"Connection timed out: {url}"
    except httpx.ConnectError as e:
        return f"Connection failed: {url} — {e}"
    except Exception as e:
        return f"HTTP check error: {e}"


async def dns_lookup(hostname: str) -> str:
    """Perform a DNS lookup for the given hostname."""
    # Strip protocol if accidentally included
    hostname = hostname.replace("https://", "").replace("http://", "").split("/")[0]

    try:
        import socket
        loop = asyncio.get_event_loop()
        infos = await loop.run_in_executor(None, socket.getaddrinfo, hostname, None)
        addresses = sorted({info[4][0] for info in infos})
        if not addresses:
            return f"DNS lookup returned no results for: {hostname}"
        return f"DNS lookup for {hostname}:\n" + "\n".join(f"  {addr}" for addr in addresses)
    except OSError as e:
        return f"DNS lookup failed for {hostname}: {e}"
    except Exception as e:
        return f"DNS lookup error: {e}"


TOOL_DEFINITIONS = [
    {
        "name": "run_shell_command",
        "description": (
            "Run a whitelisted diagnostic shell command on the agent host. "
            "Useful for checking network connectivity (ping), DNS (dig/nslookup), "
            "open connections (netstat/ss), process state (ps), and disk/memory (df/free). "
            f"Allowed commands: {', '.join(sorted(_SAFE_COMMANDS))}."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "command": {
                    "type": "string",
                    "description": f"Command to run. One of: {', '.join(sorted(_SAFE_COMMANDS))}",
                },
                "args": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Arguments to pass to the command, e.g. ['-c', '3', 'api.example.com'] for ping",
                },
            },
            "required": ["command", "args"],
            "additionalProperties": False,
        },
    },
    {
        "name": "check_http_endpoint",
        "description": (
            "Make an HTTP request to a URL and report the status code, latency, and response. "
            "Use to verify service health endpoints, API availability, and load balancer responses."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "url": {"type": "string", "description": "Full URL to check, e.g. 'https://api.example.com/health'"},
                "method": {"type": "string", "description": "HTTP method: GET, HEAD, or POST (default: GET)"},
                "timeout": {"type": "integer", "description": "Timeout in seconds (default: 10, max: 15)"},
            },
            "required": ["url"],
            "additionalProperties": False,
        },
    },
    {
        "name": "dns_lookup",
        "description": (
            "Resolve a hostname to IP addresses. "
            "Use to diagnose DNS resolution failures or verify service discovery."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "hostname": {"type": "string", "description": "Hostname to resolve, e.g. 'api.example.com'"},
            },
            "required": ["hostname"],
            "additionalProperties": False,
        },
    },
]

TOOL_HANDLERS = {
    "run_shell_command": lambda a: run_shell_command(a["command"], a.get("args", [])),
    "check_http_endpoint": lambda a: check_http_endpoint(
        a["url"], a.get("method", "GET"), a.get("timeout", 10)
    ),
    "dns_lookup": lambda a: dns_lookup(a["hostname"]),
}
