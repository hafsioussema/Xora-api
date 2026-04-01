"""
WebSocket/Streaming Router - Exposes real-time data streams to clients.
Phase 3: WebSocket endpoints for live prices, balance notifications, and alerts.
"""
import logging
import asyncio
import json
from fastapi import APIRouter, WebSocket, WebSocketDisconnect, Depends
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.config import settings
from app.dependencies import get_authenticated_user_id, get_database, _validate_token_http
from app.services.decision_event_bus import get_decision_event_bus
from app.services.websocket_manager import get_ws_manager
from app.services.portfolio_change_detector import PortfolioChangeDetector
from app.services.realtime_orchestrator import get_realtime_orchestrator

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/v1/stream",
    tags=["streaming", "websocket"],
)

# Track active WebSocket connections with thread-safety locks
active_price_streams: set = set()
active_price_streams_by_symbol: dict[str, set[WebSocket]] = {}
active_balance_streams: set = set()
active_decision_streams_by_user: dict[str, set[WebSocket]] = {}

# Asyncio locks to protect concurrent modifications
_price_streams_lock = asyncio.Lock()
_price_streams_by_symbol_lock = asyncio.Lock()
_balance_streams_lock = asyncio.Lock()
_decision_streams_lock = asyncio.Lock()


def _extract_ws_token(websocket: WebSocket) -> str:
    token = websocket.query_params.get("token")
    if token:
        return token.strip()

    auth_header = websocket.headers.get("authorization", "")
    if auth_header.lower().startswith("bearer "):
        return auth_header[7:].strip()

    return websocket.headers.get("x-auth-token", "").strip()


async def _authenticate_websocket_user(websocket: WebSocket) -> str | None:
    if settings.auth_enabled:
        token = _extract_ws_token(websocket)
        if not token:
            return None
        try:
            return await _validate_token_http(token)
        except Exception:
            return None

    return (
        websocket.headers.get("x-user-id")
        or websocket.query_params.get("user_id")
        or "demo-user"
    ).strip()


# ─────────────────────────────────────────────────────────────
#  Price Streaming Endpoint
# ─────────────────────────────────────────────────────────────

@router.websocket("/ws/price/{symbol:path}")
async def websocket_price_stream(websocket: WebSocket, symbol: str, db: AsyncIOMotorDatabase = Depends(get_database)):
    """
    WebSocket endpoint for real-time price streaming.
    
    Client connection:
    ```javascript
    const ws = new WebSocket('ws://localhost:8001/api/v1/stream/ws/price/HBAR%2FUSDT');
    ws.onmessage = (event) => {
        const data = JSON.parse(event.data);
        console.log(`${data.symbol} @ ${data.last}`);
    };
    ```
    
    Data format:
    {
        "type": "price_update",
        "symbol": "HBAR/USDT",
        "timestamp": "2026-02-15T10:05:23.456Z",
        "last": 0.0815,
        "bid": 0.0814,
        "ask": 0.0816,
        "high": 0.0820,
        "low": 0.0800,
        "volume": 15000000,
        "change_pct": 2.5
    }
    """
    user_id = await _authenticate_websocket_user(websocket)
    if not user_id:
        await websocket.close(code=1008, reason="Unauthorized")
        return

    await websocket.accept()
    async with _price_streams_lock:
        active_price_streams.add(websocket)
    async with _price_streams_by_symbol_lock:
        if symbol not in active_price_streams_by_symbol:
            active_price_streams_by_symbol[symbol] = set()
        active_price_streams_by_symbol[symbol].add(websocket)
    
    logger.info(f"💻 WebSocket client connected: {symbol} user={user_id}")
    
    try:
        # Get WebSocket manager and start streaming
        ws_manager = await get_ws_manager()
        
        async def send_price_update(price_data: dict):
            """Send price update to WebSocket client."""
            try:
                message = {
                    'type': 'price_update',
                    **price_data
                }
                await websocket.send_json(message)
            except Exception as e:
                logger.error(f"❌ Failed to send price update: {e}")
        
        # Register callback for this client and start/reuse symbol stream.
        ws_manager.register_listener(symbol, send_price_update)
        await ws_manager.start_streaming(symbol)
        
        # Keep connection alive
        while True:
            # Check for client disconnect
            try:
                data = await asyncio.wait_for(websocket.receive_text(), timeout=60.0)
                # Client can send commands like {"action": "stop"}
                message = json.loads(data)
                
                if message.get('action') == 'stop':
                    logger.info(f"🛑 Client requested stop for {symbol}")
                    break
                elif message.get('action') == 'ping':
                    await websocket.send_json({'type': 'pong'})
            
            except asyncio.TimeoutError:
                # No data for 60 seconds, client might be dead
                # Send heartbeat
                try:
                    await websocket.send_json({'type': 'heartbeat'})
                except Exception:
                    break

    except WebSocketDisconnect:
        logger.info(f"🔌 WebSocket client disconnected: {symbol}")
    
    except Exception as exc:
        logger.error(f"❌ WebSocket error for {symbol}: {exc}", exc_info=True)
    
    finally:
        async with _price_streams_lock:
            active_price_streams.discard(websocket)
        async with _price_streams_by_symbol_lock:
            symbol_clients = active_price_streams_by_symbol.get(symbol)
            if symbol_clients and websocket in symbol_clients:
                symbol_clients.remove(websocket)
            if symbol_clients is not None and len(symbol_clients) == 0:
                active_price_streams_by_symbol.pop(symbol, None)
        
        # Unregister this client listener only; stop symbol stream only when no clients remain.
        ws_manager = await get_ws_manager()
        remaining_listeners = ws_manager.unregister_listener(symbol, send_price_update)
        remaining_clients = len(active_price_streams_by_symbol.get(symbol, set()))
        if remaining_listeners == 0 and remaining_clients == 0:
            await ws_manager.stop_streaming(symbol)
        
        try:
            await websocket.close()
        except Exception:
            pass


