"""
Macro signal client.
Fetches latest macro proxy values from FRED CSV endpoints.
"""
import csv
import structlog
from datetime import datetime, timezone
from io import StringIO

import httpx

logger = structlog.get_logger(__name__)

# FRED CSV endpoints returning two columns: DATE,VALUE
FRED_SERIES: dict[str, str] = {
    "vix": "https://fred.stlouisfed.org/graph/fredgraph.csv?id=VIXCLS",
    "dxy": "https://fred.stlouisfed.org/graph/fredgraph.csv?id=DTWEXBGS",
    "us10y": "https://fred.stlouisfed.org/graph/fredgraph.csv?id=DGS10",
    "fed_funds": "https://fred.stlouisfed.org/graph/fredgraph.csv?id=FEDFUNDS",
    "us2y": "https://fred.stlouisfed.org/graph/fredgraph.csv?id=DGS2",
}


class MacroClient:
    """Async client that builds a set of GLOBAL macro external signals."""

    def __init__(self):
        self.client = httpx.AsyncClient(timeout=15.0)

    async def fetch_current(self) -> list[dict]:
        """Fetch the latest available value for each configured FRED series."""
        results: list[dict] = []

        for signal_type, url in FRED_SERIES.items():
            value = await self._fetch_latest_value(url)
            if value is None:
                continue

            results.append({
                "timestamp": datetime.now(timezone.utc),
                "symbol": "GLOBAL",
                "source": "fred",
                "signal_type": signal_type,
                "value": value,
                "unit": "index" if signal_type in {"vix", "dxy"} else "percent",
            })

        # Simple aggregate macro risk score from available normalized proxies.
        macro_score = self._macro_risk_score(results)
        if macro_score is not None:
            results.append({
                "timestamp": datetime.now(timezone.utc),
                "symbol": "GLOBAL",
                "source": "fred",
                "signal_type": "macro_risk_score",
                "value": macro_score,
                "unit": "score",
            })

        return results

    async def _fetch_latest_value(self, url: str) -> float | None:
        try:
            resp = await self.client.get(url)
            resp.raise_for_status()

            reader = csv.DictReader(StringIO(resp.text))
            last_value: float | None = None
            for row in reader:
                raw = (row.get("VALUE") or "").strip()
                if not raw or raw == ".":
                    continue
                try:
                    last_value = float(raw)
                except ValueError:
                    continue
            return last_value
        except (Exception, ValueError, TypeError, KeyError) as exc:
            logger.warning("Macro series fetch failed for %s: %s", url, exc)
            return None

    @staticmethod
    def _macro_risk_score(entries: list[dict]) -> float | None:
        by_type = {entry.get("signal_type"): entry.get("value") for entry in entries}
        vix = by_type.get("vix")
        dxy = by_type.get("dxy")
        us10y = by_type.get("us10y")
        fed_funds = by_type.get("fed_funds")
        us2y = by_type.get("us2y")

        components: list[float] = []

        if isinstance(vix, (int, float)):
            components.append(min(max((float(vix) - 10.0) / 40.0, 0.0), 1.0))
        if isinstance(dxy, (int, float)):
            components.append(min(max((float(dxy) - 90.0) / 30.0, 0.0), 1.0))
        if isinstance(us10y, (int, float)):
            components.append(min(max(float(us10y) / 8.0, 0.0), 1.0))
        if isinstance(fed_funds, (int, float)):
            components.append(min(max(float(fed_funds) / 8.0, 0.0), 1.0))
        if isinstance(us2y, (int, float)):
            components.append(min(max(float(us2y) / 8.0, 0.0), 1.0))

        if not components:
            return None
        return round(sum(components) / len(components), 4)

    async def close(self):
        await self.client.aclose()
