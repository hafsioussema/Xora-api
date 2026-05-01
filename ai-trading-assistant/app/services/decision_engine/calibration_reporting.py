from datetime import datetime, timezone, timedelta
from app.models.decisions import (
    ConfidenceCalibrationBin,
    ConfidenceCalibrationReport,
    ConfidenceDriftMonitor,
    SignalQualityReport,
    SignalQualityBucket,
)


class DecisionCalibrationReportingMixin:
    """Handles performance metrics and drift monitoring."""

    async def list_history(
        self,
        user_id: str,
        limit: int = 50,
        symbol: str | None = None,
        timeframe: str | None = None,
        cursor: str | None = None,
    ) -> dict:
        return await self.history_repo.get_latest_for_user(
            user_id=user_id,
            limit=limit,
            symbol=symbol,
            timeframe=timeframe,
            cursor=cursor,
        )

    async def get_what_worked_failed_dashboard(
        self,
        user_id: str,
        days: int = 30,
        symbol: str | None = None,
        timeframe: str | None = None,
        limit: int = 15,
    ) -> dict:
        now = datetime.now(timezone.utc)
        since = now - timedelta(days=max(1, int(days)))
        query: dict = {
            "user_id": user_id,
            "created_at": {"$gte": since},
            "outcome": {"$in": ["profit", "loss", "neutral"]},
        }
        if symbol:
            query["recommendation.symbol"] = symbol
        if timeframe:
            query["recommendation.timeframe"] = timeframe

        rows = await self.history_repo.find_many(query, sort=[("created_at", -1)], limit=1500)
        total_closed = len(rows)
        wins = sum(1 for row in rows if str(row.get("outcome") or "") == "profit")
        losses = sum(1 for row in rows if str(row.get("outcome") or "") == "loss")
        neutral = total_closed - wins - losses

        pattern_stats: dict[str, dict] = {}
        for row in rows:
            rec = row.get("recommendation") or {}
            outcome = str(row.get("outcome") or "pending")
            confidence = float(rec.get("confidence", 0.0) or 0.0)
            signal_id = str(rec.get("signal_id") or "")
            for reason in (rec.get("reasons") or []):
                pattern = str(reason).strip()
                if not pattern:
                    continue
                bucket = pattern_stats.setdefault(
                    pattern,
                    {
                        "pattern": pattern,
                        "occurrences": 0,
                        "wins": 0,
                        "losses": 0,
                        "neutral": 0,
                        "avg_confidence": 0.0,
                        "example_decision_ids": [],
                    },
                )
                bucket["occurrences"] += 1
                bucket["avg_confidence"] += confidence
                if outcome == "profit":
                    bucket["wins"] += 1
                elif outcome == "loss":
                    bucket["losses"] += 1
                else:
                    bucket["neutral"] += 1
                if signal_id and len(bucket["example_decision_ids"]) < 3:
                    bucket["example_decision_ids"].append(signal_id)

        patterns: list[dict] = []
        for bucket in pattern_stats.values():
            closed = int(bucket["wins"] + bucket["losses"] + bucket["neutral"])
            avg_conf = (bucket["avg_confidence"] / bucket["occurrences"]) if bucket["occurrences"] > 0 else 0.0
            patterns.append(
                {
                    "pattern": bucket["pattern"],
                    "occurrences": int(bucket["occurrences"]),
                    "wins": int(bucket["wins"]),
                    "losses": int(bucket["losses"]),
                    "neutral": int(bucket["neutral"]),
                    "win_rate_closed": round((bucket["wins"] / closed), 4) if closed > 0 else 0.0,
                    "avg_confidence": round(avg_conf, 4),
                    "example_decision_ids": bucket["example_decision_ids"],
                }
            )

        worked = sorted(
            [p for p in patterns if p["occurrences"] >= 2],
            key=lambda p: (p["win_rate_closed"], p["occurrences"]),
            reverse=True,
        )[: max(1, int(limit))]
        failed = sorted(
            [p for p in patterns if p["occurrences"] >= 2],
            key=lambda p: (p["win_rate_closed"], -p["occurrences"]),
        )[: max(1, int(limit))]

        return {
            "status": "ok",
            "period": {
                "days": max(1, int(days)),
                "from": since,
                "to": now,
            },
            "summary": {
                "total_closed_signals": total_closed,
                "wins": wins,
                "losses": losses,
                "neutral": neutral,
                "win_rate_closed": round((wins / total_closed), 4) if total_closed > 0 else 0.0,
            },
            "worked_patterns": worked,
            "failed_patterns": failed,
        }

    async def get_signal_quality_report(
        self,
        user_id: str,
        symbol: str | None = None,
        timeframe: str | None = None,
    ) -> dict:
        rows = await self.history_repo.get_signal_quality_report(
            user_id=user_id,
            symbol=symbol,
            timeframe=timeframe,
        )

        buckets: list[SignalQualityBucket] = []
        total_signals = 0
        total_closed = 0
        total_wins = 0
        total_losses = 0
        total_neutral = 0

        for row in rows:
            closed = int(row.get("closed", 0) or 0)
            wins = int(row.get("wins", 0) or 0)
            losses = int(row.get("losses", 0) or 0)
            neutral = int(row.get("neutral", 0) or 0)

            bucket = SignalQualityBucket(
                signal_type=str(row.get("_id") or "wait"),
                total=int(row.get("total", 0) or 0),
                closed=closed,
                pending=int(row.get("pending", 0) or 0),
                wins=wins,
                losses=losses,
                neutral=neutral,
                win_rate_closed=round((wins / closed), 4) if closed > 0 else 0.0,
                avg_confidence=round(float(row.get("avg_confidence", 0.0) or 0.0), 4),
                avg_position_size_pct=round(float(row.get("avg_position_size_pct", 0.0) or 0.0), 4),
            )
            buckets.append(bucket)

            total_signals += bucket.total
            total_closed += bucket.closed
            total_wins += bucket.wins
            total_losses += bucket.losses
            total_neutral += bucket.neutral

        report = SignalQualityReport(
            total_signals=total_signals,
            closed_signals=total_closed,
            wins=total_wins,
            losses=total_losses,
            neutral=total_neutral,
            win_rate_closed=round((total_wins / total_closed), 4) if total_closed > 0 else 0.0,
            buckets=buckets,
        )

        return {
            "status": "ok",
            "report": report.model_dump(mode="json"),
        }

    def _build_calibration_report_from_rows(self, rows: list[dict], bins: int) -> ConfidenceCalibrationReport:
        bins = max(self.config.calibration_bins_min, min(int(bins), self.config.calibration_bins_max))
        bucket_rows: list[list[dict]] = [[] for _ in range(bins)]

        total_closed = 0
        total_conf = 0.0
        total_wins = 0

        for row in rows:
            outcome = str(row.get("outcome") or "pending")
            if outcome not in {"profit", "loss", "neutral"}:
                continue
            rec = row.get("recommendation") or {}
            conf = float(rec.get("confidence", 0.0) or 0.0)
            conf = max(0.0, min(conf, 1.0))
            idx = min(int(conf * bins), bins - 1)
            bucket_rows[idx].append(row)

            total_closed += 1
            total_conf += conf
            if outcome == "profit":
                total_wins += 1

        ece = 0.0
        calibration_bins: list[ConfidenceCalibrationBin] = []
        for idx, bucket in enumerate(bucket_rows):
            low = idx / bins
            high = (idx + 1) / bins
            closed = len(bucket)
            if closed == 0:
                calibration_bins.append(
                    ConfidenceCalibrationBin(
                        confidence_range=f"{low:.2f}-{high:.2f}",
                        closed=0,
                        wins=0,
                        observed_win_rate=0.0,
                        avg_confidence=0.0,
                        calibration_gap=0.0,
                    )
                )
                continue

            wins = 0
            conf_sum = 0.0
            for row in bucket:
                outcome = str(row.get("outcome") or "pending")
                rec = row.get("recommendation") or {}
                conf = float(rec.get("confidence", 0.0) or 0.0)
                conf_sum += conf
                if outcome == "profit":
                    wins += 1

            observed_wr = wins / closed
            avg_conf = conf_sum / closed
            gap = abs(avg_conf - observed_wr)
            ece += gap * (closed / total_closed) if total_closed > 0 else 0.0
            calibration_bins.append(
                ConfidenceCalibrationBin(
                    confidence_range=f"{low:.2f}-{high:.2f}",
                    closed=closed,
                    wins=wins,
                    observed_win_rate=round(observed_wr, 4),
                    avg_confidence=round(avg_conf, 4),
                    calibration_gap=round(gap, 4),
                )
            )

        return ConfidenceCalibrationReport(
            total_closed_signals=total_closed,
            bins=calibration_bins,
            avg_confidence=round((total_conf / total_closed), 4) if total_closed > 0 else 0.0,
            observed_win_rate=round((total_wins / total_closed), 4) if total_closed > 0 else 0.0,
            expected_calibration_error=round(ece, 4),
        )

    async def get_confidence_calibration_report(
        self,
        user_id: str,
        days: int = 30,
        symbol: str | None = None,
        timeframe: str | None = None,
        bins: int = 10,
    ) -> dict:
        now = datetime.now(timezone.utc)
        since = now - timedelta(days=max(1, int(days)))
        query: dict = {
            "user_id": user_id,
            "created_at": {"$gte": since},
            "outcome": {"$in": ["profit", "loss", "neutral"]},
        }
        if symbol:
            query["recommendation.symbol"] = symbol
        if timeframe:
            query["recommendation.timeframe"] = timeframe

        bins = max(self.config.calibration_bins_min, min(int(bins), self.config.calibration_bins_max))
        rows = await self.history_repo.find_many(query, sort=[("created_at", -1)], limit=2000)
        report = self._build_calibration_report_from_rows(rows, bins)
        return {
            "status": "ok",
            "period": {
                "days": max(1, int(days)),
                "from": since,
                "to": now,
            },
            "report": report.model_dump(mode="json"),
        }

    async def get_confidence_drift_monitor(
        self,
        user_id: str,
        days: int = 60,
        symbol: str | None = None,
        timeframe: str | None = None,
        bins: int = 10,
    ) -> dict:
        total_days = max(self.config.drift_min_total_days, int(days))
        now = datetime.now(timezone.utc)
        split_days = max(self.config.drift_min_split_days, total_days // 2)
        bins = max(self.config.calibration_bins_min, min(int(bins), self.config.calibration_bins_max))

        baseline_from = now - timedelta(days=total_days)
        baseline_to = now - timedelta(days=split_days)
        recent_from = baseline_to

        common_query: dict = {
            "user_id": user_id,
            "outcome": {"$in": ["profit", "loss", "neutral"]},
        }
        if symbol:
            common_query["recommendation.symbol"] = symbol
        if timeframe:
            common_query["recommendation.timeframe"] = timeframe

        baseline_query = {
            **common_query,
            "created_at": {"$gte": baseline_from, "$lt": baseline_to},
        }
        recent_query = {
            **common_query,
            "created_at": {"$gte": recent_from, "$lte": now},
        }

        baseline_rows = await self.history_repo.find_many(baseline_query, sort=[("created_at", -1)], limit=2500)
        recent_rows = await self.history_repo.find_many(recent_query, sort=[("created_at", -1)], limit=2500)

        baseline_report = self._build_calibration_report_from_rows(baseline_rows, bins)
        recent_report = self._build_calibration_report_from_rows(recent_rows, bins)

        confidence_shift = round(recent_report.avg_confidence - baseline_report.avg_confidence, 4)
        win_rate_shift = round(recent_report.observed_win_rate - baseline_report.observed_win_rate, 4)
        ece_shift = round(recent_report.expected_calibration_error - baseline_report.expected_calibration_error, 4)

        drift_detected = (
            abs(confidence_shift) >= self.config.drift_confidence_shift_threshold
            or abs(win_rate_shift) >= self.config.drift_win_rate_shift_threshold
            or abs(ece_shift) >= self.config.drift_ece_shift_threshold
        )

        monitor = ConfidenceDriftMonitor(
            baseline_window_days=total_days - split_days,
            recent_window_days=split_days,
            baseline_avg_confidence=baseline_report.avg_confidence,
            recent_avg_confidence=recent_report.avg_confidence,
            baseline_win_rate=baseline_report.observed_win_rate,
            recent_win_rate=recent_report.observed_win_rate,
            baseline_ece=baseline_report.expected_calibration_error,
            recent_ece=recent_report.expected_calibration_error,
            confidence_shift=confidence_shift,
            win_rate_shift=win_rate_shift,
            ece_shift=ece_shift,
            drift_detected=drift_detected,
        )

        return {
            "status": "ok",
            "monitor": monitor.model_dump(mode="json"),
            "baseline_report": baseline_report.model_dump(mode="json"),
            "recent_report": recent_report.model_dump(mode="json"),
        }
