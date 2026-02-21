#!/usr/bin/env python3
"""
Diagnostic script to test app startup and identify blocking issues.
"""
import sys
import asyncio

print("[1/4] Testing imports...")
try:
    from app.config import settings
    print("  ✅ Config loaded")
except Exception as e:
    print(f"  ❌ Config failed: {e}")
    sys.exit(1)

print("[2/4] Testing database connection...")
try:
    from app.core.database import connect_to_mongo, get_database
    asyncio.run(connect_to_mongo())
    db = get_database()
    if db:
        print("  ✅ MongoDB connected")
    else:
        print("  ⚠️  MongoDB connection returned None (may be offline)")
except Exception as e:
    print(f"  ⚠️  MongoDB connection issue: {e}")

print("[3/4] Testing service imports...")
try:
    from app.services.chat_agent import ChatAgentService
    from app.services.orchestrators import PredictionOrchestrator
    print("  ✅ Services imported")
except Exception as e:
    print(f"  ❌ Service import failed: {e}")
    sys.exit(1)

print("[4/4] Testing FastAPI app creation...")
try:
    from app.main import app
    print("  ✅ FastAPI app created successfully!")
    print(f"\n🎉 All diagnostics passed! App is ready to run.")
except Exception as e:
    print(f"  ❌ App creation failed: {e}")
    import traceback
    traceback.print_exc()
    sys.exit(1)