# ─────────────────────────────────────────────────────────────
#  Balance Change Notifications
# ─────────────────────────────────────────────────────────────

@router.websocket("/ws/balance")
async def websocket_balance_stream(websocket: WebSocket, db: AsyncIOMotorDatabase = Depends(get_database)):
    """
    WebSocket endpoint for real-time balance change notifications.
    
    Client connection:
    ```javascript
    const ws = new WebSocket('ws://localhost:8001/api/v1/stream/ws/balance');
    ws.onmessage = (event) => {
        const update = JSON.parse(event.data);
        console.log(`Balance changed: ${update.message}`);
    };
    ```
    
    Data format:
    {
        "type": "balance_update",
        "event_type": "deposit",  // or "withdrawal", "position_change"
        "severity": "high",
        "timestamp": "2026-02-15T10:05:23Z",
        "old_balance": 25000.00,
        "new_balance": 27500.00,
        "change_amount": 2500.00,
        "change_pct": 10.0,
        "message": "Deposit detected: +$2500 (10%)"
    }
    """
    user_id = await _authenticate_websocket_user(websocket)
    if not user_id:
        await websocket.close(code=1008, reason="Unauthorized")
        return

    await websocket.accept()
    async with _balance_streams_lock:
        active_balance_streams.add(websocket)
    
    logger.info(f"💻 Balance stream client connected: user={user_id}")
    
    try:
        if db is not None:
            # Initialize detector
            detector = PortfolioChangeDetector(db)
            
            async def send_balance_notification(event: dict):
                """Send balance change notification."""
                try:
                    message = {
                        'type': 'balance_update',
                        **event
                    }
                    # Broadcast to all connected balance stream clients
                    async with _balance_streams_lock:
                        clients_snapshot = list(active_balance_streams)
                    for client in clients_snapshot:
                        try:
                            await client.send_json(message)
                        except Exception:
                            pass
                except Exception as e:
                    logger.error(f"❌ Failed to send balance notification: {e}")
            
            detector.register_listener(send_balance_notification)
            
            # Monitor balance changes
            while True:
                try:
                    data = await asyncio.wait_for(websocket.receive_text(), timeout=30.0)
                    message = json.loads(data)
                    
                    if message.get('action') == 'check_now':
                        # Client requested immediate balance check
                        await detector.check_for_changes()
                        await websocket.send_json({'type': 'ack', 'message': 'Balance check requested'})
                    
                    elif message.get('action') == 'set_threshold':
                        threshold_name = message.get('threshold')
                        threshold_value = message.get('value')
                        detector.set_threshold(threshold_name, threshold_value)
                
                except asyncio.TimeoutError:
                    # Check for balance changes periodically
                    await detector.check_for_changes()
                    try:
                        await websocket.send_json({'type': 'heartbeat'})
                    except Exception:
                        break
        else:
            # No database connection, send error to client
            await websocket.send_json({'type': 'error', 'message': 'Database connection not available'})
            return

    except WebSocketDisconnect:
        logger.info("🔌 Balance stream client disconnected")
    
    except Exception as exc:
        logger.error(f"❌ Balance stream error: {exc}", exc_info=True)
    
    finally:
        async with _balance_streams_lock:
            active_balance_streams.discard(websocket)
        
        try:
            await websocket.close()
        except Exception:
            pass


# ─────────────────────────────────────────────────────────────
#  Status Endpoints
# ─────────────────────────────────────────────────────────────

