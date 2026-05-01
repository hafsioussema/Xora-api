"""
Hedera Mirror Node client.
Fetches on-chain metrics: transaction count, HBAR supply,
network info from the public Hedera Mirror Node REST API.
"""
import structlog
from datetime import datetime, timezone
import httpx

from app.config import settings

logger = structlog.get_logger(__name__)


class HederaClient:
    """Async client for the Hedera Mirror Node REST API."""

    def __init__(self, base_url: str | None = None):
        self.base_url = (base_url or settings.hedera_mirror_node_url).rstrip("/")
        # HIGH-02: Setup connection pool with tuned limits for Mirror Node requests
        limits = httpx.Limits(
            max_keepalive_connections=50, 
            max_connections=100, 
            keepalive_expiry=30.0
        )
        self.client = httpx.AsyncClient(timeout=15.0, limits=limits)

    async def fetch_network_supply(self) -> dict | None:
        """Fetch current HBAR supply stats."""
        try:
            url = f"{self.base_url}/api/v1/network/supply"
            logger.info(" Fetching Hedera network supply from %s", url)
            resp = await self.client.get(url)
            resp.raise_for_status()
            data = resp.json()

            total_supply = int(data.get("total_supply", 0)) / 1e8  # tinybars → HBAR
            released_supply = int(data.get("released_supply", 0)) / 1e8

            return {
                "timestamp": datetime.now(timezone.utc),
                "symbol": "HBAR",
                "metric_type": "network_supply",
                "value": released_supply,
                "network": "hedera_mainnet",
                "source": "mirror_node",
                "extra": {
                    "total_supply": total_supply,
                    "released_supply": released_supply,
                },
            }
        except Exception as exc:
            logger.error("   Network supply fetch failed: %s", exc)
            return None

    async def fetch_transaction_count(self, window_seconds: int = 3600) -> dict | None:
        """
        Count transactions in the last `window_seconds`.
        Uses the /transactions endpoint with timestamp filter.
        """
        try:
            now = datetime.now(timezone.utc)
            since_ts = now.timestamp() - window_seconds

            url = f"{self.base_url}/api/v1/transactions"
            params = {
                "timestamp": f"gt:{since_ts:.9f}",
                "limit": 1,
                "order": "desc",
            }
            logger.info(" Fetching Hedera transaction count (last %ds)", window_seconds)
            resp = await self.client.get(url, params=params)
            resp.raise_for_status()
            data = resp.json()

            # The API doesn't directly give a count, so we use the
            # transactions list length (capped at limit). For accurate
            # counts, we'd need to paginate — here we just check activity.
            tx_list = data.get("transactions", [])
            has_activity = len(tx_list) > 0

            return {
                "timestamp": datetime.now(timezone.utc),
                "symbol": "HBAR",
                "metric_type": "transaction_activity",
                "value": 1.0 if has_activity else 0.0,
                "network": "hedera_mainnet",
                "source": "mirror_node",
            }
        except Exception as exc:
            logger.error("   Transaction count fetch failed: %s", exc)
            return None

    async def fetch_all_metrics(self) -> list[dict]:
        """Fetch all available on-chain metrics."""
        metrics = []

        supply = await self.fetch_network_supply()
        if supply:
            metrics.append(supply)

        tx = await self.fetch_transaction_count()
        if tx:
            metrics.append(tx)

        logger.info("   Collected %d on-chain metrics", len(metrics))
        return metrics

    async def close(self):
        """Close the HTTP client."""
        await self.client.aclose()
