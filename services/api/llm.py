"""Safe OpenAI-compatible LLM helpers for structured hypotheses and constrained patches."""

from __future__ import annotations

import json
import logging
import os
import re
from typing import Any
from urllib.parse import urlparse

import httpx
from pydantic import BaseModel, Field

from .security import redact_obj, redact_secrets, validate_unified_diff

logger = logging.getLogger(__name__)
_JSON_FENCE_RE = re.compile(r"^\s*```(?:json)?\s*\n?(.*?)\n?\s*```\s*$", re.DOTALL | re.IGNORECASE)


class Suggestion(BaseModel):
    file: str
    before: str
    after: str
    explanation: str = Field(min_length=16, max_length=500)


class HypothesisDraft(BaseModel):
    claim: str = Field(min_length=12, max_length=400)
    confidence: float = Field(ge=0.0, le=1.0)
    supporting_ids: list[str] = Field(default_factory=list, max_length=20)
    counter_ids: list[str] = Field(default_factory=list, max_length=10)


class HypothesesResponse(BaseModel):
    hypotheses: list[HypothesisDraft] = Field(min_length=1, max_length=5)


class PatchDraft(BaseModel):
    explanation: str = Field(min_length=16, max_length=600)
    unified_diff: str = Field(min_length=16, max_length=64 * 1024)


def _model_config() -> tuple[str, str, str, float]:
    return (
        os.getenv("FAULTLENS_MODEL_KEY", "").strip(),
        os.getenv("FAULTLENS_MODEL", "").strip(),
        os.getenv("FAULTLENS_MODEL_URL", "https://api.openai.com/v1/chat/completions").strip(),
        float(os.getenv("FAULTLENS_MODEL_TIMEOUT_S", "12.0")),
    )


def _strip_json_fences(text: str) -> str:
    stripped = text.strip()
    match = _JSON_FENCE_RE.match(stripped)
    return match.group(1).strip() if match else stripped


def _extract_interactions_text(data: dict[str, Any]) -> str | None:
    """Extract text from Google Gemini Interactions REST response JSON."""
    if isinstance(data.get("output_text"), str) and data["output_text"].strip():
        return data["output_text"]
    steps = data.get("steps")
    if isinstance(steps, list):
        for step in reversed(steps):
            if not isinstance(step, dict):
                continue
            if step.get("type") not in (None, "model_output"):
                continue
            content = step.get("content")
            if isinstance(content, list):
                texts = [
                    block["text"]
                    for block in content
                    if isinstance(block, dict)
                    and block.get("type") == "text"
                    and isinstance(block.get("text"), str)
                ]
                if texts:
                    return "\n".join(texts)
    outputs = data.get("outputs")
    if isinstance(outputs, list):
        texts = [
            item["text"]
            for item in outputs
            if isinstance(item, dict) and isinstance(item.get("text"), str)
        ]
        if texts:
            return "\n".join(texts)
    return None


def _chat_json(prompt: str) -> str | None:
    key, model, endpoint, timeout = _model_config()
    if not key or not model:
        return None
    sanitized_prompt = redact_secrets(prompt)
    is_gemini_interactions = urlparse(endpoint).path.rstrip("/").endswith("/interactions")
    if is_gemini_interactions:
        strict_prompt = sanitized_prompt + "\nReturn ONLY valid JSON without markdown code fences."
        reply = httpx.post(
            endpoint,
            timeout=timeout,
            headers={"x-goog-api-key": key, "Content-Type": "application/json"},
            json={"model": model, "input": strict_prompt},
        )
        reply.raise_for_status()
        text = _extract_interactions_text(reply.json())
        return _strip_json_fences(text) if text else None

    reply = httpx.post(
        endpoint,
        timeout=timeout,
        headers={"Authorization": f"Bearer {key}"},
        json={
            "model": model,
            "messages": [{"role": "user", "content": sanitized_prompt}],
            "response_format": {"type": "json_object"},
        },
    )
    reply.raise_for_status()
    return _strip_json_fences(reply.json()["choices"][0]["message"]["content"])


