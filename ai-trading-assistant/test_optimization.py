"""Quick verification that all modified modules import correctly."""
import sys

print("=" * 60)
print("IMPORT VERIFICATION")
print("=" * 60)

errors = []

# 1. DeterministicResponder
try:
    from app.services.deterministic_responder import DeterministicResponder
    dr = DeterministicResponder()
    print("[OK] deterministic_responder imports")
except Exception as e:
    errors.append(f"deterministic_responder: {e}")
    print(f"[FAIL] deterministic_responder: {e}")

# 2. OllamaHandler params
try:
    from app.services.ollama_handler import OllamaHandler
    oh = OllamaHandler("http://localhost:11434", "qwen2.5:3b")
    assert oh.num_predict == 256, f"num_predict={oh.num_predict}, expected 256"
    assert oh.num_ctx == 4096, f"num_ctx={oh.num_ctx}, expected 4096"
    print(f"[OK] ollama_handler: num_predict={oh.num_predict}, num_ctx={oh.num_ctx}")
except Exception as e:
    errors.append(f"ollama_handler: {e}")
    print(f"[FAIL] ollama_handler: {e}")

# 3. ChatAgentService (import only, no DB needed)
try:
    from app.services.chat_agent import ChatAgentService, IMPROVED_SYSTEM
    assert len(IMPROVED_SYSTEM) < 350, f"System prompt too long: {len(IMPROVED_SYSTEM)} chars"
    print(f"[OK] chat_agent: system prompt = {len(IMPROVED_SYSTEM)} chars")
except Exception as e:
    errors.append(f"chat_agent: {e}")
    print(f"[FAIL] chat_agent: {e}")

# 4. DeterministicResponder logic
try:
    from app.services.intent_classifier import UserIntent
    from app.services.deterministic_responder import DeterministicResponder
    dr = DeterministicResponder()

    # Test greeting detection
    assert dr.can_handle(UserIntent.SMALL_TALK, "hello") == True
    assert dr.can_handle(UserIntent.SMALL_TALK, "what is RSI") == False
    assert dr.can_handle(UserIntent.TRADE_EXECUTION, "buy 100 HBAR") == True
    assert dr.can_handle(UserIntent.PORTFOLIO_CHECK, "show portfolio") == True
    assert dr.can_handle(UserIntent.RISK_CHECK, "risk check") == True
    assert dr.can_handle(UserIntent.EDUCATION, "what is RSI") == False
    assert dr.can_handle(UserIntent.MARKET_ANALYSIS, "is HBAR bullish") == False

    # Test tool resolution
    name, args = dr.resolve_tool(UserIntent.TRADE_EXECUTION, "buy 100 HBAR")
    assert name == "buy", f"Expected buy, got {name}"
    assert args.get("amount") == 100.0, f"Expected 100.0, got {args.get('amount')}"

    name, args = dr.resolve_tool(UserIntent.PORTFOLIO_CHECK, "show portfolio")
    assert name == "portfolio", f"Expected portfolio, got {name}"

    name, args = dr.resolve_tool(UserIntent.RISK_CHECK, "check risk on HBAR")
    assert name == "risk", f"Expected risk, got {name}"

    # Test greeting format
    result = dr.format_greeting()
    assert result["engine"] == "deterministic"
    assert result["confidence"] == 0.95

    print("[OK] deterministic_responder: all logic tests passed")
except Exception as e:
    errors.append(f"deterministic_responder logic: {e}")
    print(f"[FAIL] deterministic_responder logic: {e}")

# 5. Config check
try:
    from app.config import settings
    print(f"[OK] config: model={settings.ollama_model}")
except Exception as e:
    errors.append(f"config: {e}")
    print(f"[FAIL] config: {e}")

# 6. Chat router (follow-ups)
try:
    from app.routers.chat import _generate_follow_ups
    print("[OK] chat router: _generate_follow_ups imported")
except Exception as e:
    errors.append(f"chat router: {e}")
    print(f"[FAIL] chat router: {e}")

print()
print("=" * 60)
if errors:
    print(f"FAILED: {len(errors)} error(s)")
    for e in errors:
        print(f"  - {e}")
    sys.exit(1)
else:
    print("ALL CHECKS PASSED")
    sys.exit(0)
