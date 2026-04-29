# AI-Powered Incident Response Agent

> **Autonomous SRE agent** — receives a PagerDuty or OpsGenie alert, investigates your infrastructure using live monitoring data, and produces a structured root-cause report with no human intervention required.

![Python](https://img.shields.io/badge/Python-3.11%2B-blue?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-0.115%2B-009688?logo=fastapi&logoColor=white)
![Anthropic](https://img.shields.io/badge/Anthropic-claude--opus--4--7-blueviolet?logo=anthropic)
![AWS Bedrock](https://img.shields.io/badge/AWS-Bedrock-FF9900?logo=amazonaws&logoColor=white)
![Ollama](https://img.shields.io/badge/Ollama-local%20models-black?logo=ollama)
![License](https://img.shields.io/badge/License-MIT-green)

---


## Quick start

> Full per-backend guides: [docs/QUICKSTART.md](docs/QUICKSTART.md)

### Option A — Anthropic API (recommended)

```bash
# 1. Clone and enter the project
git clone https://github.com/sd031/ai_powered_incident_response_agent.git ai_powered_incident_response_agent
cd ai_powered_incident_response_agent

# 2. Create virtualenv and install dependencies
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# 3. Configure
cp .env.example .env
# Set in .env:
#   LLM_BACKEND=anthropic
#   ANTHROPIC_API_KEY=sk-ant-...

# 4. Start the server
python main.py
# → Listening on http://localhost:8080
```

### Option B — Local model (Ollama, no API key needed)

```bash
# Install Ollama: https://ollama.com
ollama pull qwen2.5:7b          # ~4.7 GB, excellent tool calling

# Set in .env:
#   LLM_BACKEND=ollama
#   OLLAMA_MODEL=qwen2.5:7b

python main.py
```

### Option C — AWS Bedrock

```bash
# Set in .env:
#   LLM_BACKEND=bedrock
#   AWS_REGION=us-east-1
#   BEDROCK_API_KEY=bk-us-...      # or use IAM credentials instead

python main.py
```

### Trigger an investigation

```bash
curl -X POST http://localhost:8080/investigate \
  -H 'Content-Type: application/json' \
  -d '{
    "title": "checkout-service: high 5xx error rate",
    "severity": "high",
    "service": "checkout",
    "description": "Error rate jumped from 0.1% to 15% at 14:32 UTC",
    "labels": {"namespace": "production", "env": "prod"}
  }'
```

The response is a fully-structured `IncidentReport` JSON with ranked hypotheses, a timeline, and recommended actions. Interactive API docs at `http://localhost:8080/docs`.

---

## Backend selection

Set `LLM_BACKEND` in `.env`:

| `LLM_BACKEND` | Auth needed | Highlights |
|---|---|---|
| `anthropic` | `ANTHROPIC_API_KEY` | Best quality; adaptive thinking + prompt caching; streaming |
| `bedrock` | `BEDROCK_API_KEY` **or** IAM | AWS-native; no Anthropic account; any Claude model on AWS |
| `ollama` | None | Free; fully local; no data leaves machine |
| `vllm` | None | GPU-accelerated local inference |
| `lmstudio` | None | GUI-based local inference |
| `llamacpp` | None | CPU/GPU inference from GGUF files |

---

## Full documentation

[learnxops.com — AI-Powered Incident Response Agent](https://www.learnxops.com/project-ai-powered-incident-response-agent/)

# ai_powered_incident_response_agent
