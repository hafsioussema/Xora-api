from __future__ import annotations

from typing import Any


def build_error_detail(code: str, message: str, details: dict[str, Any] | None = None) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "code": code,
        "message": message,
    }
    if details:
        payload["details"] = details
    return payload


def normalize_http_detail(detail: Any, *, fallback_code: str = "HTTP_ERROR") -> dict[str, Any]:
    if isinstance(detail, dict):
        code = detail.get("code") if isinstance(detail.get("code"), str) else fallback_code
        message = detail.get("message")
        if not isinstance(message, str) or not message.strip():
            message = detail.get("detail") if isinstance(detail.get("detail"), str) else "Request failed"
        normalized = {"code": code, "message": message}
        if "details" in detail and isinstance(detail["details"], dict):
            normalized["details"] = detail["details"]
        return normalized

    if isinstance(detail, str):
        return {"code": fallback_code, "message": detail}

    return {"code": fallback_code, "message": "Request failed"}
