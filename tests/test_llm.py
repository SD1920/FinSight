# tests/test_llm.py
"""Offline tests for llm.py's failure handling — no network, the Groq
call itself is monkeypatched. Covers the quota-fallback chain and the
friendly 429 message added after a live demo showed the raw Groq error
JSON (org id and all) to viewers."""

import pytest

from backend import llm


class FakeRateLimit(Exception):
    status_code = 429


GROQ_429_TEXT = (
    "Error code: 429 - {'error': {'message': 'Rate limit reached for "
    "model `llama-3.3-70b-versatile` in organization `org_01ke7dp5` "
    "service tier `on_demand` on tokens per day (TPD): Limit 100000, "
    "Used 97894, Requested 2286. Please try again in 2m35.519999999s.'}}"
)


def test_rate_limit_falls_back_to_smaller_model(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    monkeypatch.setattr(llm, "_groq_client", object())  # skip real client
    calls = []

    def fake_call(model, prompt, max_tokens):
        calls.append(model)
        if model == llm.GROQ_MODEL:
            raise FakeRateLimit(GROQ_429_TEXT)
        return "fallback answer"

    monkeypatch.setattr(llm, "_call_groq", fake_call)
    assert llm._generate_groq("hi", 100) == "fallback answer"
    assert calls == [llm.GROQ_MODEL, llm.GROQ_FALLBACK_MODEL]


def test_non_rate_limit_error_does_not_fall_back(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    monkeypatch.setattr(llm, "_groq_client", object())
    calls = []

    def fake_call(model, prompt, max_tokens):
        calls.append(model)
        raise ValueError("boom")

    monkeypatch.setattr(llm, "_call_groq", fake_call)
    with pytest.raises(llm.LLMUnavailable):
        llm._generate_groq("hi", 100)
    assert calls == [llm.GROQ_MODEL]  # exactly one attempt


def test_both_models_exhausted_raises_friendly_reason(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    monkeypatch.setattr(llm, "_groq_client", object())

    def fake_call(model, prompt, max_tokens):
        raise FakeRateLimit(GROQ_429_TEXT)

    monkeypatch.setattr(llm, "_call_groq", fake_call)
    with pytest.raises(llm.LLMUnavailable) as exc:
        llm._generate_groq("hi", 100)
    msg = str(exc.value)
    assert "quota" in msg
    assert "org_" not in msg          # no leaked org id
    assert "2m35" in msg              # refill ETA surfaced


def test_friendly_reason_formats():
    r = llm._friendly_groq_reason(FakeRateLimit(GROQ_429_TEXT))
    assert r.startswith("free Groq token quota exhausted")
    assert "refills in ~2m35" in r
    r2 = llm._friendly_groq_reason(ValueError("connection reset"))
    assert r2 == "Groq call failed: ValueError"


def test_ask_prompt_pins_discipline_rules():
    p = llm.build_ask_prompt("What was the revenue?", "ctx")
    assert "NEVER perform arithmetic" in p
    assert "Not available in filing." in p
    assert "never invent them" in p
    # rules sit AFTER the question (last-instruction position)
    assert p.index("Rules (follow ALL of them):") > p.index("Question:")


def test_ask_prompt_injects_calc_reminder_on_calc_intent():
    p = llm.build_ask_prompt("Calculate the revenue growth %", "ctx")
    assert "Do NOT compute" in p
    p2 = llm.build_ask_prompt("What was the revenue?", "ctx")
    assert "Do NOT compute" not in p2


def test_is_unavailable_message():
    mode_c = llm.MODE_C_MESSAGE.format(backend="groq", reason="quota")
    assert llm.is_unavailable_message(mode_c) is True
    assert llm.is_unavailable_message("Revenue was ₹9,64,693 crore.") is False
    assert llm.is_unavailable_message(None) is False
