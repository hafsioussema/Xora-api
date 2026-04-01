"""
WebSocket Manager - Handles Binance WebSocket connections for real-time data.
Phase 3: Real-time streaming with < 100ms latency.
"""
import logging
import asyncio
import json
from typing import Dict, Callable, Optional, Set
from datetime import datetime, timezone
import ccxt.pro as ccxt_pro

from app.config import settings

logger = logging.getLogger(__name__)


class BinanceWebSocketManager:
    """
    Manages Binance WebSocket connections for real-time feeds.
    Handles multiple simultaneous streams with automatic reconnection.
    """

    def __init__(self):
        self.exchange: Optional[ccxt_pro.binance] = None
        self.watchers: Dict[str, asyncio.Task] = {}  # symbol → watch task
        self.listeners: Dict[str, Set[Callable]] = {}  # symbol → listener callbacks
        self.latest_prices: Dict[str, dict] = {}  # symbol → latest price data
        self.reconnect_attempts = 0
        self.max_reconnect_attempts = 5
        self.reconnect_delay = 5  # seconds

    async def initialize(self) -> bool:
        """
        Initialize Binance exchange connection.
        Uses API credentials if available for faster/reliable connections.
        When credentials are absent, uses public-only mode (no private SAPI calls).
        """
        try:
            exchange_config: dict = {
                'enableRateLimit': True,
                'options': {
                    'defaultType': 'spot',
                },
            }

            # Only attach credentials when both key AND secret are provided.
            # Passing empty strings causes ccxt to attempt authenticated
            # private endpoints (e.g. /sapi/v1/capital/config/getall) which
            # fail and flood the event-loop.
            api_key = (settings.binance_api_key or '').strip()
            api_secret = (settings.binance_api_secret or '').strip()
            if api_key and api_secret:
                exchange_config['apiKey'] = api_key
                exchange_config['secret'] = api_secret
                logger.info("🔑 Binance credentials configured")
            else:
                logger.warning("⚠️  No Binance API credentials – using public endpoints only")

            self.exchange = ccxt_pro.binance(exchange_config)
            logger.info("✅ Binance WebSocket initialized via ccxt.pro")
            return True

        except Exception as exc:
            logger.error(f"❌ Failed to initialize WebSocket: {exc}")
            return False

    async def watch_price(self, symbol: str) -> Optional[dict]:
        """
        Watch a trading pair for real-time price updates.
        
        Returns price update:
        {
            'symbol': 'HBAR/USDT',
            'timestamp': '2026-02-15T10:05:23.456Z',
            'last': 0.0815,
            'bid': 0.0814,
            'ask': 0.0816,
            'high': 0.0820,
            'low': 0.0800,
            'volume': 15000000
        }
        """
        if not self.exchange:
            logger.warning(f"⚠️  WebSocket not initialized for {symbol}")
            return None
        
        try:
            # watch_ticker returns a single real-time ticker update from the WS stream
            ticker = await self.exchange.watch_ticker(symbol)
            
            price_data = {
                'symbol': symbol,
                'timestamp': datetime.now(timezone.utc).isoformat() + 'Z',
                'last': ticker.get('last'),
                'bid': ticker.get('bid'),
                'ask': ticker.get('ask'),
                'high': ticker.get('high'),
                'low': ticker.get('low'),
                'volume': ticker.get('baseVolume') or ticker.get('quoteVolume'),
                'change_pct': ticker.get('percentage'),
            }
            
            # Store latest
            self.latest_prices[symbol] = price_data
            
            # Notify listeners
            if symbol in self.listeners:
                for listener in self.listeners[symbol]:
                    try:
                        if asyncio.iscoroutinefunction(listener):
                            await listener(price_data)
                        else:
                            listener(price_data)
                    except Exception as e:
                        logger.error(f"❌ Listener error for {symbol}: {e}")
            
            return price_data
        
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.error(f"❌ Failed to watch {symbol}: {exc}")
            raise  # Let stream_loop handle backoff

    async def start_streaming(self, symbol: str, callback: Callable = None) -> asyncio.Task:
        """
        Start continuous price streaming for a symbol.
        Calls callback every 500ms with latest price (real WebSocket polling).
        
        Args:
            symbol: Trading pair (e.g., 'HBAR/USDT')
            callback: Async function to call with price updates
        """
        if not self.exchange:
            logger.error(f"❌ WebSocket not initialized")
            return None
        
        # Register listener if provided
        if callback:
            self.register_listener(symbol, callback)
        
        # Check if already streaming
        if symbol in self.watchers:
            logger.info(f"ℹ️  Already streaming {symbol}")
            return self.watchers[symbol]
        
        # Start streaming task
        async def stream_loop():
            """Continuous streaming loop with automatic reconnection."""
            attempt = 0
            
            while True:
                try:
                    logger.info(f"🔄 Starting stream for {symbol} (attempt {attempt})")
                    
                    while True:
                        # Will yield control until the socket pushes a new tick
                        await self.watch_price(symbol)
                        attempt = 0  # Reset on each successful tick
                
                except asyncio.CancelledError:
                    logger.info(f"🛑 Stream cancelled for {symbol}")
                    break
                
                except Exception as exc:
                    attempt += 1
                    if attempt > self.max_reconnect_attempts:
                        logger.error(f"❌ Max reconnection attempts reached for {symbol} – giving up")
                        # Remove from watchers so it can be restarted later
                        self.watchers.pop(symbol, None)
                        break
                    
                    delay = min(self.reconnect_delay * (2 ** attempt), 120)  # Exponential backoff, max 2 min
                    logger.warning(f"⚠️  Stream error for {symbol} (attempt {attempt}/{self.max_reconnect_attempts}), retrying in {delay}s: {exc}")
                    await asyncio.sleep(delay)
        
        task = asyncio.create_task(stream_loop())
        self.watchers[symbol] = task
        logger.info(f"✅ Streaming started for {symbol}")
        return task

    def register_listener(self, symbol: str, callback: Callable) -> int:
        """Register callback listener and return listener count for the symbol."""
        if symbol not in self.listeners:
            self.listeners[symbol] = set()
        self.listeners[symbol].add(callback)
        count = len(self.listeners[symbol])
        logger.info("✅ Listener registered for %s (listeners=%d)", symbol, count)
        return count

    def unregister_listener(self, symbol: str, callback: Callable) -> int:
        """Unregister callback listener and return remaining listener count for the symbol."""
        listeners = self.listeners.get(symbol)
        if not listeners:
            return 0
        listeners.discard(callback)
        remaining = len(listeners)
        if remaining == 0:
            self.listeners.pop(symbol, None)
        logger.info("🔌 Listener removed for %s (listeners=%d)", symbol, remaining)
        return remaining

    async def stop_streaming(self, symbol: str) -> bool:
        """Stop streaming for a symbol."""
        if symbol in self.watchers:
            task = self.watchers[symbol]
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
            
            del self.watchers[symbol]
            self.listeners.pop(symbol, None)
            logger.info(f"🛑 Streaming stopped for {symbol}")
            return True
        
        return False

    async def stop_all_streams(self):
        """Stop all active streams."""
        symbols = list(self.watchers.keys())
        for symbol in symbols:
            await self.stop_streaming(symbol)
        logger.info(f"🛑 All streams stopped ({len(symbols)} symbols)")

    def get_latest_price(self, symbol: str) -> Optional[dict]:
        """Get most recent price for a symbol."""
        return self.latest_prices.get(symbol)

    def get_all_prices(self) -> Dict[str, dict]:
        """Get all tracked prices."""
        return self.latest_prices.copy()

    async def close(self):
        """Cleanup WebSocket connections."""
        await self.stop_all_streams()
        if self.exchange:
            await self.exchange.close()
        logger.info("✅ WebSocket manager closed")


# Global singleton instance with lock for thread-safe initialization
_ws_manager: Optional[BinanceWebSocketManager] = None
_ws_manager_lock = asyncio.Lock()
_ws_manager_initialized = asyncio.Event()


async def get_ws_manager() -> BinanceWebSocketManager:
    """Get or create global WebSocket manager (singleton with lock-protected initialization)."""
    global _ws_manager
    
    async with _ws_manager_lock:
        if _ws_manager is None:
            _ws_manager = BinanceWebSocketManager()
            try:
                await _ws_manager.initialize()
                _ws_manager_initialized.set()
            except Exception as exc:
                _ws_manager = None
                _ws_manager_initialized.clear()
                raise
    
    return _ws_manager
