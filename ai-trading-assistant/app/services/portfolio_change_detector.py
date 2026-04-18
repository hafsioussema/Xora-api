"""
Portfolio Change Detector - Monitors account balance changes and triggers events.
Phase 3: Real-time balance notifications.
"""
import structlog
from typing import Dict, Optional, Callable, Set
from datetime import datetime, timezone
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.services.wallet import WalletService
from app.repositories.portfolio_repo import PortfolioRepository

logger = structlog.get_logger(__name__)


class PortfolioChangeDetector:
    """
    Monitors portfolio balance changes and triggers callbacks.
    Detects:
    - New deposit/withdrawal
    - Position size changes
    - Trading activity
    - Balance threshold breaches
    """

    def __init__(self, db: AsyncIOMotorDatabase):
        self.wallet_svc = WalletService(db)
        self.portfolio_repo = PortfolioRepository(db)
        self.last_balance: Optional[Dict] = None
        self.listeners: Set[Callable] = set()
        self.thresholds = {
            'balance_change_pct': 5.0,  # Alert if > 5% change
            'position_change_pct': 10.0,  # Alert if position > 10% change
            'drawdown_threshold': 5.0,  # Alert if > 5% drawdown
        }

    def register_listener(self, callback: Callable):
        """Register callback for balance change events."""
        self.listeners.add(callback)
        logger.info(f" Listener registered for portfolio changes")

    def remove_listener(self, callback: Callable):
        """Unregister callback."""
        self.listeners.discard(callback)

    async def check_for_changes(self) -> Optional[Dict]:
        """
        Check for portfolio balance changes since last check.
        
        Returns:
        {
            'event_type': 'balance_change',  # or 'position_change', 'deposit', 'withdrawal'
            'severity': 'high',  # or 'medium', 'low'
            'timestamp': '2026-02-15T10:05:23Z',
            'old_balance': 25000.00,
            'new_balance': 27500.00,
            'change_amount': 2500.00,
            'change_pct': 10.0,
            'message': 'Deposit detected: +$2500 (10%)',
            'details': {...}
        }
        """
        try:
            logger.debug(" Checking for portfolio changes...")
            
            current_balance = await self.wallet_svc.get_account_balance()
            
            if current_balance.get('status') != 'success':
                logger.warning(f"  Could not fetch current balance: {current_balance.get('message')}")
                return None

            # First time check? Store and return
            if self.last_balance is None:
                self.last_balance = current_balance
                logger.debug(" Baseline balance recorded")
                return None

            # Check for balance change
            old_total = self.last_balance.get('total_usd_value', 0)
            new_total = current_balance.get('total_usd_value', 0)
            change_amount = new_total - old_total
            change_pct = (change_amount / old_total * 100) if old_total > 0 else 0

            events = []

            # Detect significant balance change
            if abs(change_pct) > self.thresholds['balance_change_pct']:
                event_type = 'deposit' if change_amount > 0 else 'withdrawal'
                severity = 'high' if abs(change_pct) > 10 else 'medium'
                
                event = {
                    'event_type': event_type,
                    'severity': severity,
                    'timestamp': datetime.now(timezone.utc).isoformat() + 'Z',
                    'old_balance': round(old_total, 2),
                    'new_balance': round(new_total, 2),
                    'change_amount': round(change_amount, 2),
                    'change_pct': round(change_pct, 2),
                    'message': f"{event_type.title()} detected: {'+' if change_amount > 0 else ''}"
                             f"${abs(change_amount):.2f} ({change_pct:+.1f}%)",
                    'details': {
                        'old_balances': self.last_balance.get('balances_usd', {}),
                        'new_balances': current_balance.get('balances_usd', {}),
                    }
                }
                events.append(event)
                logger.info(f" {event['message']}")

            # Check for position changes
            old_positions = await self._get_positions(self.last_balance)
            new_positions = await self._get_positions(current_balance)
            
            for symbol in set(list(old_positions.keys()) + list(new_positions.keys())):
                old_val = old_positions.get(symbol, {}).get('usd_value', 0)
                new_val = new_positions.get(symbol, {}).get('usd_value', 0)
                change = new_val - old_val
                change_pct_pos = (change / old_val * 100) if old_val > 0 else 0

                if abs(change_pct_pos) > self.thresholds['position_change_pct']:
                    event = {
                        'event_type': 'position_change',
                        'severity': 'high' if abs(change_pct_pos) > 20 else 'medium',
                        'timestamp': datetime.now(timezone.utc).isoformat() + 'Z',
                        'symbol': symbol,
                        'old_value': round(old_val, 2),
                        'new_value': round(new_val, 2),
                        'change_pct': round(change_pct_pos, 2),
                        'message': f"Position change: {symbol} {'+' if change > 0 else ''}"
                                 f"${abs(change):.2f} ({change_pct_pos:+.1f}%)",
                    }
                    events.append(event)
                    logger.info(f" {event['message']}")

            # Update baseline
            self.last_balance = current_balance

            # Notify listeners of all detected events
            for event in events:
                for listener in self.listeners:
                    try:
                        import asyncio
                        if asyncio.iscoroutinefunction(listener):
                            await listener(event)
                        else:
                            listener(event)
                    except (Exception, ValueError, TypeError, KeyError) as e:
                        logger.error(f" Listener error: {e}")

            return events[0] if events else None

        except (Exception, ValueError, TypeError, KeyError) as exc:
            logger.error(f" Change detection failed: {exc}", exc_info=True)
            return None

    async def _get_positions(self, balance_data: Dict) -> Dict:
        """Extract positions from balance data."""
        positions = {}
        if not balance_data or balance_data.get('status') != 'success':
            return positions

        for currency, usd_value in balance_data.get('balances_usd', {}).items():
            if usd_value > 0:
                positions[f"{currency}/USDT"] = {
                    'usd_value': usd_value,
                    'amount': balance_data.get('balances', {}).get(currency, {}).get('total', 0)
                }

        return positions

    def set_threshold(self, threshold_name: str, value: float):
        """Adjust detection thresholds (percentages)."""
        if threshold_name in self.thresholds:
            self.thresholds[threshold_name] = value
            logger.info(f" Threshold {threshold_name} set to {value}%")

    async def get_balance_history(self, limit: int = 10) -> list:
        """Get recent balance snapshots from MongoDB."""
        try:
            history = await self.portfolio_repo.collection.find(
                {'type': 'balance'}
            ).sort('_updated_at', -1).limit(limit).to_list(limit)
            return history
        except (Exception, ValueError, TypeError, KeyError) as e:
            logger.error(f" Failed to get balance history: {e}")
            return []
