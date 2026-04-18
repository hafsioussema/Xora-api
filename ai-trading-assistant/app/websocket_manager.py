# ai-trading-assistant/app/websocket_manager.py
"""
WebSocket Manager for Real-time Market Data Streaming
Handles subscriptions, broadcast updates, and connection management
"""

import asyncio
import json
import structlog
from typing import Dict, Set, Optional
from dataclasses import dataclass
from fastapi import WebSocket

logger = structlog.get_logger(__name__)

@dataclass
class MarketSubscription:
    """Track a client's market data subscriptions"""
    symbol: str
    timeframe: str
    
    def key(self) -> str:
        return f"{self.symbol}:{self.timeframe}"


class WebSocketManager:
    """Manage WebSocket connections and broadcast market data updates"""
    
    def __init__(self):
        self.active_connections: Dict[str, Set[WebSocket]] = {}
        self.client_subscriptions: Dict[WebSocket, Set[MarketSubscription]] = {}
        self.broadcast_cache: Dict[str, dict] = {}
        
    async def connect(self, websocket: WebSocket, client_id: str):
        """Accept WebSocket connection"""
        await websocket.accept()
        self.client_subscriptions[websocket] = set()
        logger.info(f"[WS] Client {client_id} connected")
        
    def disconnect(self, websocket: WebSocket, client_id: str):
        """Handle client disconnect"""
        if websocket in self.client_subscriptions:
            del self.client_subscriptions[websocket]
        logger.info(f"[WS] Client {client_id} disconnected")
        
    def subscribe(self, websocket: WebSocket, symbol: str, timeframe: str):
        """Subscribe client to market updates"""
        sub = MarketSubscription(symbol=symbol, timeframe=timeframe)
        self.client_subscriptions[websocket].add(sub)
        
        key = sub.key()
        if key not in self.active_connections:
            self.active_connections[key] = set()
        self.active_connections[key].add(websocket)
        
        logger.info(f"[WS] Subscription: {key}")
        
    def unsubscribe(self, websocket: WebSocket, symbol: str, timeframe: str):
        """Unsubscribe client from market updates"""
        key = f"{symbol}:{timeframe}"
        if key in self.active_connections:
            self.active_connections[key].discard(websocket)
            
    async def broadcast_candle_update(self, symbol: str, timeframe: str, candle: dict):
        """Broadcast candle update to all subscribed clients"""
        key = f"{symbol}:{timeframe}"
        
        if key not in self.active_connections:
            return
            
        message = json.dumps({
            'type': 'candle_update',
            'symbol': symbol,
            'timeframe': timeframe,
            'timestamp': candle.get('timestamp'),
            'open': candle.get('open'),
            'high': candle.get('high'),
            'low': candle.get('low'),
            'close': candle.get('close'),
            'volume': candle.get('volume'),
        })
        
        # Cache for late-joiners (last 10 minutes of data)
        self.broadcast_cache[key] = json.loads(message)
        
        # Send to all subscribed clients
        disconnected = set()
        for ws in self.active_connections[key]:
            try:
                await ws.send_text(message)
            except (Exception, ValueError, TypeError, KeyError) as e:
                logger.error(f"[WS] Failed to send to client: {e}")
                disconnected.add(ws)
                
        # Clean up disconnected clients
        for ws in disconnected:
            self.active_connections[key].discard(ws)
            
    async def send_heartbeat(self, websocket: WebSocket):
        """Send heartbeat to keep connection alive"""
        try:
            await websocket.send_json({'type': 'heartbeat'})
        except (Exception, ValueError, TypeError, KeyError) as e:
            logger.error(f"[WS] Heartbeat failed: {e}")
            
    async def send_error(self, websocket: WebSocket, error_msg: str):
        """Send error message to client"""
        try:
            await websocket.send_json({
                'type': 'error',
                'message': error_msg
            })
        except (Exception, ValueError, TypeError, KeyError) as e:
            logger.error(f"[WS] Error send failed: {e}")


# Global manager instance
manager = WebSocketManager()
