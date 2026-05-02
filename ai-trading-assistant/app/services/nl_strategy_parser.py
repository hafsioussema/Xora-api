"""
NL -> Strategy parser for backtesting.

Converts plain-English trading rules into a structured strategy config
that can be executed by the backtest engine.
"""

from __future__ import annotations

import json
import structlog
import re
from typing import Any

from app.services.gemini_service import gemini_service

logger = structlog.get_logger(__name__)


DEFAULT_BACKTEST_PARAMS = {
    "stop_loss_pct": 2.0,
    "take_profit_pct": 5.0,
    "min_confidence": 0.5,
    "initial_capital": 10000.0,
    "fee_bps": 10.0,
    "train_window": 200,
    "test_window": 50,
    "backtest_mode": "assisted",
    "intrabar_sequence": "auto",
}


class NLStrategyParserService:
    def __init__(self) -> None:
        pass

    async def parse(
        self,
        text: str,
        symbol: str = "HBAR/USDT",
        timeframe: str = "1h",
        prefer_llm: bool = True,
    ) -> dict[str, Any]:
        nl_text = (text or "").strip()
        if not nl_text:
            return {
                "status": "error",
                "message": "Strategy text is required",
                "parser_used": "none",
            }

        llm_error: str | None = None
        parsed: dict[str, Any] | None = None

        if prefer_llm:
            try:
                parsed = await self._parse_with_llm(nl_text, symbol=symbol, timeframe=timeframe)
            except Exception as exc:
                llm_error = str(exc)
                logger.warning("nl_strategy_llm_parse_failed: %s", exc)

        if not parsed:
            parsed = self._parse_with_heuristics(nl_text, symbol=symbol, timeframe=timeframe)
            parser_used = "heuristic"
        else:
            parser_used = "llm"

        parsed = self._normalize_strategy(parsed, symbol=symbol, timeframe=timeframe)
        parse_confidence, confidence_reasons = self._estimate_parse_confidence(parsed, parser_used=parser_used)
        if llm_error:
            parsed["llm_error"] = llm_error
        parsed["parser_used"] = parser_used
        parsed["parse_confidence"] = parse_confidence
        parsed["parse_confidence_reasons"] = confidence_reasons
        parsed["rejected"] = parse_confidence < 0.6
        if parsed["rejected"]:
            parsed["status"] = "error"
            parsed["message"] = "Parsed strategy confidence too low; please clarify entry/exit rules."
            return parsed
        parsed["status"] = "ok"
        return parsed

    async def _parse_with_llm(self, text: str, symbol: str, timeframe: str) -> dict[str, Any] | None:
        system_prompt = (
            "You convert natural language trading strategy text into strict JSON. "
            "Return ONLY valid JSON, no markdown. "
            "Schema: "
            "{"
            "  \"strategy\": {"
            "    \"name\": string,"
            "    \"description\": string,"
            "    \"symbol\": string,"
            "    \"timeframe\": string,"
            "    \"entry_logic\": \"all\"|\"any\","
            "    \"entry_conditions\": ["
            "      {\"indicator\": string, \"operator\": string, \"value\": number|null, \"period\": number|null}"
            "    ],"
            "    \"exit\": {\"stop_loss_pct\": number, \"take_profit_pct\": number}"
            "  }"
            "}. "
            "Allowed indicators: rsi, macd_histogram, macd_line, price, sma, ema, bollinger_percent_b, volume_ratio. "
            "Allowed operators: lt, lte, gt, gte, crosses_above, crosses_below."
        )

        user_prompt = (
            f"Symbol: {symbol}\n"
            f"Timeframe: {timeframe}\n"
            f"Strategy text: {text}\n"
            "Return JSON now."
        )

        result = await gemini_service.call_with_progressive_timeout(
            system_prompt=system_prompt,
            user_message=user_prompt,
            use_cache=False,
        )
        raw = (result or {}).get("response")
        if not raw:
            return None

        parsed = self._extract_json_object(raw)
        if not isinstance(parsed, dict):
            return None
        if "strategy" not in parsed:
            return None
        return parsed

    def _parse_with_heuristics(self, text: str, symbol: str, timeframe: str) -> dict[str, Any]:
        lower = text.lower()
        entry_conditions: list[dict[str, Any]] = []
        entry_logic = "all" if re.search(r"\band\b", lower) else "any"

        # RSI
        for m in re.finditer(r"rsi\s*(?:is\s*)?(?:below|under|<)\s*(\d{1,3}(?:\.\d+)?)", lower):
            entry_conditions.append({"indicator": "rsi", "operator": "lt", "value": float(m.group(1)), "period": 14})
        for m in re.finditer(r"rsi\s*(?:is\s*)?(?:above|over|>)\s*(\d{1,3}(?:\.\d+)?)", lower):
            entry_conditions.append({"indicator": "rsi", "operator": "gt", "value": float(m.group(1)), "period": 14})

        # MACD crosses
        if re.search(r"macd.*(?:cross(?:es)?\s*(?:up|above)|bullish\s*cross)", lower):
            entry_conditions.append({"indicator": "macd_histogram", "operator": "crosses_above", "value": 0.0, "period": None})
        if re.search(r"macd.*(?:cross(?:es)?\s*(?:down|below)|bearish\s*cross)", lower):
            entry_conditions.append({"indicator": "macd_histogram", "operator": "crosses_below", "value": 0.0, "period": None})

        # Price vs moving average
        for m in re.finditer(r"price\s*(?:is\s*)?(?:above|>)\s*(?:the\s*)?(sma|ema)\s*(\d{1,3})", lower):
            entry_conditions.append({"indicator": m.group(1), "operator": "gt", "value": None, "period": int(m.group(2))})
        for m in re.finditer(r"price\s*(?:is\s*)?(?:below|<)\s*(?:the\s*)?(sma|ema)\s*(\d{1,3})", lower):
            entry_conditions.append({"indicator": m.group(1), "operator": "lt", "value": None, "period": int(m.group(2))})

        # Bollinger
        if re.search(r"bollinger.*(?:lower|oversold)", lower):
            entry_conditions.append({"indicator": "bollinger_percent_b", "operator": "lt", "value": 0.2, "period": 20})
        if re.search(r"bollinger.*(?:upper|overbought)", lower):
            entry_conditions.append({"indicator": "bollinger_percent_b", "operator": "gt", "value": 0.8, "period": 20})

        # Volume
        for m in re.finditer(r"volume\s*(?:above|over|>)\s*(\d+(?:\.\d+)?)x", lower):
            entry_conditions.append({"indicator": "volume_ratio", "operator": "gt", "value": float(m.group(1)), "period": 20})

        # Default fallback condition if no known indicator found.
        if not entry_conditions:
            entry_conditions = [
                {"indicator": "rsi", "operator": "lt", "value": 35.0, "period": 14},
                {"indicator": "macd_histogram", "operator": "crosses_above", "value": 0.0, "period": None},
            ]
            entry_logic = "all"

        return {
            "strategy": {
                "name": "NL Parsed Strategy",
                "description": text,
                "symbol": symbol,
                "timeframe": timeframe,
                "entry_logic": entry_logic,
                "entry_conditions": entry_conditions,
                "exit": {
                    "stop_loss_pct": 2.0,
                    "take_profit_pct": 5.0,
                },
            }
        }

    def _normalize_strategy(self, parsed: dict[str, Any], symbol: str, timeframe: str) -> dict[str, Any]:
        strategy = parsed.get("strategy") or {}
        entry_conditions = strategy.get("entry_conditions")
        if not isinstance(entry_conditions, list):
            entry_conditions = []

        cleaned_conditions: list[dict[str, Any]] = []
        for cond in entry_conditions:
            if not isinstance(cond, dict):
                continue
            indicator = str(cond.get("indicator") or "").strip().lower()
            operator = str(cond.get("operator") or "").strip().lower()
            if not indicator or not operator:
                continue
            value = cond.get("value")
            period = cond.get("period")
            try:
                value = float(value) if value is not None else None
            except Exception:
                value = None
            try:
                period = int(period) if period is not None else None
            except Exception:
                period = None
            cleaned_conditions.append(
                {
                    "indicator": indicator,
                    "operator": operator,
                    "value": value,
                    "period": period,
                }
            )

        entry_logic = str(strategy.get("entry_logic") or "all").lower()
        if entry_logic not in {"all", "any"}:
            entry_logic = "all"

        exit_cfg = strategy.get("exit") or {}
        try:
            stop_loss_pct = float(exit_cfg.get("stop_loss_pct", DEFAULT_BACKTEST_PARAMS["stop_loss_pct"]))
        except Exception:
            stop_loss_pct = DEFAULT_BACKTEST_PARAMS["stop_loss_pct"]
        try:
            take_profit_pct = float(exit_cfg.get("take_profit_pct", DEFAULT_BACKTEST_PARAMS["take_profit_pct"]))
        except Exception:
            take_profit_pct = DEFAULT_BACKTEST_PARAMS["take_profit_pct"]

        normalized = {
            "strategy": {
                "name": str(strategy.get("name") or "NL Parsed Strategy"),
                "description": str(strategy.get("description") or ""),
                "symbol": str(strategy.get("symbol") or symbol),
                "timeframe": str(strategy.get("timeframe") or timeframe),
                "entry_logic": entry_logic,
                "entry_conditions": cleaned_conditions,
                "exit": {
                    "stop_loss_pct": max(0.1, min(20.0, stop_loss_pct)),
                    "take_profit_pct": max(0.1, min(50.0, take_profit_pct)),
                },
            },
            "backtest_payload": {
                "strategy_name": "nl_strategy",
                "symbol": str(strategy.get("symbol") or symbol),
                "timeframe": str(strategy.get("timeframe") or timeframe),
                "walk_forward": True,
                "parameters": {
                    **DEFAULT_BACKTEST_PARAMS,
                    "stop_loss_pct": max(0.1, min(20.0, stop_loss_pct)),
                    "take_profit_pct": max(0.1, min(50.0, take_profit_pct)),
                    "nl_strategy": {
                        "entry_logic": entry_logic,
                        "entry_conditions": cleaned_conditions,
                    },
                },
            },
        }
        return normalized

    def _extract_json_object(self, raw: str) -> dict[str, Any] | None:
        text = (raw or "").strip()
        if not text:
            return None

        try:
            candidate = json.loads(text)
            return candidate if isinstance(candidate, dict) else None
        except Exception as _exc:
            logger.debug("Silenced exception", exc_info=True)

        start = text.find("{")
        end = text.rfind("}")
        if start == -1 or end == -1 or end <= start:
            return None

        snippet = text[start : end + 1]
        try:
            candidate = json.loads(snippet)
            return candidate if isinstance(candidate, dict) else None
        except Exception as _exc:
            logger.debug("Silenced exception", exc_info=True)
            return None

    def _estimate_parse_confidence(self, parsed: dict[str, Any], *, parser_used: str) -> tuple[float, list[str]]:
        strategy = (parsed or {}).get("strategy") or {}
        conditions = strategy.get("entry_conditions") or []
        reasons: list[str] = []
        score = 0.35 if parser_used == "heuristic" else 0.55
        if isinstance(conditions, list) and len(conditions) >= 2:
            score += 0.2
            reasons.append("multiple_conditions")
        elif isinstance(conditions, list) and len(conditions) == 1:
            score += 0.1
            reasons.append("single_condition")
        else:
            reasons.append("no_conditions")
        exit_cfg = strategy.get("exit") or {}
        if isinstance(exit_cfg.get("stop_loss_pct"), (int, float)) and isinstance(exit_cfg.get("take_profit_pct"), (int, float)):
            score += 0.15
            reasons.append("exit_defined")
        if str(strategy.get("symbol") or "").strip():
            score += 0.05
        if str(strategy.get("timeframe") or "").strip():
            score += 0.05
        return round(max(0.0, min(1.0, score)), 4), reasons