def propose_hypotheses(
    *,
    summary: str,
    evidence_items: list[dict[str, Any]],
    fallback_claim: str,
) -> tuple[list[dict[str, Any]], str]:
    """Generate ranked evidence-linked hypotheses with deterministic fallback."""
    valid_ids = {ev["id"] for ev in evidence_items}
    key, model, _, _ = _model_config()
    if key and model:
        try:
            digest_bundle = [
                {
                    "id": ev["id"],
                    "kind": ev["kind"],
                    "service": ev["service"],
                    "excerpt": redact_secrets(ev["excerpt"])[:400],
                }
                for ev in evidence_items[:20]
            ]
            prompt = (
                "Analyze this production incident and return JSON with key 'hypotheses': "
                "a list of 1 to 3 objects containing claim (string), confidence (0..1), "
                "supporting_ids (subset of evidence IDs), counter_ids (subset of evidence IDs).\n"
                f"Incident: {summary}\nEvidence: {json.dumps(digest_bundle)}"
            )
            content = _chat_json(prompt)
            if content:
                parsed = HypothesesResponse.model_validate_json(content)
                results = []
                for idx, h in enumerate(parsed.hypotheses, start=1):
                    supp = [eid for eid in h.supporting_ids if eid in valid_ids]
                    cntr = [eid for eid in h.counter_ids if eid in valid_ids]
                    if not supp and evidence_items:
                        supp = [evidence_items[0]["id"]]
                    results.append(
                        {
                            "id": f"hyp-{idx}",
                            "claim": redact_secrets(h.claim),
                            "rank": idx,
                            "confidence": round(h.confidence, 2),
                            "status": "supported_by_evidence" if idx == 1 else "candidate",
                            "supporting_ids": supp,
                            "counter_ids": cntr,
                        }
                    )
                return results, "model"
        except Exception as exc:
            logger.info("LLM hypothesis generation fell back to local rule: %s", exc)

    log_ids = [ev["id"] for ev in evidence_items if ev["kind"] == "log"][:4]
    code_ids = [ev["id"] for ev in evidence_items if ev["kind"] == "code"][:2]
    primary_ids = (log_ids + code_ids) or [ev["id"] for ev in evidence_items[:3]]
    return (
        [
            {
                "id": "hyp-1",
                "claim": redact_secrets(fallback_claim),
                "rank": 1,
                "confidence": 0.82 if code_ids else 0.55,
                "status": "candidate",
                "supporting_ids": primary_ids,
                "counter_ids": [],
            }
        ],
        "local-rule",
    )


def propose_change(fault: Any, change: str, observation: dict[str, Any]) -> tuple[str, str, str]:
    """Optional LLM proposal restricted strictly to the allowlisted single-line fixture repair."""
    key, model, _, _ = _model_config()
    if key and model:
        try:
            prompt = (
                "The git diff below introduced a regression ('-' is the old working line, "
                "'+' is the new broken line). Revert that single change. "
                "Return a JSON object with exact keys: "
                "'file' (bare filename from the diff header, e.g. 'payment.py'), "
                "'before' (the broken '+' line without leading '+'), "
                "'after' (the restored working '-' line without leading '-'), "
                "'explanation' (16-500 chars explaining cause and effect). "
                "Strip surrounding whitespace.\n"
                + redact_secrets(change)
                + "\n"
                + json.dumps(redact_obj(observation.get("logs", [])))
            )
            content = _chat_json(prompt)
            if content:
                result = Suggestion.model_validate_json(content)
                if (result.file, result.before.strip(), result.after.strip()) == (
                    fault.file,
                    fault.regression,
                    fault.original,
                ):
                    return (
                        result.after.strip(),
                        redact_secrets(result.explanation),
                        "Model-assisted repair",
                    )
        except Exception as exc:
            logger.info("LLM fixture patch fell back to local rule: %s", exc)
        source = "Local repair rule (model unavailable or response outside allowed edit)"
    else:
        source = "Local repair rule (no model configured)"
    return fault.original, fault.cause, source


def propose_external_patch(
    *,
    summary: str,
    diff_context: str,
    logs: list[dict[str, Any]],
    allowed_paths: list[str] | None,
    max_bytes: int = 64 * 1024,
) -> tuple[str | None, str, str]:
    """Attempt a guarded unified-diff proposal for an external registered Git repository."""
    key, model, _, _ = _model_config()
    if not (key and model):
        return (
            None,
            "No LLM configured for automatic external repository patch generation.",
            "local-analysis",
        )
    try:
        prompt = (
            "Propose a minimal unified diff to fix the incident below. "
            "Return JSON with keys 'explanation' (string) and 'unified_diff' (valid git unified diff). "
            f"Allowed paths: {json.dumps(allowed_paths or 'changed files in diff')}\n"
            f"Incident: {summary}\n"
            f"Commit diff:\n{redact_secrets(diff_context)[:8000]}\n"
            f"Logs:\n{json.dumps(redact_obj(logs[:15]))}"
        )
        content = _chat_json(prompt)
        if not content:
            return None, "Model returned an empty response.", "model-unavailable"
        draft = PatchDraft.model_validate_json(content)
        validate_unified_diff(
            draft.unified_diff,
            allowed_paths=allowed_paths or None,
            max_bytes=max_bytes,
        )
        return draft.unified_diff, redact_secrets(draft.explanation), "model-assisted"
    except Exception as exc:
        logger.info("External patch proposal rejected or unavailable: %s", exc)
        return None, f"Automated patch proposal skipped ({type(exc).__name__}).", "model-rejected"

