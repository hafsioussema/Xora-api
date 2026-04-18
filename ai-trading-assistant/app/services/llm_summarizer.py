"""
Optional LLM summarizer using Claude API.
Generates natural-language explanations from structured prediction data.
"""
import structlog
import httpx

from app.config import settings

logger = structlog.get_logger(__name__)


async def generate_llm_summary(
    prediction: str,
    confidence: float,
    feature_importances: list[dict],
    factors: list[dict],
    symbol: str,
) -> str | None:
    """
    Call Claude API to generate a natural-language explanation.
    Returns None if API key is not configured or call fails.
    """
    api_key = settings.claude_api_key
    if not api_key:
        logger.debug("Claude API key not configured — skipping LLM summary")
        return None

    # Build prompt
    top_features = feature_importances[:5] if feature_importances else []
    features_text = "\n".join(
        f"- {f['feature_name']}: importance={f['importance']:.4f}, "
        f"direction={f['direction']}, {f.get('interpretation', '')}"
        for f in top_features
    )
    factors_text = "\n".join(
        f"- {f['name']}: {f['value']} ({f['interpretation']})"
        for f in factors
    )

    prompt = f"""You are an AI trading analyst. Explain this prediction concisely in 2-3 sentences for a trader.

Symbol: {symbol}
Prediction: {prediction} (confidence: {confidence:.0%})

Top contributing features (SHAP):
{features_text}

Key indicators:
{factors_text}

Write a clear, actionable explanation. Focus on WHY the model made this prediction. Do not use markdown."""

    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            response = await client.post(
                "https://api.anthropic.com/v1/messages",
                headers={
                    "x-api-key": api_key,
                    "anthropic-version": "2023-06-01",
                    "content-type": "application/json",
                },
                json={
                    "model": "claude-3-haiku-20240307",
                    "max_tokens": 200,
                    "messages": [{"role": "user", "content": prompt}],
                },
            )

            if response.status_code == 200:
                data = response.json()
                content = data.get("content", [])
                if content and isinstance(content, list):
                    return content[0].get("text", "").strip()

            logger.warning("Claude API returned %d", response.status_code)
            return None

    except (Exception, ValueError, TypeError, KeyError) as exc:
        logger.warning("LLM summary generation failed: %s", exc)
        return None
