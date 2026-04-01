"""
Config package exposing the global `settings` singleton.
Using __getattr__ to maintain precise backward compatibility when importing `settings` directly.
"""
from app.config.settings import settings

__all__ = ["settings"]
