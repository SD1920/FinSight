# backend/llm.py
"""
Pluggable LLM narration layer.

Backend selection (env `LLM_BACKEND`):
  - "ollama" (default): fully local via Ollama. Documents never leave the
    machine. Slower on CPU, but private.
  - "groq": cloud, fast. Opt-in only — requires GROQ_API_KEY.

Deliberate design: there is NO silent fallback from local to cloud. If a
user chose the private backend and it's down, sending their filing to a
cloud API anyway would be a privacy violation, not a convenience. Instead
the caller gets an honest Mode-C message. Metric lookup, red flags, and
recommendations don't pass through here at all — they keep working with
no LLM whatsoever.
"""

import os
import re

import requests
from dotenv import load_dotenv

from backend.entity_resolver import format_metric_value

load_dotenv()

LLM_BACKEND = os.getenv("LLM_BACKEND", "ollama").strip().lower()

OLLAMA_URL = os.getenv("OLLAMA_URL", "http://localhost:11434")
# Default is deliberately small: narration only needs to phrase numbers the
# extractor already found, and a 1.5B q4 model runs in ~2GB RAM — it works
# even on a loaded 16GB laptop where a 4B model's KV cache gets OOM-killed.
# Swap via OLLAMA_MODEL when more memory is free.
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "qwen2.5:1.5b")
# Context cap keeps Ollama's KV-cache memory budget sane; our prompts are
# top-3 chunks + a metrics header, well under 4096 tokens.
OLLAMA_NUM_CTX = int(os.getenv("OLLAMA_NUM_CTX", "4096"))
# Local CPU generation is slow — a 400-token answer can take minutes.
# Generous by design; the frontend shows latency.
OLLAMA_TIMEOUT = int(os.getenv("OLLAMA_TIMEOUT", "300"))

GROQ_MODEL = os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile")
# Groq free-tier quotas are PER MODEL: when the primary 70B model's
# daily token budget 429s, one retry on the smaller model runs on its
# own (much larger) free budget instead of failing the demo. This is
# Groq→Groq — the "no silent fallback" privacy rule below is about
# local→cloud egress, not about model choice within the cloud the user
# already opted into. Set GROQ_FALLBACK_MODEL="" to disable.
GROQ_FALLBACK_MODEL = os.getenv("GROQ_FALLBACK_MODEL", "llama-3.1-8b-instant")


class LLMUnavailable(Exception):
    """Raised when the selected backend can't produce a response."""


MODE_C_MESSAGE = (
    "LLM narration is unavailable (backend '{backend}': {reason}). "
    "Metric lookups, red flags, and recommendations still work without it. "
    "Start Ollama for local narration, or set LLM_BACKEND=groq with a "
    "GROQ_API_KEY for cloud narration."
)


# ── backends ─────────────────────────────────────────────────


def _generate_ollama(prompt: str, max_tokens: int) -> str:
    payload = {
        "model": OLLAMA_MODEL,
        "prompt": prompt,
        "stream": False,
        "options": {
            "temperature": 0,
            "num_predict": max_tokens,
            "num_ctx": OLLAMA_NUM_CTX,
        },
    }
    # qwen3/deepseek-r1 style models emit a chain-of-thought block that
    # burns the CPU token budget before the actual answer; Ollama >= 0.9
    # accepts `think: false` for them. Only sent for models known to
    # support it — some versions reject the flag on non-thinking models.
    if OLLAMA_MODEL.split(":")[0] in ("qwen3", "deepseek-r1"):
        payload["think"] = False

    try:
        resp = requests.post(
            f"{OLLAMA_URL}/api/generate",
            json=payload,
            timeout=OLLAMA_TIMEOUT,
        )
        resp.raise_for_status()
        text = resp.json().get("response", "").strip()
    except requests.RequestException as e:
        raise LLMUnavailable(f"Ollama not reachable at {OLLAMA_URL} ({e.__class__.__name__})")

    # belt-and-braces: strip any thinking block that got through anyway
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL).strip()

    if not text:
        raise LLMUnavailable(f"Ollama model {OLLAMA_MODEL} returned an empty response")
    return text


_groq_client = None


def _is_rate_limit(e: Exception) -> bool:
    return getattr(e, "status_code", None) == 429 or "rate_limit" in str(e).lower()


def _friendly_groq_reason(e: Exception) -> str:
    """Human-readable failure reason. The raw Groq 429 body leaks org ids
    and JSON at demo viewers — condense it to what a reader can act on."""
    s = str(e)
    if _is_rate_limit(e):
        m = re.search(r"try again in ([0-9hms\.]+)", s)
        eta = f" — refills in ~{m.group(1)}" if m else " — refills automatically"
        return f"free Groq token quota exhausted for now{eta}"
    return f"Groq call failed: {e.__class__.__name__}"


def _call_groq(model: str, prompt: str, max_tokens: int) -> str:
    r = _groq_client.chat.completions.create(
        model=model,
        messages=[{"role": "user", "content": prompt}],
        max_tokens=max_tokens,
        temperature=0,
    )
    return r.choices[0].message.content.strip()


def _generate_groq(prompt: str, max_tokens: int) -> str:
    global _groq_client

    api_key = os.getenv("GROQ_API_KEY")
    if not api_key:
        raise LLMUnavailable("GROQ_API_KEY is not set")

    if _groq_client is None:
        from groq import Groq
        _groq_client = Groq(api_key=api_key)

    try:
        return _call_groq(GROQ_MODEL, prompt, max_tokens)
    except Exception as e:
        # primary model out of daily quota → one shot on the fallback
        # model's separate free budget, then give up honestly
        if (
            _is_rate_limit(e)
            and GROQ_FALLBACK_MODEL
            and GROQ_FALLBACK_MODEL != GROQ_MODEL
        ):
            try:
                return _call_groq(GROQ_FALLBACK_MODEL, prompt, max_tokens)
            except Exception as e2:
                raise LLMUnavailable(_friendly_groq_reason(e2))
        raise LLMUnavailable(_friendly_groq_reason(e))


