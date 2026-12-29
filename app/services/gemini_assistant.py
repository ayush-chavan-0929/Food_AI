"""Optional Google Gemini (MakerSuite / Google AI Studio free tier) assistant.

Uses the official `google-genai` SDK with `GEMINI_API_KEY`.
If no key is configured or the API call fails, gracefully falls back to
an evidence-based deterministic summary so the platform remains 100% functional.

Safety rule: The LLM is NEVER used to certify food safety or override rules.
"""

from __future__ import annotations

from typing import Any

from app.core.config import get_settings

SYSTEM_INSTRUCTION = (
    "You are FoodBridge AI's operations assistant. You explain demand forecasts, "
    "surplus estimates, recipient matching, OR-Tools allocation results, and verified "
    "redistribution impact clearly and concisely. "
    "STRICT RULES: "
    "1) Never certify or guarantee food safety; always state that configured rule checks "
    "and human/recipient inspection are required. "
    "2) Distinguish clearly between verified collected quantities and estimated equivalents "
    "or synthetic demo data. "
    "3) Ground every number strictly in the provided platform context."
)


def _deterministic_fallback(prompt: str, context: dict[str, Any], context_type: str) -> str:
    impact = context.get("impact", {})
    counts = context.get("counts", {})
    lines = [
        "**FoodBridge AI Summary (Local Mode — Gemini API key not configured)**",
        "",
        f"- Registered organisations: **{counts.get('donors', 0)} donors**, **{counts.get('recipients', 0)} recipients**.",
        f"- Donations tracked: **{counts.get('donations', 0)}** ({counts.get('eligible_donations', 0)} eligible for matching).",
        f"- Verified quantity collected: **{impact.get('verified_collected_kg', 0):.1f} kg** "
        f"(estimated ~{impact.get('estimated_meals_equivalent', 0):.0f} meals; clearly labelled estimate).",
        f"- Collection completion rate: **{impact.get('completion_rate_pct', 0):.1f}%**.",
    ]
    if context_type == "forecast":
        lines.append(
            "- Demand forecasting uses chronological evaluation comparing Seasonal Naive, Moving Average, "
            "Exponential Smoothing, and XGBoost on MAE, RMSE, and WAPE."
        )
    elif context_type == "allocation":
        lines.append(
            "- Allocation optimisation uses Google OR-Tools to balance distance, deadline urgency, and "
            "recipient capacity, compared against the nearest-recipient baseline."
        )
    lines.extend(
        [
            "",
            f"*Your question:* \"{prompt}\"",
            "*Tip:* Add a free Google AI Studio (`GEMINI_API_KEY`) key to `.env` to enable natural-language "
            "Gemini Flash responses.",
        ]
    )
    return "\n".join(lines)


def generate_assistant_reply(
    prompt: str,
    context: dict[str, Any],
    context_type: str = "general",
) -> dict[str, Any]:
    settings = get_settings()
    disclaimer = (
        "AI-generated explanation for decision support only. Not a food safety certification. "
        "Verify quantities and food handling before collection."
    )

    if not settings.gemini_api_key.strip():
        return {
            "reply": _deterministic_fallback(prompt, context, context_type),
            "provider": "local-deterministic-fallback",
            "model": "none",
            "used_fallback": True,
            "disclaimer": disclaimer,
        }

    try:
        from google import genai
        from google.genai import types

        client = genai.Client(api_key=settings.gemini_api_key.strip())
        user_content = (
            f"Context category: {context_type}\n"
            f"Current platform snapshot (JSON):\n{context}\n\n"
            f"User question: {prompt}"
        )
        response = client.models.generate_content(
            model=settings.gemini_model,
            contents=user_content,
            config=types.GenerateContentConfig(
                system_instruction=SYSTEM_INSTRUCTION,
                temperature=0.3,
                max_output_tokens=600,
            ),
        )
        text = (response.text or "").strip()
        if not text:
            raise RuntimeError("Empty response from Gemini API.")
        return {
            "reply": text,
            "provider": "google-gemini-free-tier",
            "model": settings.gemini_model,
            "used_fallback": False,
            "disclaimer": disclaimer,
        }
    except Exception as exc:
        fallback_text = _deterministic_fallback(prompt, context, context_type)
        return {
            "reply": f"{fallback_text}\n\n*Note: Gemini call failed ({type(exc).__name__}: {exc}).*",
            "provider": "local-deterministic-fallback",
            "model": settings.gemini_model,
            "used_fallback": True,
            "disclaimer": disclaimer,
        }
