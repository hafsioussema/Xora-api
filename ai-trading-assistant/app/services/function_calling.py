from __future__ import annotations

import json
import re
from typing import Any

from app.config import settings


def _parse_supported_symbols() -> list[str]:
    raw = settings.trading_supported_symbols or ""
    symbols = [s.strip().upper() for s in raw.split(",") if s.strip()]
    if not symbols:
        return ["HBAR/USDT", "BTC/USDT", "ETH/USDT"]
    return list(dict.fromkeys(symbols))


SUPPORTED_SYMBOLS = _parse_supported_symbols()
SUPPORTED_TIMEFRAMES = ["1h", "4h", "1d"]


class ToolSchema:
    tools: dict[str, dict[str, Any]] = {
        "get_price": {
            "name": "get_price",
            "description": "Get current price for a supported symbol",
            "parameters": {
                "type": "object",
                "properties": {
                    "symbol": {"type": "string", "enum": SUPPORTED_SYMBOLS},
                },
                "required": ["symbol"],
            },
        },
        "buy": {
            "name": "buy",
            "description": "Buy cryptocurrency in sandbox",
            "parameters": {
                "type": "object",
                "properties": {
                    "symbol": {"type": "string", "enum": SUPPORTED_SYMBOLS},
                    "amount": {"type": "number", "minimum": 0.01, "maximum": 100000},
                    "limit_price": {"type": "number"},
                },
                "required": ["symbol", "amount"],
            },
        },
        "sell": {
            "name": "sell",
            "description": "Sell cryptocurrency in sandbox",
            "parameters": {
                "type": "object",
                "properties": {
                    "symbol": {"type": "string", "enum": SUPPORTED_SYMBOLS},
                    "amount": {"type": "number", "minimum": 0.01, "maximum": 100000},
                    "limit_price": {"type": "number"},
                },
                "required": ["symbol", "amount"],
            },
        },
        "portfolio": {
            "name": "portfolio",
            "description": "Show current sandbox holdings",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
        "predict": {
            "name": "predict",
            "description": "Run model prediction for symbol/timeframe",
            "parameters": {
                "type": "object",
                "properties": {
                    "symbol": {"type": "string", "enum": SUPPORTED_SYMBOLS},
                    "timeframe": {"type": "string", "enum": SUPPORTED_TIMEFRAMES},
                },
                "required": ["symbol", "timeframe"],
            },
        },
        "risk": {
            "name": "risk",
            "description": "Evaluate portfolio/trade risk",
            "parameters": {
                "type": "object",
                "properties": {
                    "symbol": {"type": "string", "enum": SUPPORTED_SYMBOLS},
                    "timeframe": {"type": "string", "enum": SUPPORTED_TIMEFRAMES},
                },
                "required": ["symbol", "timeframe"],
            },
        },
        "explain": {
            "name": "explain",
            "description": "Generate market explanation",
            "parameters": {
                "type": "object",
                "properties": {
                    "symbol": {"type": "string", "enum": SUPPORTED_SYMBOLS},
                    "timeframe": {"type": "string", "enum": SUPPORTED_TIMEFRAMES},
                },
                "required": ["symbol", "timeframe"],
            },
        },
        "build_strategy": {
            "name": "build_strategy",
            "description": "Parse a natural language trading strategy and save it to the database.",
            "parameters": {
                "type": "object",
                "properties": {
                    "strategy_text": {"type": "string"},
                    "symbol": {"type": "string", "enum": SUPPORTED_SYMBOLS},
                    "timeframe": {"type": "string", "enum": SUPPORTED_TIMEFRAMES},
                },
                "required": ["strategy_text"],
            },
        },
    }

    @staticmethod
    def get_schema_str() -> str:
        return json.dumps(ToolSchema.tools, indent=2)

    @staticmethod
    def get_schema_str_for_tools(tool_names: list[str]) -> str:
        filtered = {k: v for k, v in ToolSchema.tools.items() if k in set(tool_names)}
        return json.dumps(filtered, indent=2)


class FunctionCallingService:
    def __init__(self):
        self.schema = ToolSchema()

    async def parse_and_validate(self, llm_output: str) -> tuple[str, dict[str, Any]]:
        tool_json = self._extract_json(llm_output)
        try:
            tool_call = json.loads(tool_json)
        except json.JSONDecodeError:
            tool_call = self._repair_json(tool_json)

        tool_name = tool_call.get("tool")
        args = tool_call.get("args", {})
        if not isinstance(tool_name, str):
            raise ValueError("Missing tool name")
        if not isinstance(args, dict):
            raise ValueError("Tool args must be object")
        if tool_name not in self.schema.tools:
            raise ValueError(f"Unknown tool: {tool_name}")

        schema = self.schema.tools[tool_name]["parameters"]
        self._validate_args(args, schema)
        return tool_name, args

    async def parse_validate_allowlisted(
        self,
        llm_output: str,
        *,
        allowed_tools: list[str] | None = None,
    ) -> tuple[str, dict[str, Any]]:
        tool_name, args = await self.parse_and_validate(llm_output)
        if allowed_tools is not None and tool_name not in set(allowed_tools):
            raise ValueError(f"Tool '{tool_name}' is not in allowlist")
        return tool_name, args

    def _extract_json(self, text: str) -> str:
        if not text:
            raise ValueError("Empty tool output")
        stripped = text.strip()
        if stripped.startswith("TOOL:"):
            stripped = stripped[5:].strip()
        if stripped.startswith("{"):
            return stripped
        # Try to locate first JSON object.
        match = re.search(r"\{.*\}", stripped, flags=re.DOTALL)
        if match:
            return match.group(0)
        raise ValueError("No JSON object found in LLM output")

    def _repair_json(self, malformed: str) -> dict[str, Any]:
        repaired = malformed.replace("'", '"')
        try:
            return json.loads(repaired)
        except Exception:
            fixed_keys = re.sub(r"(\w+)\s*:", r'"\1":', repaired)
            return json.loads(fixed_keys)

    def _validate_args(self, args: dict[str, Any], schema: dict[str, Any]) -> None:
        required = schema.get("required", [])
        properties = schema.get("properties", {})

        for key in required:
            if key not in args:
                raise ValueError(f"Missing required argument: {key}")

        for key, value in args.items():
            if key not in properties:
                raise ValueError(f"Unknown argument: {key}")
            prop = properties[key]
            expected_type = prop.get("type")
            if expected_type == "string" and not isinstance(value, str):
                raise ValueError(f"{key} must be string")
            if expected_type == "number":
                if not isinstance(value, (int, float)):
                    raise ValueError(f"{key} must be number")
                minimum = prop.get("minimum")
                maximum = prop.get("maximum")
                if minimum is not None and value < minimum:
                    raise ValueError(f"{key} must be >= {minimum}")
                if maximum is not None and value > maximum:
                    raise ValueError(f"{key} must be <= {maximum}")
            enum_values = prop.get("enum")
            if enum_values and value not in enum_values:
                raise ValueError(f"{key} must be one of {enum_values}")
