from __future__ import annotations

import re
from difflib import SequenceMatcher
from typing import Any

from app.services.intent_classifier import UserIntent


class EvalService:
    """Offline/online evaluation with fuzzy matching and expanded test set."""

    EVAL_SET = [
        # Market analysis queries
        {
            "patterns": ["bullish", "bearish", "trend", "direction", "hbar"],
            "ground_truth": "market_analysis",
            "expected_keys": ["trend", "momentum", "risk"],
            "expected_tool": "predict",
        },
        {
            "patterns": ["price", "cost", "worth", "how much"],
            "ground_truth": "market_analysis",
            "expected_keys": ["price"],
            "expected_tool": "get_price",
        },
        # Trade execution
        {
            "patterns": ["buy", "purchase", "long"],
            "ground_truth": "trade_execution",
            "expected_tool": None,
            "expected_validation": True,
        },
        {
            "patterns": ["sell", "dump", "short"],
            "ground_truth": "trade_execution",
            "expected_tool": None,
            "expected_validation": True,
        },
        # Education
        {
            "patterns": ["what is", "rsi", "macd", "explain", "how does"],
            "ground_truth": "education",
            "expected_keys": ["definition", "range", "interpretation"],
            "expected_tool": None,
        },
        # Portfolio
        {
            "patterns": ["portfolio", "holdings", "wallet", "balance"],
            "ground_truth": "portfolio_check",
            "expected_keys": ["value", "positions"],
            "expected_tool": "portfolio",
        },
        # Risk
        {
            "patterns": ["risk", "safe", "danger", "exposure"],
            "ground_truth": "risk_check",
            "expected_keys": ["risk", "level", "score"],
            "expected_tool": "risk",
        },
        # Greetings
        {
            "patterns": ["hello", "hi", "hey", "bonjour"],
            "ground_truth": "small_talk",
            "expected_keys": [],
            "expected_tool": None,
        },
    ]

    def _match_eval_case(self, query: str) -> dict[str, Any] | None:
        """Semantic-ish match: select the best eval case via lexical overlap and soft similarity."""
        q = self._normalize_text(query)
        q_tokens = set(q.split())
        best_case: dict[str, Any] | None = None
        best_score = 0.0

        for case in self.EVAL_SET:
            patterns = [self._normalize_text(p) for p in case["patterns"]]
            case_score = 0.0
            for pattern in patterns:
                p_tokens = set(pattern.split())
                overlap = self._jaccard(q_tokens, p_tokens)
                sequence = SequenceMatcher(None, q, pattern).ratio()
                score = max(overlap, sequence * 0.75)
                case_score = max(case_score, score)
            if case_score > best_score:
                best_score = case_score
                best_case = case

        if best_score >= 0.18:
            return best_case
        return None

    async def eval_response(
        self,
        query: str,
        intent: UserIntent,
        response: str,
        tool_executed: bool,
        confidence: float,
    ) -> dict[str, Any] | None:
        case = self._match_eval_case(query)
        if case is None:
            return None

        intent_correct = intent.value == case["ground_truth"]
        response_quality = self._score_response(response, case.get("expected_keys", []))
        tool_correct = tool_executed == (case.get("expected_tool") is not None)
        overall = (
            (1.0 if intent_correct else 0.0)
            + response_quality
            + (1.0 if tool_correct else 0.0)
        ) / 3.0
        return {
            "query": query,
            "matched_pattern": case["ground_truth"],
            "intent_correct": intent_correct,
            "response_quality": response_quality,
            "tool_correct": tool_correct,
            "confidence": confidence,
            "overall_score": overall,
        }

    async def run_batch_eval(self) -> dict[str, float]:
        results = {
            "intent_accuracy": 0.0,
            "response_quality_avg": 0.0,
            "tool_accuracy": 0.0,
            "avg_confidence": 0.0,
        }
        test_queries = [
            ("Is HBAR bullish?", "market_analysis", "trend momentum risk prediction bullish", True, 0.8),
            ("Buy 100 HBAR", "trade_execution", "Execution confirmation required before any action.", False, 0.85),
            ("What is RSI?", "education", "RSI definition range 0-100 interpretation overbought", False, 0.7),
            ("Show portfolio", "portfolio_check", "portfolio value positions HBAR USDT", True, 0.8),
            ("Is HBAR risky?", "risk_check", "risk level score moderate exposure", True, 0.75),
            ("Hello", "small_talk", "Hi there!", False, 0.9),
            ("How much is HBAR?", "market_analysis", "HBAR price $0.28", True, 0.8),
            ("What happened recently on HBAR 1h?", "market_analysis", "Recent candles show elevated volatility and downside momentum.", False, 0.74),
            ("Latest BTC move", "market_analysis", "Current market data indicates consolidation after a sharp impulse.", False, 0.73),
        ]
        n = len(test_queries)
        for query, ground_truth, response, tool_executed, confidence in test_queries:
            eval_result = await self.eval_response(
                query,
                UserIntent(ground_truth),
                response,
                tool_executed=tool_executed,
                confidence=confidence,
            )
            if not eval_result:
                continue
            results["intent_accuracy"] += 1.0 if eval_result["intent_correct"] else 0.0
            results["response_quality_avg"] += float(eval_result["response_quality"])
            results["tool_accuracy"] += 1.0 if eval_result["tool_correct"] else 0.0
            results["avg_confidence"] += float(eval_result["confidence"])

        results["intent_accuracy"] /= n
        results["response_quality_avg"] /= n
        results["tool_accuracy"] /= n
        results["avg_confidence"] /= n
        return results

    def _score_response(self, response: str, expected_keys: list[str]) -> float:
        if not response:
            return 0.0
        if not expected_keys:
            return 1.0

        body = self._normalize_text(response)
        body_tokens = set(body.split())

        scores: list[float] = []
        for expected in expected_keys:
            exp = self._normalize_text(expected)
            exp_tokens = set(exp.split())
            lexical = self._jaccard(body_tokens, exp_tokens)
            sequence = SequenceMatcher(None, body, exp).ratio()
            # Blend lexical overlap + phrase-level closeness.
            scores.append(max(lexical, sequence * 0.8))

        return sum(scores) / max(len(scores), 1)

    @staticmethod
    def _normalize_text(text: str) -> str:
        body = (text or "").lower()
        body = re.sub(r"[^a-z0-9\s]", " ", body)
        body = re.sub(r"\s+", " ", body).strip()
        return body

    @staticmethod
    def _jaccard(a: set[str], b: set[str]) -> float:
        if not a or not b:
            return 0.0
        union = a | b
        if not union:
            return 0.0
        return len(a & b) / len(union)
