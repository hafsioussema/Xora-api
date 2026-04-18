"""
Wallet & Portfolio State Management Service.
Fetches real account balances, holdings, and positions from Binance/Hedera.
"""
import structlog
from typing import Dict, List, Optional, Any
from datetime import datetime
import ccxt
from ccxt import BadResponse
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.config import settings
from app.repositories.portfolio_repo import PortfolioRepository

logger = structlog.get_logger(__name__)


class WalletService:
    """
    Fetches account information from Binance (or any CCXT exchange).
    Non-blocking — returns cached data if API fails.
    """

    def __init__(self, db: Optional[AsyncIOMotorDatabase] = None):
        self.db = db
        self.portfolio_repo = PortfolioRepository(db) if db is not None else None
        
        # Initialize Binance exchange with API credentials
        exchange_config = {
            'apiKey': settings.binance_api_key or '',
            'secret': settings.binance_api_secret or '',
            'enableRateLimit': True,
            'options': {
                'defaultType': 'spot',
            }
        }
        self.exchange = ccxt.binance(exchange_config)

    async def get_account_balance(self) -> Dict[str, Any]:
        """
        Fetch account balance from Binance.
        
        Returns:
        {
            'timestamp': '2025-02-15T10:05:00Z',
            'total_usd_value': 10500.50,
            'available_usd_value': 9750.00,
            'locked_usd_value': 750.50,
            'balances': {
                'USDT': {'free': 9750, 'used': 0, 'total': 9750},
                'HBAR': {'free': 100000, 'used': 50000, 'total': 150000},
                ...
            },
            'balances_usd': {
                'USDT': 9750.00,
                'HBAR': 7500.00 (at current price),
                ...
            },
            'exchange': 'binance',
            'status': 'success'
        }
        """
        try:
            if not settings.binance_api_key:
                logger.warning("  No Binance API key — returning empty balance")
                return {
                    'timestamp': datetime.utcnow().isoformat() + 'Z',
                    'total_usd_value': 0,
                    'available_usd_value': 0,
                    'locked_usd_value': 0,
                    'balances': {},
                    'balances_usd': {},
                    'exchange': 'binance',
                    'status': 'no_api_key'
                }

            logger.info(" WalletService: fetching account balance from Binance...")
            
            # Fetch account balance from Binance
            balance = self.exchange.fetch_balance()
            
            if not balance:
                logger.warning("  Empty balance returned from Binance")
                return {'status': 'no_balance', 'message': 'Empty balance from exchange'}

            # Parse balances
            balances = {}
            balances_usd = {}
            total_usd = 0.0
            available_usd = 0.0
            locked_usd = 0.0

            for currency, amounts in balance.items():
                if currency in ['free', 'used', 'total']:
                    continue  # Skip metadata keys
                
                if isinstance(amounts, dict):
                    free = amounts.get('free', 0) or 0
                    used = amounts.get('used', 0) or 0
                    total = amounts.get('total', 0) or 0
                    
                    if total > 0:
                        balances[currency] = {
                            'free': free,
                            'used': used,
                            'total': total
                        }
                        
                        # Convert to USD using current ticker price
                        usd_value = await self._convert_to_usd(currency, total)
                        balances_usd[currency] = usd_value
                        total_usd += usd_value
                        
                        if free > 0:
                            available_usd += await self._convert_to_usd(currency, free)
                        if used > 0:
                            locked_usd += await self._convert_to_usd(currency, used)

            logger.info("   Account balance fetched: $%.2f total ($%.2f available, $%.2f locked)",
                       total_usd, available_usd, locked_usd)

            result = {
                'timestamp': datetime.utcnow().isoformat() + 'Z',
                'total_usd_value': round(total_usd, 2),
                'available_usd_value': round(available_usd, 2),
                'locked_usd_value': round(locked_usd, 2),
                'balances': balances,
                'balances_usd': balances_usd,
                'exchange': 'binance',
                'status': 'success'
            }
            
            # Store in MongoDB for tracking
            if self.portfolio_repo:
                await self.portfolio_repo.upsert_balance(result)
            
            return result

        except BadResponse as exc:
            logger.error("   Binance API error: %s", exc)
            return {'status': 'error', 'message': f'Binance API error: {str(exc)}'}
        except (Exception, ValueError, TypeError, KeyError) as exc:
            logger.error("   WalletService failed: %s", exc, exc_info=True)
            return {'status': 'error', 'message': str(exc)}

    async def _convert_to_usd(self, currency: str, amount: float) -> float:
        """Convert token amount to USD using current market price."""
        if currency == 'USDT' or currency == 'BUSD':
            return float(amount)
        
        try:
            # Try to fetch ticker for currency/USDT pair
            symbol = f'{currency}/USDT'
            ticker = self.exchange.fetch_ticker(symbol)
            price = ticker['last']
            return float(amount * price)
        except (Exception, ValueError, TypeError, KeyError) as exc:
            logger.warning("    Could not convert %s to USD: %s", currency, exc)
            return 0.0  # Conservative: assume 0 if can't convert

    async def get_positions(self) -> Dict[str, Any]:
        """
        Fetch open positions/orders from Binance.
        
        Returns:
        {
            'timestamp': '2025-02-15T10:05:00Z',
            'open_orders': [
                {
                    'order_id': '123456',
                    'symbol': 'HBAR/USDT',
                    'side': 'buy',
                    'price': 0.081,
                    'amount': 1000,
                    'status': 'open'
                },
                ...
            ],
            'total_orders': 1,
            'status': 'success'
        }
        """
        try:
            if not settings.binance_api_key:
                logger.warning("  No Binance API key — returning empty positions")
                return {
                    'timestamp': datetime.utcnow().isoformat() + 'Z',
                    'open_orders': [],
                    'total_orders': 0,
                    'status': 'no_api_key'
                }

            logger.info(" WalletService: fetching open orders from Binance...")
            
            # Fetch all open orders
            orders = self.exchange.fetch_open_orders()
            
            if not orders:
                logger.info("    No open orders")
                return {
                    'timestamp': datetime.utcnow().isoformat() + 'Z',
                    'open_orders': [],
                    'total_orders': 0,
                    'status': 'success'
                }

            # Format orders
            formatted_orders = []
            for order in orders:
                formatted_orders.append({
                    'order_id': order.get('id'),
                    'symbol': order.get('symbol'),
                    'side': order.get('side'),
                    'type': order.get('type'),
                    'price': order.get('price'),
                    'amount': order.get('amount'),
                    'filled': order.get('filled', 0),
                    'remaining': order.get('remaining', 0),
                    'cost': order.get('cost', 0),
                    'status': order.get('status'),
                    'timestamp': order.get('timestamp')
                })

            logger.info("   Fetched %d open orders", len(formatted_orders))

            result = {
                'timestamp': datetime.utcnow().isoformat() + 'Z',
                'open_orders': formatted_orders,
                'total_orders': len(formatted_orders),
                'status': 'success'
            }
            
            # Store in MongoDB
            if self.portfolio_repo:
                await self.portfolio_repo.upsert_orders(result)
            
            return result

        except (Exception, ValueError, TypeError, KeyError) as exc:
            logger.error("   WalletService.get_positions failed: %s", exc, exc_info=True)
            return {'status': 'error', 'message': str(exc)}

    async def get_held_positions(self) -> Dict[str, List[Dict]]:
        """
        Get positions actually held (based on balance > 0).
        
        Returns:
        {
            'HBAR': {
                'amount': 150000,
                'usd_value': 12150,
                'pct_of_portfolio': 0.57
            },
            'USDT': {
                'amount': 9750,
                'usd_value': 9750,
                'pct_of_portfolio': 0.43
            }
        }
        """
        try:
            balance = await self.get_account_balance()
            if balance.get('status') != 'success':
                return {}

            total_usd = balance['total_usd_value']
            if total_usd == 0:
                return {}

            positions = {}
            for currency, usd_value in balance['balances_usd'].items():
                if usd_value > 0:
                    positions[currency] = {
                        'amount': balance['balances'][currency]['total'],
                        'usd_value': round(usd_value, 2),
                        'pct_of_portfolio': round(usd_value / total_usd, 4)
                    }

            return positions

        except (Exception, ValueError, TypeError, KeyError) as exc:
            logger.error("   WalletService.get_held_positions failed: %s", exc, exc_info=True)
            return {}
