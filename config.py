import os
from dotenv import load_dotenv

load_dotenv()


class Config:
    # Anthropic
    ANTHROPIC_API_KEY: str = os.getenv("ANTHROPIC_API_KEY", "")

    # Prometheus
    PROMETHEUS_URL: str = os.getenv("PROMETHEUS_URL", "http://localhost:9090")

    # Datadog
    DATADOG_API_KEY: str = os.getenv("DATADOG_API_KEY", "")
    DATADOG_APP_KEY: str = os.getenv("DATADOG_APP_KEY", "")
    DATADOG_SITE: str = os.getenv("DATADOG_SITE", "datadoghq.com")

    # PagerDuty
    PAGERDUTY_TOKEN: str = os.getenv("PAGERDUTY_TOKEN", "")
    PAGERDUTY_WEBHOOK_SECRET: str = os.getenv("PAGERDUTY_WEBHOOK_SECRET", "")

    # OpsGenie
    OPSGENIE_API_KEY: str = os.getenv("OPSGENIE_API_KEY", "")
    OPSGENIE_WEBHOOK_SECRET: str = os.getenv("OPSGENIE_WEBHOOK_SECRET", "")

    # Kubernetes
    KUBECONFIG: str = os.getenv("KUBECONFIG", os.path.expanduser("~/.kube/config"))
    KUBECTL_TIMEOUT: int = int(os.getenv("KUBECTL_TIMEOUT", "30"))

    # Server
    HOST: str = os.getenv("HOST", "0.0.0.0")
    PORT: int = int(os.getenv("PORT", "8080"))

    # LLM Backend selection
    # Options: "anthropic" | "ollama" | "vllm" | "lmstudio" | "llamacpp"
    LLM_BACKEND: str = os.getenv("LLM_BACKEND", "anthropic")

    # AWS Bedrock backend (used when LLM_BACKEND=bedrock)
    AWS_REGION: str = os.getenv("AWS_REGION", "us-east-1")
    # --- API key auth (simpler — create in AWS console → Bedrock → API Keys) ---
    BEDROCK_API_KEY: str = os.getenv("BEDROCK_API_KEY", "")
    # --- IAM auth (used when BEDROCK_API_KEY is not set) ---
    AWS_ACCESS_KEY_ID: str = os.getenv("AWS_ACCESS_KEY_ID", "")
    AWS_SECRET_ACCESS_KEY: str = os.getenv("AWS_SECRET_ACCESS_KEY", "")
    AWS_SESSION_TOKEN: str = os.getenv("AWS_SESSION_TOKEN", "")
    # Model IDs: https://docs.aws.amazon.com/bedrock/latest/userguide/models-supported.html
    # Prefix with "us." / "eu." / "ap." for cross-region inference profiles
    BEDROCK_MODEL_ID: str = os.getenv(
        "BEDROCK_MODEL_ID",
        "anthropic.claude-3-5-sonnet-20241022-v2:0",
    )

    # Local / OpenAI-compatible backend (used when LLM_BACKEND != "anthropic")
    OLLAMA_BASE_URL: str = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
    # Any model that supports function/tool calling, e.g.:
    #   Ollama:  llama3.1:8b, qwen2.5:14b, mistral-nemo, hermes3
    #   vLLM:    any model loaded with --enable-auto-tool-choice
    OLLAMA_MODEL: str = os.getenv("OLLAMA_MODEL", "llama3.1:8b")

    # Agent
    MAX_AGENT_ITERATIONS: int = 20
    MAX_TOKENS: int = 16000

    # Shell diagnostics — only these commands are allowed
    ALLOWED_COMMANDS: set[str] = {
        "ping", "curl", "wget", "nslookup", "dig", "host",
        "netstat", "ss", "traceroute", "mtr",
        "ps", "top", "df", "free", "uptime", "uname", "hostname",
        "cat", "tail", "grep", "awk", "sed", "wc",
    }


config = Config()
