import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())

from app.core.database import get_database, connect_to_mongo, close_mongo_connection
from app.services.sandbox import SandboxService
from app.services.chat_agent import ChatAgentService

async def test_services():
    print("1. Connecting to DB...")
    await connect_to_mongo()
    db = get_database()
    if db is None:
        print("❌ DB Connection Failed")
        return

    print("2. Initializing SandboxService...")
    try:
        sandbox = SandboxService(db)
        print("✅ SandboxService Initialized")
    except Exception as e:
        print(f"❌ SandboxService Init Failed: {e}")
        return

    print("3. Testing Sandbox Portfolio Fetch...")
    try:
        portfolio = await sandbox.get_portfolio("debugger")
        print(f"✅ Portfolio Fetched: {portfolio['usdt_balance']}")
    except Exception as e:
        print(f"❌ Sandbox Portfolio Fetch Failed: {e}")

    print("4. Initializing ChatAgentService...")
    try:
        agent = ChatAgentService(db)
        print("✅ ChatAgentService Initialized")
    except Exception as e:
        print(f"❌ ChatAgentService Init Failed: {e}")
        return

    print("5. Testing Chat Agent Processing...")
    try:
        # Mock request
        response = await agent.process_message("What is the price of HBAR?", [], "debugger")
        print(f"✅ Chat Agent Response: {response.get('response')[:50]}...")
    except Exception as e:
        print(f"❌ Chat Agent Process Failed: {e}")

    await close_mongo_connection()

if __name__ == "__main__":
    asyncio.run(test_services())