_BACKENDS = {
    "ollama": _generate_ollama,
    "groq": _generate_groq,
}


def is_unavailable_message(text) -> bool:
    """True when a narration string is the Mode-C 'LLM unavailable'
    explanation rather than a real answer. main.py uses this to skip the
    numeric verifier and the token badge on such responses — running the
    verifier on an error message flags the error's own numbers
    ('1 unverified number: 97855' on a quota message, seen live)."""
    return isinstance(text, str) and text.startswith("LLM narration is unavailable")


def generate(prompt: str, max_tokens: int = 400) -> str:
    """Route a prompt to the selected backend. Returns the Mode-C message
    instead of raising, so every endpoint stays a 200 with an honest
    explanation rather than a 500."""
    backend = _BACKENDS.get(LLM_BACKEND)
    if backend is None:
        return MODE_C_MESSAGE.format(
            backend=LLM_BACKEND, reason="unknown backend name"
        )
    try:
        return backend(prompt, max_tokens)
    except LLMUnavailable as e:
        return MODE_C_MESSAGE.format(backend=LLM_BACKEND, reason=e)


# ── public narration API (signatures unchanged for main.py) ──


# Questions that invite the model to do math — the one thing this
# product never lets an LLM do. The prompt rule alone was ignored by
# the 70B model when a user literally asked it to "calculate" (observed
# live); a per-question reminder in last position holds better.
CALC_INTENT_RE = re.compile(
    r"\b(calculate|compute|estimate|derive|difference|growth|increase|decrease)\b",
    re.IGNORECASE,
)


def build_ask_prompt(question: str, context: str) -> str:
    """Prompt for /query RAG answers. Exposed for testability — the
    discipline rules ARE product behavior, so tests pin them."""
    calc_reminder = ""
    if CALC_INTENT_RE.search(question):
        calc_reminder = (
            "\n(Reminder: report ONLY figures stated verbatim in the "
            "context. Do NOT compute, even though the question asks for "
            "a calculation — list the stated inputs instead.)"
        )

    return f"""You are a professional financial analyst.

Use ONLY the context below to answer the question.

Context:
{context}

Question:
{question}{calc_reminder}

Rules (follow ALL of them):
- Use only facts explicitly present in the context.
- Do not use external knowledge.
- Do not infer or speculate.
- If the question refers to statements or items that are not actually
  included in it, say the statements are missing — never invent them.
- If the answer is not present, reply: "Not available in filing."
- NEVER perform arithmetic or derive values not explicitly stated —
  even when the question says "calculate". List the stated input
  figures and reply: "Derived value not stated in filing."

Answer:"""


def ask(question: str, context: str, max_tokens: int = 400) -> str:
    return generate(build_ask_prompt(question, context), max_tokens)


def generate_report(company: str, year: str, metrics: dict, context: str) -> str:
    # metrics arrive in raw extractor shape (dicts for money with a
    # currency tag, bare floats for ratios) — format_metric_value renders
    # ₹ Cr / $B / % correctly so the narrative never shows "$1.33" for a
    # 1.33% NPA or dollars for an INR filing
    metrics_str = "\n".join(
        [
            f"- {k.replace('_', ' ').title()}: {format_metric_value(k, v)}"
            for k, v in metrics.items()
        ]
    )

    prompt = f"""You are a senior Wall Street analyst. Generate a financial report.

Company: {company}
Year: {year}

Extracted Metrics:
{metrics_str}

Source Document Context:
{context[:3000]}

Write a report with these sections:

1. Executive Summary
2. Financial Performance
3. Bull Case
4. Bear Case
5. Risk Score (1-10)

Rules:
- Use ONLY facts explicitly present in the metrics or context.
- Do NOT infer, assume, speculate, or use external knowledge.
- Do NOT perform arithmetic or derive values not explicitly stated.
- Quote metric values EXACTLY as given above (same currency and unit).
- Every claim must be traceable to the provided context.
- If evidence for a section is missing, write: "Not available in filing."
- Do not mention products, initiatives, risks, strategies, or events unless explicitly stated in the context.
"""

    return generate(prompt, max_tokens=800)


def compare_companies(
    companies: list,
    metric_data: dict,
    question: str = None
) -> str:

    lines = []

    # metric_data values arrive pre-formatted as display strings
    # (main.py runs format_metric_value before calling) — currency and
    # ratio handling happens there, in one place
    for company, years in metric_data.items():
        for year, val in years.items():
            if val is None or val == "N/A":
                continue
            lines.append(f"{company} ({year}): {val}")

    data_str = "\n".join(lines)

    q = question or "Compare these companies based only on the provided data."

    prompt = f"""You are a financial analyst.

Use ONLY the information below.

Data:
{data_str}

Question:
{q}

Rules:
- Use only the provided data.
- Do not use external knowledge.
- Do not speculate.
- If data is insufficient, say so.
- Keep the answer concise.
"""

    return generate(prompt, max_tokens=400)


if __name__ == "__main__":
    context = "Apple reported revenue of $394.3 billion in FY2022, up 8% YoY."
    print(f"Backend: {LLM_BACKEND} (model: {OLLAMA_MODEL if LLM_BACKEND == 'ollama' else GROQ_MODEL})")
    print(ask("What was Apple's revenue?", context))
