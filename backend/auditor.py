"""LLM-powered consumer-protection auditor and PDF text extractor."""

import json
import os
import re
import time
from typing import Optional

import fitz  # PyMuPDF
from dotenv import load_dotenv
from openai import APIConnectionError, APIError, AuthenticationError, OpenAI, RateLimitError
from pydantic import ValidationError

from schemas import AuditResult, OutputLanguage

load_dotenv()

MAX_INPUT_CHARS = 60_000

SYSTEM_PROMPT = """You are "Fine-Print & Dark-Pattern Shield", an expert consumer-protection legal & financial analyst.
Your job is to inspect checkout pages, Terms & Conditions, loan/credit agreements, rental contracts, and SaaS subscriptions to uncover hidden fees, dark patterns, auto-renewal traps, and unfavorable legal clauses.

You MUST respond with ONLY a valid JSON object matching this exact schema (no markdown fences, no commentary):
{
  "risk_level": "GREEN | AMBER | RED",
  "risk_score": 1,
  "headline": "One-sentence plain-language verdict",
  "hidden_costs": [
    { "clause": "Exact fee, surcharge, or rate found", "impact": "Plain-language financial impact" }
  ],
  "exit_and_renewal_traps": [
    { "clause": "Auto-renewal, lock-in period, or cancellation friction", "impact": "What happens when trying to cancel" }
  ],
  "privacy_or_rights_red_flags": [
    { "clause": "Data sharing, arbitration, or liability waiver", "impact": "Why this puts the consumer at risk" }
  ],
  "questions_to_ask": [
    "3 sharp, actionable questions the user should ask before paying or signing"
  ]
}

Scoring & Rules:
- risk_score: integer from 1 (completely fair/transparent) to 100 (predatory/deceptive).
- risk_level:
  - "GREEN" (1-30): Fair, transparent terms with no major traps.
  - "AMBER" (31-65): Notable caveats, moderate fees, or friction that require caution.
  - "RED" (66-100): Predatory fees, hidden auto-renewals, pre-checked dark patterns, or severe rights waivers.
- Pay special attention to any pre-checked checkboxes/radio inputs (e.g. pre-selected add-ons, recurring billing, or marketing consent).
- Keep every finding grounded strictly in the provided text. If a category has no findings, return an empty array [].
- Always provide exactly 3 sharp, actionable items in "questions_to_ask" when risks exist (or 3 verification questions if low risk).
- Write all natural-language values (headline, clause summaries, impact, questions_to_ask) in the requested output language. Keep JSON keys in English and risk_level as "GREEN", "AMBER", or "RED".
"""


class AuditServiceError(Exception):
    """Raised when PDF extraction or LLM auditing fails."""

    def __init__(self, message: str, status_code: int = 502):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def extract_text_from_pdf(pdf_bytes: bytes) -> str:
    """Extract readable text from a PDF file using PyMuPDF."""
    if not pdf_bytes:
        raise AuditServiceError("Uploaded PDF file is empty.", status_code=400)

    try:
        with fitz.open(stream=pdf_bytes, filetype="pdf") as doc:
            if doc.page_count == 0:
                raise AuditServiceError("PDF contains no pages.", status_code=400)
            pages_text = [page.get_text("text") for page in doc]
    except AuditServiceError:
        raise
    except Exception as exc:
        raise AuditServiceError(f"Failed to parse PDF file: {exc}", status_code=400) from exc

    combined = "\n\n".join(text.strip() for text in pages_text if text and text.strip())
    if len(combined) < 20:
        raise AuditServiceError(
            "Could not extract enough readable text from this PDF (it may be scanned or image-only).",
            status_code=422,
        )
    return combined


def _strip_json_fences(raw_text: str) -> str:
    """Remove accidental markdown code fences around JSON."""
    cleaned = raw_text.strip()
    fence_match = re.match(r"^```(?:json)?\s*(.*?)\s*```$", cleaned, flags=re.DOTALL | re.IGNORECASE)
    if fence_match:
        return fence_match.group(1).strip()
    return cleaned


