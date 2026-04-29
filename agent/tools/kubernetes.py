"""Kubernetes diagnostic tools using kubectl."""
from __future__ import annotations

import asyncio
import json

from config import config

_TIMEOUT = config.KUBECTL_TIMEOUT

# Allowed kubectl subcommands
_ALLOWED_SUBCOMMANDS = {"get", "describe", "logs", "top", "events"}


async def _kubectl(*args: str) -> str:
    """Run a kubectl command and return its output."""
    cmd = ["kubectl"] + list(args)
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env={"KUBECONFIG": config.KUBECONFIG, "PATH": "/usr/local/bin:/usr/bin:/bin"},
        )
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=_TIMEOUT)
        out = stdout.decode(errors="replace").strip()
        err = stderr.decode(errors="replace").strip()

        if proc.returncode != 0:
            return f"kubectl error (exit {proc.returncode}):\n{err or out}"
        result = out or "(no output)"
        if len(result) > 4000:
            result = result[:4000] + f"\n... (truncated, total {len(result)} chars)"
        return result
    except asyncio.TimeoutError:
        return f"kubectl timed out after {_TIMEOUT}s: {' '.join(cmd)}"
    except FileNotFoundError:
        return "kubectl is not installed or not in PATH."
    except Exception as e:
        return f"kubectl error: {e}"


async def get_pods(namespace: str = "default", label_selector: str = "") -> str:
    args = ["get", "pods", "-n", namespace, "-o", "wide"]
    if label_selector:
        args += ["-l", label_selector]
    return await _kubectl(*args)


async def describe_resource(resource_type: str, resource_name: str, namespace: str = "default") -> str:
    safe_types = {
        "pod", "pods", "deployment", "deployments", "service", "services",
        "replicaset", "replicasets", "statefulset", "statefulsets",
        "daemonset", "daemonsets", "node", "nodes",
        "pvc", "persistentvolumeclaim", "configmap", "configmaps",
    }
    if resource_type.lower().rstrip("s") not in {t.rstrip("s") for t in safe_types}:
        return f"Resource type '{resource_type}' not allowed. Use: {', '.join(sorted(safe_types))}"

    args = ["describe", resource_type, resource_name, "-n", namespace]
    return await _kubectl(*args)


async def get_pod_logs(pod_name: str, namespace: str = "default", container: str = "", lines: int = 100) -> str:
    args = ["logs", pod_name, "-n", namespace, f"--tail={min(lines, 500)}"]
    if container:
        args += ["-c", container]
    # Also get previous container logs if available
    result = await _kubectl(*args)
    return result


async def get_kubernetes_events(namespace: str = "default", resource_name: str = "") -> str:
    if resource_name:
        args = ["get", "events", "-n", namespace, "--field-selector",
                f"involvedObject.name={resource_name}", "--sort-by=.lastTimestamp"]
    else:
        args = ["get", "events", "-n", namespace, "--sort-by=.lastTimestamp"]
    return await _kubectl(*args)


async def get_resource_usage(namespace: str = "default") -> str:
    """Get pod CPU/memory usage via kubectl top."""
    return await _kubectl("top", "pods", "-n", namespace, "--no-headers")


async def get_recent_rollouts(namespace: str = "default") -> str:
    """Check recent ReplicaSet changes (proxy for recent deployments)."""
    return await _kubectl(
        "get", "replicasets", "-n", namespace,
        "--sort-by=.metadata.creationTimestamp",
        "-o", "wide",
    )


TOOL_DEFINITIONS = [
    {
        "name": "get_kubernetes_pods",
        "description": (
            "List pods in a Kubernetes namespace with their status, restarts, and node placement. "
            "Use to identify CrashLoopBackOff, OOMKilled, Pending, or recently restarted pods."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "namespace": {"type": "string", "description": "Kubernetes namespace (default: 'default')"},
                "label_selector": {
                    "type": "string",
                    "description": "Optional label selector, e.g. 'app=checkout,env=production'",
                },
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "describe_kubernetes_resource",
        "description": (
            "Run kubectl describe on a Kubernetes resource to get detailed state, events, and conditions. "
            "Critical for understanding why pods are failing."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "resource_type": {
                    "type": "string",
                    "description": "Resource type: pod, deployment, service, statefulset, node, pvc, etc.",
                },
                "resource_name": {"type": "string", "description": "Name of the resource"},
                "namespace": {"type": "string", "description": "Kubernetes namespace (default: 'default')"},
            },
            "required": ["resource_type", "resource_name"],
            "additionalProperties": False,
        },
    },
    {
        "name": "get_pod_logs",
        "description": (
            "Retrieve recent log lines from a Kubernetes pod. "
            "Use to find error messages, exceptions, and startup failures."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "pod_name": {"type": "string", "description": "Name of the pod"},
                "namespace": {"type": "string", "description": "Kubernetes namespace (default: 'default')"},
                "container": {"type": "string", "description": "Container name (optional, for multi-container pods)"},
                "lines": {"type": "integer", "description": "Number of log lines to retrieve (default: 100, max: 500)"},
            },
            "required": ["pod_name"],
            "additionalProperties": False,
        },
    },
    {
        "name": "get_kubernetes_events",
        "description": (
            "List Kubernetes events sorted by time. "
            "Events reveal OOMKills, liveness probe failures, scheduling issues, and image pull errors. "
            "Can be scoped to a specific resource."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "namespace": {"type": "string", "description": "Kubernetes namespace (default: 'default')"},
                "resource_name": {
                    "type": "string",
                    "description": "Filter events for a specific resource name (optional)",
                },
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "get_kubernetes_resource_usage",
        "description": "Get current CPU and memory usage per pod via kubectl top. Useful for identifying resource exhaustion.",
        "input_schema": {
            "type": "object",
            "properties": {
                "namespace": {"type": "string", "description": "Kubernetes namespace (default: 'default')"},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "get_recent_kubernetes_rollouts",
        "description": (
            "List recent ReplicaSets to identify recent deployments. "
            "Helps correlate incident start time with a deployment event."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "namespace": {"type": "string", "description": "Kubernetes namespace (default: 'default')"},
            },
            "additionalProperties": False,
        },
    },
]

TOOL_HANDLERS = {
    "get_kubernetes_pods": lambda a: get_pods(a.get("namespace", "default"), a.get("label_selector", "")),
    "describe_kubernetes_resource": lambda a: describe_resource(
        a["resource_type"], a["resource_name"], a.get("namespace", "default")
    ),
    "get_pod_logs": lambda a: get_pod_logs(
        a["pod_name"], a.get("namespace", "default"), a.get("container", ""), a.get("lines", 100)
    ),
    "get_kubernetes_events": lambda a: get_kubernetes_events(
        a.get("namespace", "default"), a.get("resource_name", "")
    ),
    "get_kubernetes_resource_usage": lambda a: get_resource_usage(a.get("namespace", "default")),
    "get_recent_kubernetes_rollouts": lambda a: get_recent_rollouts(a.get("namespace", "default")),
}
