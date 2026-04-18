"""
Portfolio Orchestrator - Updates portfolio state and integrates with risk management.
Responsible for fetching real balances, tracking positions, and calculating P&L.
"""
import structlog
from datetime import datetime, timezone
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.services.wallet import WalletService
from app.repositories.portfolio_repo import PortfolioRepository

logger = structlog.get_logger(__name__)


class PortfolioOrchestrator:
    """
    Manages portfolio state synchronization.
    Fetches wallet balance, tracks positions, calculates P&L.
    Runs before risk evaluation to provide real portfolio context.
    """

    def __init__(self, db: AsyncIOMotorDatabase):
        self.wallet_svc = WalletService(db)
        self.portfolio_repo = PortfolioRepository(db)
        self.db = db

    async def update_portfolio_state(self) -> dict:
        """
        Update portfolio state from Binance.
        Should run every 5 minutes (same as main pipeline cycle).
        
        Returns:
        {
            'status': 'updated',
            'portfolio_value': 10500.50,
            'available_balance': 9750.00,
            'locked_balance': 750.50,
            'positions': {...},
            'open_orders': [...],
            'timestamp': '2025-02-15T10:05:00Z'
        }
        """
        try:
            logger.info(" PortfolioOrchestrator: updating portfolio state...")

            # Fetch account balance from Binance
            balance = await self.wallet_svc.get_account_balance()
            if balance.get('status') != 'success':
                logger.warning(f"    Failed to fetch balance: {balance.get('message', 'unknown')}")
                # Return cached balance if available
                cached = await self.portfolio_repo.get_latest_balance()
                if cached:
                    logger.info("   Using cached portfolio state")
                    return {
                        'status': 'cached',
                        'portfolio_value': cached.get('total_usd_value'),
                        'available_balance': cached.get('available_usd_value'),
                        'locked_balance': cached.get('locked_usd_value'),
                        'timestamp': cached.get('timestamp'),
                        'message': 'Using cached data'
                    }
                else:
                    return {
                        'status': 'error',
                        'message': balance.get('message', 'No API key or connection error')
                    }

            # Fetch open orders
            orders = await self.wallet_svc.get_positions()

            # Get held positions
            positions = await self.wallet_svc.get_held_positions()

            # Get closed trade P&L
            pnl = await self.portfolio_repo.get_portfolio_p_and_l()

            logger.info(
                "   Portfolio updated: Total=$%.2f, Available=$%.2f, Locked=$%.2f, Positions=%d",
                balance['total_usd_value'],
                balance['available_usd_value'],
                balance['locked_usd_value'],
                len(positions)
            )

            result = {
                'status': 'updated',
                'timestamp': datetime.now(timezone.utc).isoformat() + 'Z',
                'portfolio_value': balance['total_usd_value'],
                'peak_portfolio_value': balance.get('peak_portfolio_value', balance['total_usd_value']),
                'available_balance': balance['available_usd_value'],
                'locked_balance': balance['locked_usd_value'],
                'positions': positions,
                'open_orders': orders.get('open_orders', []),
                'total_orders': orders.get('total_orders', 0),
                'pnl': pnl,
                'balances_detail': balance.get('balances', {})
            }

            return result

        except (Exception, ValueError, TypeError, KeyError) as exc:
            logger.error("   PortfolioOrchestrator failed: %s", exc, exc_info=True)
            return {
                'status': 'error',
                'message': str(exc)
            }

    async def get_portfolio_value(self) -> float:
        """
        Get current portfolio value in USD.
        Used by RiskOrchestrator for position sizing calculations.
        """
        try:
            state = await self.update_portfolio_state()
            if state.get('status') in ['updated', 'cached']:
                return state.get('portfolio_value', 0)
            
            # Fallback to cached if update fails
            cached = await self.portfolio_repo.get_latest_balance()
            if cached:
                return cached.get('total_usd_value', 0)
            
            return 0
        except (Exception, ValueError, TypeError, KeyError) as exc:
            logger.error(" Failed to get portfolio value: %s", exc)
            return 0

    async def get_position_allocation(self, symbol: str) -> dict:
        """
        Get current allocation for a specific position.
        
        Returns:
        {
            'symbol': 'HBAR/USDT',
            'amount': 100000,
            'usd_value': 8100,
            'pct_of_portfolio': 0.77,
            'avg_entry_price': 0.081
        }
        """
        try:
            positions = await self.wallet_svc.get_held_positions()
            
            # Extract currency from symbol (e.g., 'HBAR' from 'HBAR/USDT')
            currency = symbol.split('/')[0]
            
            if currency in positions:
                return {
                    'symbol': symbol,
                    'currency': currency,
                    'amount': positions[currency]['amount'],
                    'usd_value': positions[currency]['usd_value'],
                    'pct_of_portfolio': positions[currency]['pct_of_portfolio']
                }
            else:
                return {
                    'symbol': symbol,
                    'currency': currency,
                    'amount': 0,
                    'usd_value': 0,
                    'pct_of_portfolio': 0
                }
        except (Exception, ValueError, TypeError, KeyError) as exc:
            logger.error(f" Failed to get position allocation: {exc}")
            return {}

    async def record_entry(self, symbol: str, entry_price: float, amount: float) -> str:
        """
        Record a position entry (trade opened).
        Called when RiskOrchestrator places a trade.
        """
        try:
            entry_time = datetime.now(timezone.utc).isoformat() + 'Z'
            entry_id = await self.portfolio_repo.add_position_entry(
                symbol, entry_price, amount, entry_time
            )
            logger.info(f" Position entry recorded: {symbol} @ ${entry_price:.4f} x {amount}")
            return entry_id
        except (Exception, ValueError, TypeError, KeyError) as exc:
            logger.error(f" Failed to record entry: {exc}")
            raise

    async def record_exit(self, entry_id: str, exit_price: float) -> dict:
        """
        Record a position exit (trade closed) and calculate P&L.
        Called when RiskOrchestrator closes a trade.
        """
        try:
            exit_time = datetime.now(timezone.utc).isoformat() + 'Z'
            exit_doc = await self.portfolio_repo.add_position_exit(
                entry_id, exit_price, exit_time
            )
            logger.info(f" Position exit recorded: P&L ${exit_doc['pnl']} ({exit_doc['pnl_pct']}%)")
            return exit_doc
        except (Exception, ValueError, TypeError, KeyError) as exc:
            logger.error(f" Failed to record exit: {exc}")
            raise

    async def get_portfolio_summary(self) -> dict:
        """
        Get comprehensive portfolio summary.
        
        Returns:
        {
            'total_value': 10500.50,
            'available': 9750.00,
            'locked': 750.50,
            'positions': {...},
            'open_orders': [...],
            'closed_pnl': 150.50,
            'win_rate': 0.72,
            'total_trades': 25
        }
        """
        try:
            balance = await self.wallet_svc.get_account_balance()
            positions = await self.wallet_svc.get_held_positions()
            orders = await self.wallet_svc.get_positions()
            pnl = await self.portfolio_repo.get_portfolio_p_and_l()

            return {
                'status': 'success',
                'total_value': balance.get('total_usd_value', 0),
                'available': balance.get('available_usd_value', 0),
                'locked': balance.get('locked_usd_value', 0),
                'positions': positions,
                'open_orders': orders.get('total_orders', 0),
                'closed_pnl': pnl.get('total_closed_pnl', 0),
                'win_rate': pnl.get('win_rate', 0),
                'total_trades': pnl.get('total_trades', 0),
                'timestamp': datetime.now(timezone.utc).isoformat() + 'Z'
            }
        except (Exception, ValueError, TypeError, KeyError) as exc:
            logger.error(f" Failed to get portfolio summary: {exc}")
            return {'status': 'error', 'message': str(exc)}
