import asyncio
import logging
from typing import Coroutine, Set

logger = logging.getLogger(__name__)

# Maintain strong references to background tasks to prevent garbage collection
_background_tasks: Set[asyncio.Task] = set()

def safe_fire_and_forget(coro: Coroutine, name: str = "background_task") -> None:
    """
    Safely execute a coroutine in the background without waiting for it.
    Maintains a strong reference to the task to prevent garbage collection
    and logs any unhandled exceptions.
    """
    task = asyncio.create_task(coro, name=name)
    _background_tasks.add(task)

    def _on_completion(t: asyncio.Task) -> None:
        _background_tasks.discard(t)
        if not t.cancelled():
            exc = t.exception()
            if exc:
                logger.error(f"Background task '{name}' failed: {exc}", exc_info=exc)

    task.add_done_callback(_on_completion)
