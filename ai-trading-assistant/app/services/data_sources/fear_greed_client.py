"""
Crypto Fear & Greed Index client.
Fetches the current market sentiment index from alternative.me.
Free, no API key required.
"""
import structlog
from datetime import datetime, timezone
import httpx

logger = structlog.get_logger(__name__)

FEAR_GREED_URL = "https://api.alternative.me/fng/"


class FearGreedClient:
    """Async client for the Crypto Fear & Greed Index."""

    def __init__(self):
        self.client = httpx.AsyncClient(timeout=10.0)

    async def fetch_current(self) -> dict | None:
        """
        Fetch the latest Fear & Greed Index value.
        Returns a sentiment document ready for MongoDB.

        The index ranges 0–100:
          0-24  = Extreme Fear
          25-49 = Fear
          50    = Neutral
          51-74 = Greed
          75-100 = Extreme Greed

        We normalize to -1.0 … +1.0 for our schema.
        """
        try:
            logger.info(" Fetching Fear & Greed Index")
            resp = await self.client.get(FEAR_GREED_URL, params={"limit": 1})
            resp.raise_for_status()
            data = resp.json()

            entries = data.get("data", [])
            if not entries:
                logger.warning("    No Fear & Greed data returned")
                return None

            entry = entries[0]
            raw_value = int(entry.get("value", 50))
            classification = entry.get("value_classification", "Neutral")

            # Normalize 0–100 → -1.0…+1.0
            normalized = (raw_value - 50) / 50.0

            return {
                "timestamp": datetime.now(timezone.utc),
                "symbol": "HBAR",
                "source": "fear_greed_index",
                "sentiment_score": round(normalized, 4),
                "volume": raw_value,  # store raw 0–100 value here
                "keywords": [classification.lower()],
            }
        except (Exception, ValueError, TypeError, KeyError) as exc:
            logger.error("   Fear & Greed fetch failed: %s", exc)
            return None

    async def fetch_history(self, days: int = 7) -> list[dict]:
        """Fetch historical Fear & Greed data."""
        try:
            resp = await self.client.get(FEAR_GREED_URL, params={"limit": days})
            resp.raise_for_status()
            data = resp.json()

            results = []
            for entry in data.get("data", []):
                raw_value = int(entry.get("value", 50))
                ts = int(entry.get("timestamp", 0))
                classification = entry.get("value_classification", "Neutral")

                results.append({
                    "timestamp": datetime.fromtimestamp(ts, tz=timezone.utc),
                    "symbol": "HBAR",
                    "source": "fear_greed_index",
                    "sentiment_score": round((raw_value - 50) / 50.0, 4),
                    "volume": raw_value,
                    "keywords": [classification.lower()],
                })

            logger.info("   Got %d Fear & Greed entries", len(results))
            return results
        except (Exception, ValueError, TypeError, KeyError) as exc:
            logger.error("   Fear & Greed history fetch failed: %s", exc)
            return []

    async def close(self):
        await self.client.aclose()
