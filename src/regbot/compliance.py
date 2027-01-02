from __future__ import annotations

import json
import logging
import re
from typing import Any, Dict, List, Optional, Sequence

import httpx
from openai import (
    APIConnectionError,
    AuthenticationError,
    BadRequestError,
    OpenAI,
    RateLimitError,
)
from openai.types.chat import ChatCompletionMessageParam

from src.regbot.config import (
    DEFAULT_LLM_MODEL,
    DEFAULT_OLLAMA_MODEL,
    MIN_TOKEN_OVERLAP,
    OLLAMA_API_KEY,
    OPENAI_MAX_RETRIES,
    llm_provider,
    ollama_openai_base_url,
)
from src.regbot.evidence import apply_phase3_enrichment, shared_terms
from src.regbot.grounding import (
    allowed_chunk_ids,
    audit_report_grounding,
    filter_recommendations_by_token_overlap,
    max_token_recall_against_chunks,
    normalize_recommendations,
)
from src.regbot.study_type import detect_study_type
from src.regbot.text_utils import min_prompt_tokens
from src.regbot.types import RecommendationItem

logger = logging.getLogger(__name__)

# Navigation report: coverage describes topic completeness, not a compliance verdict.
_COVERAGE_VALUES = frozenset({"complete", "partial", "incomplete", "unknown"})
_LEGACY_STATUS_TO_COVERAGE = {
    "compliant": "complete",
    "partially compliant": "partial",
    "non-compliant": "incomplete",
    "non compliant": "incomplete",
    "unknown": "unknown",
}
_CHAT_CITATION_RE = re.compile(r"\[chunk_id=([^\]\s]+)\]")
_CONTEXT_ERROR_RE = re.compile(r"context[ _](length|size|window)", re.IGNORECASE)
_CONTEXT_ACTION = (
    "Give the model a larger context, because the policy excerpts and the consent text do not "
    "fit into it, or shorten the consent text, then retry. For Ollama, restart the server with "
    "OLLAMA_CONTEXT_LENGTH=16384. llama3 holds at most 8192 tokens, so a very long text also "
    "needs another model."
)
_CHAT_CONTEXT_REPLY = (
    "RegBot could not answer from the policy excerpts.\n\n"
    f"What to do: {_CONTEXT_ACTION}\n\n"
    "Error code: LLM_CONTEXT_TOO_SMALL"
)


def _prompt_was_cut(resp: Any, messages: Sequence[ChatCompletionMessageParam]) -> bool:
    """
    Whether the model read less than ``messages``.

    Ollama drops the start of a prompt that exceeds its context length and still answers with
    HTTP 200. RegBot's rules and policy excerpts are at the start, so the answer looks normal
    but rests on none of them. The reported prompt size shows it: it is then below even a low
    estimate of what the messages need.
    """
    used = getattr(getattr(resp, "usage", None), "prompt_tokens", None)
    needed = sum(min_prompt_tokens(str(m.get("content") or "")) for m in messages)
    return isinstance(used, int) and 0 < used < needed


def _invalid_chat_citation_ids(reply: str, chunks: List[Dict[str, Any]]) -> List[str]:
    """Return explicit chat citations that are absent from the prompt evidence."""
    allow = allowed_chunk_ids(chunks)
    cited = _CHAT_CITATION_RE.findall(reply)
    return sorted({chunk_id for chunk_id in cited if chunk_id not in allow})


def normalize_coverage(raw: Optional[str]) -> str:
    """Map LLM or legacy status strings to coverage vocabulary."""
    if not raw:
        return "unknown"
    key = str(raw).strip().lower()
    if key in _COVERAGE_VALUES:
        return key
    return _LEGACY_STATUS_TO_COVERAGE.get(key, "unknown")


