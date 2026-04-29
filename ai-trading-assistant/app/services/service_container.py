"""
Service container for singleton-style app services.
"""
from __future__ import annotations

import asyncio
from typing import Optional

from motor.motor_asyncio import AsyncIOMotorDatabase

from app.services.agent.orchestrator import ChatOrchestrator
from app.services.decision_engine import DecisionEngineService
from app.services.orchestrators import (
    PredictionOrchestrator,
    RiskOrchestrator,
    ExplanationOrchestrator,
    AlertOrchestrator,
)
from app.services.orchestrators_portfolio import PortfolioOrchestrator
from app.services.data_collector import DataCollectorService
from app.services.feature_engineering import FeatureEngineeringService


class ServiceContainer:
    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._initialized = False
        self._db: Optional[AsyncIOMotorDatabase] = None
        self._agent_service: Optional[ChatOrchestrator] = None
        self._decision_engine: Optional[DecisionEngineService] = None
        self._pred_orch: Optional[PredictionOrchestrator] = None
        self._risk_orch: Optional[RiskOrchestrator] = None
        self._expl_orch: Optional[ExplanationOrchestrator] = None
        self._alert_orch: Optional[AlertOrchestrator] = None
        self._data_collector: Optional[DataCollectorService] = None
        self._feature_eng: Optional[FeatureEngineeringService] = None
        self._portfolio_orch: Optional[PortfolioOrchestrator] = None

    async def initialize(self, db: AsyncIOMotorDatabase) -> None:
        if self._initialized and self._agent_service is not None:
            return
        async with self._lock:
            if self._initialized and self._agent_service is not None:
                return
            self._db = db
            self._agent_service = ChatOrchestrator(db)
            self._decision_engine = DecisionEngineService(db)
            self._pred_orch = PredictionOrchestrator(db)
            self._risk_orch = RiskOrchestrator(db)
            self._expl_orch = ExplanationOrchestrator(db)
            self._alert_orch = AlertOrchestrator(db)
            self._data_collector = DataCollectorService(db)
            self._feature_eng = FeatureEngineeringService(db)
            self._portfolio_orch = PortfolioOrchestrator(db)
            self._initialized = True

    def get_agent_service(self) -> ChatOrchestrator:
        if not self._initialized or self._agent_service is None:
            raise RuntimeError("ServiceContainer not initialized")
        return self._agent_service

    def get_decision_engine(self) -> DecisionEngineService:
        if not self._initialized or self._decision_engine is None:
            raise RuntimeError("ServiceContainer not initialized")
        return self._decision_engine

    def get_prediction_orchestrator(self) -> PredictionOrchestrator:
        if not self._initialized or self._pred_orch is None:
            raise RuntimeError("ServiceContainer not initialized")
        return self._pred_orch

    def get_risk_orchestrator(self) -> RiskOrchestrator:
        if not self._initialized or self._risk_orch is None:
            raise RuntimeError("ServiceContainer not initialized")
        return self._risk_orch

    def get_explanation_orchestrator(self) -> ExplanationOrchestrator:
        if not self._initialized or self._expl_orch is None:
            raise RuntimeError("ServiceContainer not initialized")
        return self._expl_orch

    def get_alert_orchestrator(self) -> AlertOrchestrator:
        if not self._initialized or self._alert_orch is None:
            raise RuntimeError("ServiceContainer not initialized")
        return self._alert_orch

    def get_data_collector(self) -> DataCollectorService:
        if not self._initialized or self._data_collector is None:
            raise RuntimeError("ServiceContainer not initialized")
        return self._data_collector

    def get_feature_engineering(self) -> FeatureEngineeringService:
        if not self._initialized or self._feature_eng is None:
            raise RuntimeError("ServiceContainer not initialized")
        return self._feature_eng

    def get_portfolio_orchestrator(self) -> PortfolioOrchestrator:
        if not self._initialized or self._portfolio_orch is None:
            raise RuntimeError("ServiceContainer not initialized")
        return self._portfolio_orch

    async def close_all(self) -> None:
        async with self._lock:
            if self._agent_service is not None:
                try:
                    await self._agent_service.close()
                except Exception as _exc:
                    pass  # nosec - intentionally swallowed
            self._agent_service = None
            self._decision_engine = None
            self._pred_orch = None
            self._risk_orch = None
            self._expl_orch = None
            self._alert_orch = None
            if self._data_collector is not None:
                try:
                    await self._data_collector.close()
                except Exception:
                    pass
            self._data_collector = None
            self._feature_eng = None
            self._portfolio_orch = None
            self._db = None
            self._initialized = False

    def is_initialized(self) -> bool:
        return self._initialized and self._agent_service is not None


service_container = ServiceContainer()