@router.websocket("/ws/decisions")
async def websocket_decision_stream(websocket: WebSocket):
    """WebSocket endpoint for user-scoped real-time decision events."""
    user_id = await _authenticate_websocket_user(websocket)
    if not user_id:
        await websocket.close(code=1008, reason="Unauthorized")
        return

    await websocket.accept()

    async with _decision_streams_lock:
        if user_id not in active_decision_streams_by_user:
            active_decision_streams_by_user[user_id] = set()
        active_decision_streams_by_user[user_id].add(websocket)

    bus = get_decision_event_bus()

    async def send_event(event: dict):
        try:
            await websocket.send_json({"type": "decision_event", **event})
        except Exception:
            logger.debug("decision_event_send_failed", exc_info=True)

    await bus.subscribe(user_id, send_event)
    logger.info(f"💻 Decision stream client connected: user={user_id}")

    try:
        while True:
            try:
                raw = await asyncio.wait_for(websocket.receive_text(), timeout=45.0)
                message = json.loads(raw)
                action = message.get("action")
                if action == "ping":
                    await websocket.send_json({"type": "pong", "timestamp": asyncio.get_event_loop().time()})
                elif action == "stop":
                    break
            except asyncio.TimeoutError:
                await websocket.send_json({"type": "heartbeat"})
    except WebSocketDisconnect:
        logger.info(f"🔌 Decision stream client disconnected: user={user_id}")
    except Exception as exc:
        logger.error(f"❌ Decision stream error: {exc}", exc_info=True)
    finally:
        await bus.unsubscribe(user_id, send_event)
        async with _decision_streams_lock:
            clients = active_decision_streams_by_user.get(user_id)
            if clients and websocket in clients:
                clients.remove(websocket)
            if clients is not None and len(clients) == 0:
                active_decision_streams_by_user.pop(user_id, None)
        try:
            await websocket.close()
        except Exception:
            pass

@router.get("/status")
async def get_streaming_status(
    db: AsyncIOMotorDatabase = Depends(get_database),
    _auth_user_id: str = Depends(get_authenticated_user_id),
):
    """Get status of streaming connections and real-time orchestrator."""
    try:
        ws_manager = await get_ws_manager()
        rt_orch = await get_realtime_orchestrator(db)
        
        async with _price_streams_lock:
            price_count = len(active_price_streams)
        async with _balance_streams_lock:
            balance_count = len(active_balance_streams)
        async with _decision_streams_lock:
            decision_count = sum(len(clients) for clients in active_decision_streams_by_user.values())
        
        return {
            'status': 'running',
            'price_streams': price_count,
            'balance_streams': balance_count,
            'decision_streams': decision_count,
            'monitored_symbols': list(ws_manager.watchers.keys()),
            'latest_prices': ws_manager.get_all_prices(),
            'realtime_orchestrator': await rt_orch.get_status()
        }
    
    except Exception as exc:
        logger.error(f"❌ Failed to get status: {exc}")
        return {'status': 'error', 'message': str(exc)}


@router.post("/price/{symbol}/start")
async def start_price_monitoring(
    symbol: str,
    db: AsyncIOMotorDatabase = Depends(get_database),
    _auth_user_id: str = Depends(get_authenticated_user_id),
):
    """Manually start price monitoring for a symbol."""
    try:
        ws_manager = await get_ws_manager()
        rt_orch = await get_realtime_orchestrator(db)
        
        success = await rt_orch.start_monitoring(symbol)
        
        if success:
            return {
                'status': 'success',
                'message': f'Price monitoring started for {symbol}',
                'symbol': symbol
            }
        else:
            return {
                'status': 'error',
                'message': f'Failed to start monitoring {symbol}'
            }
    
    except Exception as exc:
        logger.error(f"❌ Failed to start monitoring: {exc}")
        return {'status': 'error', 'message': str(exc)}


@router.post("/price/{symbol}/stop")
async def stop_price_monitoring(
    symbol: str,
    db: AsyncIOMotorDatabase = Depends(get_database),
    _auth_user_id: str = Depends(get_authenticated_user_id),
):
    """Manually stop price monitoring for a symbol."""
    try:
        ws_manager = await get_ws_manager()
        
        success = await ws_manager.stop_streaming(symbol)
        
        if success:
            return {
                'status': 'success',
                'message': f'Price monitoring stopped for {symbol}',
                'symbol': symbol
            }
        else:
            return {
                'status': 'not_found',
                'message': f'Not monitoring {symbol}'
            }
    
    except Exception as exc:
        logger.error(f"❌ Failed to stop monitoring: {exc}")
        return {'status': 'error', 'message': str(exc)}


@router.get("/prices")
async def get_latest_prices(
    db: AsyncIOMotorDatabase = Depends(get_database),
    _auth_user_id: str = Depends(get_authenticated_user_id),
):
    """Get all latest prices from WebSocket streams."""
    try:
        ws_manager = await get_ws_manager()
        prices = ws_manager.get_all_prices()
        
        return {
            'status': 'success',
            'timestamp': asyncio.get_event_loop().time(),
            'prices': prices,
            'total_symbols': len(prices)
        }
    
    except Exception as exc:
        logger.error(f"❌ Failed to get prices: {exc}")
        return {'status': 'error', 'message': str(exc)}


@router.get("/price/{symbol}")
async def get_latest_price(symbol: str, db: AsyncIOMotorDatabase = Depends(get_database)):
    """Get latest price for a specific symbol."""
    try:
        ws_manager = await get_ws_manager()
        price = ws_manager.get_latest_price(symbol)
        
        if price:
            return {
                'status': 'success',
                **price
            }
        else:
            return {
                'status': 'not_found',
                'message': f'No price data for {symbol}',
                'symbol': symbol
            }
    
    except Exception as exc:
        logger.error(f"❌ Failed to get price: {exc}")
        return {'status': 'error', 'message': str(exc)}
