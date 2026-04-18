"""
Crypto news sentiment client using CryptoPanic API.
Fetches recent crypto news with community sentiment votes.
Free tier: requires API key (sign up at cryptopanic.com/developers/api/).
Falls back gracefully if no API key is provided.
"""
import structlog
from datetime import datetime, timezone
import httpx

from app.config import settings

logger = structlog.get_logger(__name__)

CRYPTOPANIC_URL = "https://cryptopanic.com/api/free/v1/posts/"


class NewsClient:
    """Async client for CryptoPanic crypto news API."""

    def __init__(self, api_key: str = ""):
        self.api_key = api_key or settings.cryptopanic_api_key
        self.client = httpx.AsyncClient(timeout=10.0)

    async def fetch_news_sentiment(self, symbol: str = "HBAR") -> dict | None:
        """
        Fetch recent news for a symbol and compute aggregate sentiment.
        Returns a sentiment document ready for MongoDB.

        CryptoPanic provides vote counts (positive, negative, important, etc.)
        which we use to approximate a sentiment score.
        """
        if not self.api_key:
            logger.info(" CryptoPanic API key not set — skipping news sentiment.")
            return None

        try:
            logger.info(" Fetching news sentiment for %s", symbol)
            params = {
                "auth_token": self.api_key,
                "currencies": symbol,
                "filter": "hot",
                "public": "true",
            }
            resp = await self.client.get(CRYPTOPANIC_URL, params=params)
            resp.raise_for_status()
            data = resp.json()

            results = data.get("results", [])
            if not results:
                logger.info("    No news articles found for %s", symbol)
                return {
                    "timestamp": datetime.now(timezone.utc),
                    "symbol": symbol,
                    "source": "cryptopanic",
                    "sentiment_score": 0.0,
                    "volume": 0,
                    "keywords": [],
                }

            # Aggregate sentiment from vote counts
            positive_count = 0
            negative_count = 0
            titles: list[str] = []

            for article in results[:20]:  # cap at 20 articles
                votes = article.get("votes", {})
                positive_count += votes.get("positive", 0)
                negative_count += votes.get("negative", 0)
                title = article.get("title", "")
                if title:
                    titles.append(title)

            total_votes = positive_count + negative_count
            if total_votes > 0:
                # Score: -1.0 (all negative) → +1.0 (all positive)
                score = (positive_count - negative_count) / total_votes
            else:
                score = 0.0

            # Extract top keywords from titles
            keywords = self._extract_keywords(titles, symbol)

            return {
                "timestamp": datetime.now(timezone.utc),
                "symbol": symbol,
                "source": "cryptopanic",
                "sentiment_score": round(score, 4),
                "volume": len(results),
                "keywords": keywords[:10],
            }
        except (Exception, ValueError, TypeError, KeyError) as exc:
            logger.error("   News sentiment fetch failed: %s", exc)
            return None

    @staticmethod
    def _extract_keywords(titles: list[str], symbol: str) -> list[str]:
        """Extract simple keyword list from article titles."""
        # Simple keyword extraction — just get unique lowercase words
        # that appear frequently. A real system would use NLP.
        word_counts: dict[str, int] = {}
        stop_words = {"the", "a", "an", "is", "are", "was", "for", "to", "in", "on", "at", "and", "or", "of", "with"}

        for title in titles:
            for word in title.lower().split():
                word = word.strip(".,!?;:'\"()-")
                if len(word) > 2 and word not in stop_words and word != symbol.lower():
                    word_counts[word] = word_counts.get(word, 0) + 1

        # Return top keywords by frequency
        sorted_words = sorted(word_counts.items(), key=lambda x: x[1], reverse=True)
        return [w for w, _ in sorted_words[:10]]

    async def close(self):
        await self.client.aclose()
