# Local & On-Premises Deployment Guide

Regulated industries (**Banking**, **Insurance**, **Healthcare**, **Government**, and **Legal**) as well as privacy-conscious personal workflows can run `agents-for-everything` **100% locally** using open-weights models with zero external cloud calls.

## 1. Option A: Ollama (Workstation or Air-Gapped Server)

```bash
export AFE_PROVIDER=ollama
export OLLAMA_HOST=http://127.0.0.1:11434
export AFE_MODEL=qwen2.5:14b

PYTHONPATH=.:packages/core-python/src:cli/src python3 -m afe_cli run banking/kyc-onboarding \
  --provider ollama \
  --input '{"input":"Verify KYC record REF-104"}'
```

Useful settings for local models:

| Variable | Default | What it does |
|---|---|---|
| `OLLAMA_HOST` | `http://localhost:11434` | Where the daemon listens. Bind-style values such as `0.0.0.0` or `gpu-box:11434` work too. |
| `AFE_TIMEOUT_SECONDS` | `120` for Ollama, `30` for cloud APIs | Per-request timeout. Raise it on CPU-only machines. |
| `AFE_OLLAMA_NUM_CTX` | the daemon's default | Context window to load the model with. Agents need about 8k tokens (`min_context_tokens` in `agent.yaml`). A smaller window than the daemon's default leaves more GPU memory for model layers, which is much faster on small GPUs. |

Live runs send the agent's output JSON Schema to the model, and Ollama uses it to constrain decoding, so small models return the right shape. To measure an agent on your model, run its eval suite live:

```bash
AFE_OLLAMA_NUM_CTX=8192 uv run afe test text/classifier --live --provider ollama --model qwen2.5:7b
```

Agents that read images, such as `vision/ocr`, send inline images (`base64` or a `data:` URI) to the model, so run them with a vision model (for example `--model qwen2.5vl:3b`). A text-only model can't read the image. Image URLs are never fetched by the providers.

## 2. Option B: Self-Hosted vLLM / llama.cpp (OpenAI-Compatible)

```bash
export AFE_PROVIDER=openai
export OPENAI_BASE_URL=http://127.0.0.1:8000/v1
export OPENAI_API_KEY=local-token
export AFE_MODEL=meta-llama/Llama-3.3-70B-Instruct
```

## 3. Mandatory Regulated Controls (`S3` / `S4`)

- Every `S4` agent requires an explicit `approval_handler` or `--auto-approve` in sandboxed verification tests; unapproved high-stakes actions raise `ApprovalRequiredError`.
- Trace spans automatically mask email, phone, 12-digit IDs, PAN, and API keys via `redact_pii` (`mask_pii=True`).
- Reference configurations live in [`profiles/`](../../profiles/README.md).
