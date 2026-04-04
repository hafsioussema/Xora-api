"""
Macro signal client using public FRED graph CSV endpoints.
"""
import csv
import io
import logging
from datetime import datetime, timezone

import httpx

logger = logging.getLogger(__name__)

FRED_GRAPH_URL = "https://fred.stlouisfed.org/graph/fredgraph.csv"


class MacroClient:
    """Async client for macro market proxies."""

    def __init__(self):
        self.client = httpx.AsyncClient(timeout=15.0)

    async def fetch_current(self) -> list[dict]:
        series_map = {
            "us10y": ("DGS10", "pct"),
            "fed_funds": ("DFF", "pct"),
            "vix": ("VIXCLS", "index"),
            "dxy": ("DTWEXBGS", "index"),
            "us2y": ("DGS2", "pct"),
        }

        results: list[dict] = []
        for signal_type, (series_id, unit) in series_map.items():
            try:
                rows = await self._fetch_series(series_id)
                if not rows:
                    continue
                timestamp, value = rows[-1]
                results.append(
                    {
                        "timestamp": timestamp,
                        "symbol": "GLOBAL",
                        "source": "fred",
                        "signal_type": signal_type,
                        "value": float(value),
                        "unit": unit,
                        "metadata": {"series_id": series_id},
                    }
                )
            except Exception as exc:
                logger.warning("  ⚠️  Macro series %s failed: %s", signal_type, exc)

        if results:
            levels = {item["signal_type"]: float(item["value"]) for item in results}
            macro_score = self._build_macro_score(levels)
            results.append(
                {
                    "timestamp": datetime.now(timezone.utc),
                    "symbol": "GLOBAL",
                    "source": "macro_aggregate",
                    "signal_type": "macro_risk_score",
                    "value": round(macro_score, 4),
                    "unit": "score",
                    "metadata": levels,
                }
            )

        return results

    async def _fetch_series(self, series_id: str) -> list[tuple[datetime, float]]:
        resp = await self.client.get(FRED_GRAPH_URL, params={"id": series_id})
        resp.raise_for_status()
        text = resp.text.strip()
        if not text:
            return []

        reader = csv.DictReader(io.StringIO(text))
        out: list[tuple[datetime, float]] = []
        for row in reader:
            date_text = row.get("DATE") or row.get("date")
            value_text = row.get(series_id)
            if not date_text or not value_text or value_text == ".":
                continue
            try:
                timestamp = datetime.fromisoformat(date_text).replace(tzinfo=timezone.utc)
                value = float(value_text)
            except Exception:
                continue
            out.append((timestamp, value))
        return out

    @staticmethod
    def _build_macro_score(levels: dict[str, float]) -> float:
        score = 0.0
        vix = levels.get("vix")
        dxy = levels.get("dxy")
        us10y = levels.get("us10y")
        us2y = levels.get("us2y")
        fed_funds = levels.get("fed_funds")

        if vix is not None:
            score -= min(1.0, max(0.0, (vix - 15.0) / 20.0))
        if dxy is not None:
            score -= min(1.0, max(0.0, (dxy - 100.0) / 25.0))
        if us10y is not None:
            score -= min(1.0, max(0.0, (us10y - 3.0) / 4.0))
        if us2y is not None and us10y is not None:
            curve = us10y - us2y
            score += max(-0.5, min(0.5, curve / 4.0))
        if fed_funds is not None:
            score -= min(0.5, max(0.0, (fed_funds - 3.0) / 6.0))

        return max(-1.0, min(1.0, score))

    async def close(self):
        await self.client.aclose()