def coverage_from_missing_count(missing_count: int, total_topics: int) -> str:
    if total_topics <= 0 or missing_count <= 0:
        return "complete"
    if missing_count <= max(1, total_topics // 2):
        return "partial"
    return "incomplete"


def _format_evidence(
    chunks: List[Dict[str, Any]], max_chars: int = 12000
) -> tuple[str, List[Dict[str, Any]]]:
    """Return the prompt excerpts and the chunks included within the limit."""
    parts: List[str] = []
    included: List[Dict[str, Any]] = []
    used = 0
    for c in chunks:
        meta = c.get("metadata") or {}
        header = (
            f"[chunk_id={c['id']} source={meta.get('source','?')} "
            f"page={meta.get('page',0)} category={meta.get('category','?')}]"
        )
        body = c.get("text", "").strip()
        block = f"{header}\n{body}".rstrip()
        size = len(block) + (2 if parts else 0)
        if used + size > max_chars:
            break
        parts.append(block)
        included.append(c)
        used += size
    return "\n\n".join(parts), included


def _parse_report_json(raw: str) -> Dict[str, Any]:
    """Parse a report object, retaining support for JSON wrapped in model prose."""
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        match = re.search(r"\{[\s\S]*\}", raw)
        if match is None:
            raise
        data = json.loads(match.group(0))
    if not isinstance(data, dict):
        raise ValueError("Model output must contain a valid JSON object.")
    return data


def _fallback_report(
    consent: str,
    study_type: str,
    chunks: List[Dict[str, Any]],
    *,
    grounding_strict: bool = True,
    min_token_overlap: Optional[float] = None,
) -> Dict[str, Any]:
    """Heuristic output when no LLM is available, with evidence selected lexically."""
    consent_l = consent.lower()
    keywords = [
        "secondary use",
        "recontact",
        "withdraw",
        "data sharing",
        "international",
        "cloud",
        "identifiable",
        "pseudonym",
    ]
    missing = [k for k in keywords if k not in consent_l]
    coverage = coverage_from_missing_count(len(missing), len(keywords))
    texts = [
        "Add explicit language on permitted secondary uses and any restrictions.",
        "Clarify withdrawal of consent and what happens to already-shared data.",
        "State whether data may be stored or processed outside the original jurisdiction.",
    ]
    fallback_recommendations: List[RecommendationItem] = []
    for recommendation in texts:
        ranked = sorted(
            (
                (
                    len(
                        shared_terms(
                            recommendation,
                            str(chunk.get("text") or ""),
                            limit=20,
                        )
                    ),
                    max_token_recall_against_chunks(recommendation, [str(chunk.get("text") or "")]),
                    str(chunk["id"]),
                )
                for chunk in chunks
                if chunk.get("id")
            ),
            key=lambda item: (-item[0], -item[1], item[2]),
        )
        evidence_ids = [ranked[0][2]] if ranked and ranked[0][0] > 0 else []
        fallback_recommendations.append(
            {"text": recommendation, "evidence_chunk_ids": evidence_ids}
        )

    overlap_floor = MIN_TOKEN_OVERLAP if min_token_overlap is None else float(min_token_overlap)
    recommendations, overlap = filter_recommendations_by_token_overlap(
        fallback_recommendations,
        chunks,
        min_overlap=overlap_floor,
    )

    selected_ids = list(
        dict.fromkeys(cid for rec in recommendations for cid in rec.get("evidence_chunk_ids", []))
    )
    citations = [
        {
            "chunk_id": cid,
            "reason": "Lexically supports an offline keyword recommendation.",
        }
        for cid in selected_ids
    ]

    out: Dict[str, Any] = {
        "study_type": study_type,
        "coverage": coverage,
        "missing_elements": missing,
        "recommendations": recommendations,
        "citations": citations,
        "notes": (
            "LLM analysis disabled: REGBOT_LLM_PROVIDER=openai requires OPENAI_API_KEY. "
            "Default provider is local Ollama (no cloud key). "
            "This is a lightweight keyword gap check, not legal advice."
        ),
    }
    allow = allowed_chunk_ids(chunks)
    grounding = audit_report_grounding(
        out,
        allow,
        require_evidence_per_recommendation=grounding_strict,
        validate_supplementary_citations=True,
    )
    grounding["overlap"] = overlap
    out["grounding"] = grounding
    out["grounding_attempts"] = 1
    return apply_phase3_enrichment(out, chunks)


def _fallback_after_api_error(
    consent_text: str,
    study_type: str,
    chunks: List[Dict[str, Any]],
    *,
    grounding_strict: bool,
    error_code: str,
    action: str,
    min_token_overlap: Optional[float] = None,
) -> Dict[str, Any]:
    """Offline heuristic when the LLM request fails (quota, auth, Ollama down, network, etc.)."""
    out = _fallback_report(
        consent_text,
        study_type,
        chunks,
        grounding_strict=grounding_strict,
        min_token_overlap=min_token_overlap,
    )
    out["notes"] = (
        "LLM request did not complete; using offline keyword heuristic instead. "
        f"What to do: {action} "
        f"Error code: {error_code}. Not legal advice."
    )
    return out


def analyze_compliance(
    consent_text: str,
    chunks: List[Dict[str, Any]],
    *,
    study_type: str,
    api_key: Optional[str],
    model: Optional[str] = None,
    max_grounding_retries: int = 1,
    grounding_strict: bool = True,
    min_token_overlap: Optional[float] = None,
) -> Dict[str, Any]:
    overlap_floor = MIN_TOKEN_OVERLAP if min_token_overlap is None else float(min_token_overlap)

    if not chunks:
        empty: Dict[str, Any] = {
            "study_type": study_type,
            "coverage": "unknown",
            "missing_elements": [],
            "recommendations": [
                {
                    "text": (
                        "Ingest at least one GA4GH policy document into the local store "
                        "before running a navigation check."
                    ),
                    "evidence_chunk_ids": [],
                }
            ],
            "citations": [],
            "notes": "No retrieved policy context.",
            "grounding": {
                "ok": False,
                "issues": ["No retrieved chunks; evidence_chunk_ids cannot be grounded."],
                "allowed_chunk_count": 0,
                "recommendation_count": 1,
                "invalid_evidence_chunk_ids": [],
            },
            "grounding_attempts": 0,
        }
        return apply_phase3_enrichment(empty, chunks)

    provider = llm_provider()
    use_ollama = provider == "ollama"
    use_openai = provider == "openai" and bool(api_key)
    if not use_ollama and not use_openai:
        return _fallback_report(
            consent_text,
            study_type,
            chunks,
            grounding_strict=grounding_strict,
            min_token_overlap=overlap_floor,
        )

    evidence, prompt_chunks = _format_evidence(chunks)
    allow = allowed_chunk_ids(prompt_chunks)
    if use_ollama:
        model_name = model or DEFAULT_OLLAMA_MODEL
        client = OpenAI(
            base_url=ollama_openai_base_url(),
            api_key=OLLAMA_API_KEY,
            max_retries=OPENAI_MAX_RETRIES,
            # Localhost must not inherit HTTP(S)_PROXY. On managed networks the proxy can
            # accept the connection and then hang, making a healthy Ollama look offline.
            http_client=httpx.Client(trust_env=False),
        )
    else:
        model_name = model or DEFAULT_LLM_MODEL
        client = OpenAI(api_key=api_key, max_retries=OPENAI_MAX_RETRIES)

    system = (
        "You are a research regulatory navigation assistant for genomic data sharing. "
        "You surface policy provisions for human reviewers (DPO, IRB, DAC); "
        "do not issue compliance rulings or legal conclusions. "
        "You must only use the POLICY EXCERPTS block as evidence. "
        "If the excerpts do not contain enough information, say so explicitly. "
        "Return JSON only, no markdown. "
        "Each recommendation MUST be an object with keys: "
        '"text" (string) and "evidence_chunk_ids" (array of strings). '
        "Every string in evidence_chunk_ids MUST be copied exactly from a "
        "[chunk_id=...] header in POLICY EXCERPTS (no invented ids). "
        "Each recommendation must have at least one evidence_chunk_id. "
        "Write recommendation text so its wording substantially overlaps the vocabulary "
        "of the cited excerpts (shared terms/phrases), not generic boilerplate unrelated to those chunks. "
        "Optional: citations (array of {chunk_id, reason}) for extra references; "
        "those chunk_id values must also satisfy the same allow-list."
    )
    base_user = (
        f"STUDY_TYPE_GUESS: {study_type}\n\n"
        f"POLICY EXCERPTS:\n{evidence}\n\n"
        f"CONSENT_OR_DATA_USE_TEXT:\n{consent_text.strip()}\n\n"
        "Return a JSON object with keys: "
        "study_type (string), "
        "coverage (one of: complete, partial, incomplete, unknown — how fully the consent "
        "addresses themes in the retrieved policy excerpts; not a compliance verdict), "
        "missing_elements (array of strings — policy themes not clearly addressed in the consent), "
        "recommendations (array of objects, each with text and evidence_chunk_ids), "
        "citations (optional array of objects with chunk_id, reason), "
        "notes (optional string)."
    )

    suffix = ""
    attempts = 0
    max_attempts = max(1, max_grounding_retries + 1)
    out: Dict[str, Any] = {}
    while attempts < max_attempts:
        attempts += 1
        user = base_user + suffix
        messages: list[ChatCompletionMessageParam] = [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ]
        try:
            try:
                resp = client.chat.completions.create(
                    model=model_name,
                    messages=messages,
                    response_format={"type": "json_object"},
                    temperature=0.2,
                )
            except BadRequestError:
                # Ollama / some local models do not support json_object response_format.
                resp = client.chat.completions.create(
                    model=model_name,
                    messages=messages,
                    temperature=0.2,
                )
        except (RateLimitError, AuthenticationError) as e:
            logger.warning("Compliance LLM request failed: %s", type(e).__name__, exc_info=True)
            error_code = (
                "OPENAI_AUTHENTICATION_FAILED"
                if isinstance(e, AuthenticationError)
                else "OPENAI_RATE_LIMITED"
            )
            action = (
                "Ask the server operator to verify OPENAI_API_KEY, then retry."
                if isinstance(e, AuthenticationError)
                else "Wait briefly and retry, or ask the server operator to check API quota."
            )
            return _fallback_after_api_error(
                consent_text,
                study_type,
                chunks,
                grounding_strict=grounding_strict,
                error_code=error_code,
                action=action,
                min_token_overlap=overlap_floor,
            )
        except APIConnectionError:
            logger.warning("Compliance LLM connection failed", exc_info=True)
            error_code = "OLLAMA_UNAVAILABLE" if use_ollama else "OPENAI_UNAVAILABLE"
            action = (
                "Start Ollama, confirm REGBOT_OLLAMA_MODEL is installed, and retry."
                if use_ollama
                else "Retry once; if it continues, ask the server operator to check the OpenAI configuration."
            )
            return _fallback_after_api_error(
                consent_text,
                study_type,
                chunks,
                grounding_strict=grounding_strict,
                error_code=error_code,
                action=action,
                min_token_overlap=overlap_floor,
            )
        except BadRequestError as e:
            # Ollama cuts the prompt silently for models such as llama3, but answers with
            # HTTP 400 for a model that also reads images.
            if not _CONTEXT_ERROR_RE.search(str(e)):
                raise
            prompt_fits = False
        else:
            prompt_fits = not _prompt_was_cut(resp, messages)
        if not prompt_fits:
            logger.warning("Compliance prompt exceeds the context length of %s", model_name)
            return _fallback_after_api_error(
                consent_text,
                study_type,
                chunks,
                grounding_strict=grounding_strict,
                error_code="LLM_CONTEXT_TOO_SMALL",
                action=_CONTEXT_ACTION,
            )
        parse_issue = None
        try:
            data = _parse_report_json(resp.choices[0].message.content or "")
        except ValueError:
            data = {}
            parse_issue = "Model output must contain a valid JSON object."

        raw_coverage = data.get("coverage")
        if raw_coverage is None:
            raw_coverage = data.get("status")
        out = {
            "study_type": str(data.get("study_type", study_type)),
            "coverage": normalize_coverage(str(raw_coverage) if raw_coverage is not None else None),
            "missing_elements": list(data.get("missing_elements") or []),
            "recommendations": normalize_recommendations(data.get("recommendations")),
            "citations": list(data.get("citations") or []),
        }
        if data.get("notes"):
            out["notes"] = str(data["notes"])
        out["model"] = model_name

        audit = audit_report_grounding(
            out,
            allow,
            require_evidence_per_recommendation=grounding_strict,
            validate_supplementary_citations=True,
        )
        if parse_issue is not None:
            audit["ok"] = False
            audit["issues"].append(parse_issue)

        if not audit["ok"]:
            out["grounding"] = audit
            out["grounding_attempts"] = attempts
            if attempts >= max_attempts:
                note = (
                    " Model output failed programmatic citation grounding checks after retries; "
                    "treat recommendations as ungrounded."
                )
                out["notes"] = (out.get("notes") or "") + note
                return apply_phase3_enrichment(out, prompt_chunks)
            suffix = (
                "\n\nGROUNDING_FIX_REQUIRED:\n"
                + "\n".join(f"- {issue}" for issue in audit["issues"])
                + "\nAllowed chunk_id values (copy exactly into evidence_chunk_ids):\n"
                + json.dumps(sorted(allow))
                + "\nReturn the full JSON object again. "
                "Each recommendations[] item must include non-empty evidence_chunk_ids "
                "from that allow-list."
            )
            continue

        filt, ometa = filter_recommendations_by_token_overlap(
            out["recommendations"],
            prompt_chunks,
            min_overlap=overlap_floor,
        )
        out["recommendations"] = filt
        merged = dict(audit)
        merged["recommendation_count"] = len(filt)
        merged["overlap"] = ometa
        out["grounding"] = merged

        dropped_all = bool(ometa.get("dropped_all")) and overlap_floor > 0
        if dropped_all:
            issues = list(merged.get("issues", []))
            issues.append(
                "All recommendations removed: token overlap between recommendation text and "
                f"cited chunk text is below threshold ({overlap_floor}). "
                "Rewrite each recommendation to use wording aligned with the cited excerpts."
            )
            merged["issues"] = issues
            merged["ok"] = False
            out["grounding"] = merged
            out["grounding_attempts"] = attempts
            if attempts >= max_attempts:
                out["notes"] = (
                    out.get("notes", "")
                    + " Recommendations failed token-overlap checks after retries."
                )
                return apply_phase3_enrichment(out, prompt_chunks)
            suffix = (
                "\n\nTOKEN_OVERLAP_FIX_REQUIRED:\n"
                f"- Minimum token recall vs cited chunks: {overlap_floor}\n"
                "- Paraphrase the cited excerpt ideas using overlapping terms/phrases from those excerpts.\n"
                "- Keep evidence_chunk_ids pointing to the chunks your text is grounded in.\n"
                "Return the full JSON object again."
            )
            continue

        merged["ok"] = True
        out["grounding"] = merged
        out["grounding_attempts"] = attempts
        return apply_phase3_enrichment(out, prompt_chunks)

    return apply_phase3_enrichment(out, prompt_chunks)


def chat_followup_policy_qa(
    chunks: List[Dict[str, Any]],
    consent_text: str,
    messages: List[Dict[str, str]],
    *,
    api_key: Optional[str] = None,
    model: Optional[str] = None,
) -> str:
    """
    Multi-turn Q&A using only retrieved chunks as policy evidence (same headers as navigation report).
    ``messages`` are prior turns: {"role": "user"|"assistant", "content": "..."}.
    Does not replace programmatic JSON grounding; for exploratory follow-up only. Not legal advice.
    """
    if not chunks:
        return (
            "No policy chunks available. Ingest the corpus or narrow your jurisdiction filter, "
            "then try again."
        )

    provider = llm_provider()
    use_ollama = provider == "ollama"
    use_openai = provider == "openai" and bool(api_key)
    if not use_ollama and not use_openai:
        return (
            "Chat is unavailable because no language model is configured.\n\n"
            "What to do: start Ollama for local use, or set REGBOT_LLM_PROVIDER=openai "
            "and provide a valid OPENAI_API_KEY.\n\n"
            "Error code: LLM_NOT_CONFIGURED"
        )

    if use_ollama:
        model_name = model or DEFAULT_OLLAMA_MODEL
        client = OpenAI(
            base_url=ollama_openai_base_url(),
            api_key=OLLAMA_API_KEY,
            max_retries=OPENAI_MAX_RETRIES,
            http_client=httpx.Client(trust_env=False),
        )
    else:
        model_name = model or DEFAULT_LLM_MODEL
        client = OpenAI(api_key=api_key, max_retries=OPENAI_MAX_RETRIES)

    evidence, prompt_chunks = _format_evidence(chunks)
    study_guess = detect_study_type(consent_text)
    system = (
        "You are a research regulatory navigation assistant for genomic data sharing. Not legal advice.\n\n"
        "Two kinds of sources:\n"
        "(1) GA4GH/policy requirements: use ONLY the POLICY EXCERPTS below. "
        "Cite chunk_id from [chunk_id=...] headers when you reference policy text.\n"
        "(2) The participant consent / data-use text: use CONSENT_OR_DATA_USE_TEXT below. "
        "For **study type** as used in the navigation JSON report, use this exact pipeline label "
        "(keyword heuristic, same as field `study_type` in Check consent):\n"
        f"STUDY_TYPE_GUESS: {study_guess}\n"
        "If the user asks what the study type is, answer with STUDY_TYPE_GUESS and say it matches "
        "the automated keyword classifier; optionally quote a short supporting phrase from the consent text. "
        "Do not invent a different category (e.g. 'research study') unless the user asks for informal wording "
        "— in that case, still mention STUDY_TYPE_GUESS first.\n\n"
        f"POLICY EXCERPTS:\n{evidence}\n\n"
        "CONSENT_OR_DATA_USE_TEXT:\n"
        f"{consent_text.strip()}"
    )

    history: List[ChatCompletionMessageParam] = [{"role": "system", "content": system}]
    for m in messages[-24:]:
        role = m.get("role")
        content = (m.get("content") or "").strip()
        if not content:
            continue
        # Build with a literal role so the message matches one TypedDict variant exactly;
        # a plain {"role": role, ...} dict is ambiguous across the union.
        if role == "user":
            history.append({"role": "user", "content": content})
        elif role == "assistant":
            history.append({"role": "assistant", "content": content})

    try:
        resp = client.chat.completions.create(
            model=model_name,
            messages=history,
            temperature=0.3,
        )
        # Ollama drops earlier turns first, which leaves the excerpts complete. It cuts into them
        # when they and the last message do not fit.
        if _prompt_was_cut(resp, [history[0], history[-1]]):
            logger.warning("Chat prompt exceeds the context length of %s", model_name)
            return _CHAT_CONTEXT_REPLY
        reply = (resp.choices[0].message.content or "").strip() or "(empty reply)"
        invalid_ids = _invalid_chat_citation_ids(reply, prompt_chunks)
        if invalid_ids:
            allow = sorted(allowed_chunk_ids(prompt_chunks))
            logger.warning("Chat reply cited unknown chunk ids: %s", invalid_ids)
            correction: List[ChatCompletionMessageParam] = [
                *history,
                {"role": "assistant", "content": reply},
                {
                    "role": "user",
                    "content": (
                        "Rewrite the complete answer because the previous response cited chunk ids "
                        f"outside the policy excerpts in the prompt: {invalid_ids}. Use only these exact "
                        f"chunk ids when citing policy text: {allow}. Do not mention or reuse any "
                        "other chunk id."
                    ),
                },
            ]
            resp = client.chat.completions.create(
                model=model_name,
                messages=correction,
                temperature=0.1,
            )
            if _prompt_was_cut(resp, [correction[0], correction[-1]]):
                logger.warning("Chat correction exceeds the context length of %s", model_name)
                return _CHAT_CONTEXT_REPLY
            reply = (resp.choices[0].message.content or "").strip() or "(empty reply)"
            invalid_ids = _invalid_chat_citation_ids(reply, prompt_chunks)
            if invalid_ids:
                logger.warning(
                    "Corrected chat reply still cited unknown chunk ids: %s", invalid_ids
                )
                return (
                    "RegBot could not produce an answer with fully verifiable chunk citations.\n\n"
                    "What to do: review the retrieved policy excerpts shown below and retry the "
                    "question.\n\n"
                    "Error code: CHAT_CITATION_GROUNDING_FAILED"
                )
    except (RateLimitError, AuthenticationError, APIConnectionError, BadRequestError) as e:
        logger.warning("Chat LLM request failed: %s", type(e).__name__, exc_info=True)
        if isinstance(e, BadRequestError) and _CONTEXT_ERROR_RE.search(str(e)):
            return _CHAT_CONTEXT_REPLY
        if use_ollama:
            return (
                "RegBot could not reach the local Ollama service.\n\n"
                "What to do: run `ollama serve`, confirm the model named by "
                "REGBOT_OLLAMA_MODEL is installed, and then retry.\n\n"
                "Error code: OLLAMA_UNAVAILABLE"
            )
        if isinstance(e, AuthenticationError):
            return (
                "OpenAI rejected the configured API credentials.\n\n"
                "What to do: ask the server operator to verify OPENAI_API_KEY and retry.\n\n"
                "Error code: OPENAI_AUTHENTICATION_FAILED"
            )
        if isinstance(e, RateLimitError):
            return (
                "The OpenAI request was rate-limited or has insufficient quota.\n\n"
                "What to do: wait briefly and retry, or ask the server operator to check API quota.\n\n"
                "Error code: OPENAI_RATE_LIMITED"
            )
        return (
            "RegBot could not complete the OpenAI request.\n\n"
            "What to do: retry once. If the problem continues, ask the server operator to "
            "check the API configuration and logs.\n\n"
            "Error code: OPENAI_UNAVAILABLE"
        )

    return reply
