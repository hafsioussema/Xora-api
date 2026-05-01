import asyncio

# ── Chat priority gate ───────────────────────────────────────
# When chat is active, the scheduler defers heavy work.
_chat_idle = asyncio.Event()
_chat_idle.set()  # idle by default (scheduler may run)

def pause_scheduler() -> None:
    """Signal that a chat request is being processed — scheduler should wait."""
    _chat_idle.clear()

def resume_scheduler() -> None:
    """Signal that chat processing finished — scheduler may proceed."""
    _chat_idle.set()