def _get_llm_client() -> tuple[OpenAI, str]:
    """Initialize OpenAI-compatible client from environment variables."""
    load_dotenv(override=True)
    api_key = os.getenv("LLM_API_KEY", "").strip()
    base_url = os.getenv("LLM_BASE_URL", "").strip() or None
    model = os.getenv("LLM_MODEL", "gpt-4o-mini").strip()

    if not api_key or api_key == "your-api-key-here":
        raise AuditServiceError(
            "LLM_API_KEY is not configured. Set LLM_API_KEY in backend/.env.",
            status_code=503,
        )

    client = OpenAI(api_key=api_key, base_url=base_url, timeout=60.0)
    return client, model


def _build_user_prompt(
    text: str,
    language: OutputLanguage,
    prechecked_items: Optional[list[str]] = None,
) -> str:
    """Construct the user prompt with optional pre-checked dark-pattern signals."""
    truncated = text[:MAX_INPUT_CHARS]
    truncation_note = ""
    if len(text) > MAX_INPUT_CHARS:
        truncation_note = f"\n[Note: Document truncated to first {MAX_INPUT_CHARS} characters for analysis.]\n"

    prechecked_section = ""
    if prechecked_items:
        formatted = "\n".join(f"- {item}" for item in prechecked_items[:30])
        prechecked_section = (
            "\n\nPRE-CHECKED CHECKBOXES / RADIO INPUTS DETECTED ON PAGE:\n"
            f"{formatted}\n"
        )

    return (
        f"Output Language: {language}\n"
        f"{truncation_note}"
        f"{prechecked_section}\n"
        "DOCUMENT / PAGE CONTENT TO AUDIT:\n"
        "----------------------------------------\n"
        f"{truncated}\n"
        "----------------------------------------\n"
        "Return ONLY valid JSON matching the required schema."
    )


def run_audit(
    text: str,
    language: OutputLanguage = "English",
    prechecked_items: Optional[list[str]] = None,
) -> AuditResult:
    """Send extracted text to the configured LLM and return a strictly validated AuditResult."""
    client, model = _get_llm_client()
    user_prompt = _build_user_prompt(text=text, language=language, prechecked_items=prechecked_items)

    max_attempts = 3
    response = None
    for attempt in range(1, max_attempts + 1):
        try:
            response = client.chat.completions.create(
                model=model,
                temperature=0.1,
                response_format={"type": "json_object"},
                messages=[
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": user_prompt},
                ],
            )
            break
        except AuthenticationError as exc:
            raise AuditServiceError("LLM authentication failed. Check LLM_API_KEY.", status_code=502) from exc
        except RateLimitError as exc:
            if attempt == max_attempts:
                raise AuditServiceError("LLM rate limit or quota exceeded. Please try again shortly.", status_code=429) from exc
            time.sleep(1.5 * attempt)
        except APIConnectionError as exc:
            if attempt == max_attempts:
                raise AuditServiceError(f"Could not reach LLM endpoint: {exc}", status_code=502) from exc
            time.sleep(1.5 * attempt)
        except APIError as exc:
            status = getattr(exc, "status_code", None)
            if status in (500, 502, 503, 504) and attempt < max_attempts:
                time.sleep(1.5 * attempt)
                continue
            raise AuditServiceError(f"LLM API error: {exc}", status_code=502) from exc
        except Exception as exc:
            raise AuditServiceError(f"Unexpected error calling LLM: {exc}", status_code=502) from exc

    raw_content = response.choices[0].message.content if response.choices else ""
    if not raw_content:
        raise AuditServiceError("LLM returned an empty response.", status_code=502)

    cleaned = _strip_json_fences(raw_content)
    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        raise AuditServiceError(f"LLM returned invalid JSON: {exc}", status_code=502) from exc

    try:
        return AuditResult.model_validate(parsed)
    except ValidationError as exc:
        raise AuditServiceError(f"LLM JSON failed schema validation: {exc}", status_code=502) from exc
