"""
Portfolio Repository - Manages portfolio state, balances, orders, and P&L tracking.
"""
import structlog
from typing import List, Dict, Any, Optional
from datetime import datetime, timezone
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.repositories.base import BaseRepository

logger = structlog.get_logger(__name__)


class PortfolioRepository(BaseRepository):
    """Repository for portfolio state tracking."""
    
    collection_name = "portfolio_state"

    def __init__(self, db: AsyncIOMotorDatabase):
        super().__init__(db)

    async def upsert_balance(self, balance_data: Dict[str, Any]) -> Dict[str, Any]:
        """
        Store or update account balance snapshot.
        
        Document structure:
        {
            'type': 'balance',
            'timestamp': '2025-02-15T10:05:00Z',
            'total_usd_value': 10500.50,
            'available_usd_value': 9750.00,
            'locked_usd_value': 750.50,
            'balances': {...},
            'balances_usd': {...}
        }
        """
        try:
            balance_data['type'] = 'balance'
            balance_data['_updated_at'] = datetime.now(timezone.utc)
            
            # Retrieve latest to persist peak portfolio value
            latest = await self.get_latest_balance()
            peak = float(balance_data.get('total_usd_value', 0.0))
            if latest and 'peak_portfolio_value' in latest:
                peak = max(peak, float(latest['peak_portfolio_value']))
            balance_data['peak_portfolio_value'] = peak
            
            result = await self.collection.update_one(
                {'type': 'balance'},
                {'$set': balance_data},
                upsert=True
            )
            
            logger.debug(f" Balance snapshot stored (matched={result.matched_count}, upserted={result.upserted_id})")
            return balance_data
        except (Exception, ValueError, TypeError, KeyError) as e:
            logger.error(f" Failed to upsert balance: {e}")
            raise

    async def get_latest_balance(self) -> Optional[Dict[str, Any]]:
        """Get latest account balance snapshot."""
        try:
            return await self.collection.find_one(
                {'type': 'balance'},
                sort=[('timestamp', -1)]
            )
        except (Exception, ValueError, TypeError, KeyError) as e:
            logger.error(f" Failed to get latest balance: {e}")
            return None

    async def upsert_orders(self, orders_data: Dict[str, Any]) -> Dict[str, Any]:
        """
        Store or update open orders snapshot.
        
        Document structure:
        {
            'type': 'orders',
            'timestamp': '2025-02-15T10:05:00Z',
            'open_orders': [...],
            'total_orders': 1
        }
        """
        try:
            orders_data['type'] = 'orders'
            orders_data['_updated_at'] = datetime.now(timezone.utc)
            
            result = await self.collection.update_one(
                {'type': 'orders'},
                {'$set': orders_data},
                upsert=True
            )
            
            logger.debug(f" Orders snapshot stored (matched={result.matched_count}, upserted={result.upserted_id})")
            return orders_data
        except (Exception, ValueError, TypeError, KeyError) as e:
            logger.error(f" Failed to upsert orders: {e}")
            raise

    async def get_latest_orders(self) -> Optional[Dict[str, Any]]:
        """Get latest open orders snapshot."""
        try:
            return await self.collection.find_one(
                {'type': 'orders'},
                sort=[('timestamp', -1)]
            )
        except (Exception, ValueError, TypeError, KeyError) as e:
            logger.error(f" Failed to get latest orders: {e}")
            return None

    async def add_position_entry(self, symbol: str, entry_price: float, amount: float, entry_time: str) -> str:
        """
        Record a position entry (trade opened).
        
        Document structure:
        {
            'type': 'position_entry',
            'symbol': 'HBAR/USDT',
            'side': 'long',
            'entry_price': 0.081,
            'amount': 1000,
            'entry_value': 81.00,
            'entry_time': '2025-02-15T10:05:00Z'
        }
        """
        try:
            entry_doc = {
                'type': 'position_entry',
                'symbol': symbol,
                'entry_price': entry_price,
                'amount': amount,
                'entry_value': round(entry_price * amount, 2),
                'entry_time': entry_time,
                '_created_at': datetime.now(timezone.utc)
            }
            
            result = await self.collection.insert_one(entry_doc)
            logger.info(f" Position entry recorded: {symbol} @ ${entry_price:.4f} x {amount}")
            return str(result.inserted_id)
        except (Exception, ValueError, TypeError, KeyError) as e:
            logger.error(f" Failed to record position entry: {e}")
            raise

    async def add_position_exit(self, entry_id: str, exit_price: float, exit_time: str) -> Dict[str, Any]:
        """
        Record a position exit (trade closed) and calculate P&L.
        
        Document structure:
        {
            'type': 'position_exit',
            'entry_id': ObjectId(...),
            'exit_price': 0.090,
            'exit_value': 90.00,
            'exit_time': '2025-02-15T11:05:00Z',
            'pnl': 9.00,
            'pnl_pct': 11.11
        }
        """
        try:
            # Fetch entry
            from bson import ObjectId
            entry = await self.collection.find_one({'_id': ObjectId(entry_id), 'type': 'position_entry'})
            
            if not entry:
                raise ValueError(f"Entry {entry_id} not found")
            
            entry_value = entry['entry_value']
            exit_value = round(exit_price * entry['amount'], 2)
            pnl = round(exit_value - entry_value, 2)
            pnl_pct = round((pnl / entry_value) * 100, 2) if entry_value > 0 else 0
            
            exit_doc = {
                'type': 'position_exit',
                'entry_id': ObjectId(entry_id),
                'exit_price': exit_price,
                'exit_value': exit_value,
                'exit_time': exit_time,
                'pnl': pnl,
                'pnl_pct': pnl_pct,
                '_created_at': datetime.now(timezone.utc)
            }
            
            result = await self.collection.insert_one(exit_doc)
            logger.info(f" Position exit recorded: P&L ${pnl} ({pnl_pct}%)")
            return exit_doc
        except (Exception, ValueError, TypeError, KeyError) as e:
            logger.error(f" Failed to record position exit: {e}")
            raise

    async def get_position_history(self, symbol: Optional[str] = None, limit: int = 100) -> List[Dict[str, Any]]:
        """Get trading history (entries + exits)."""
        try:
            query = {'$or': [{'type': 'position_entry'}, {'type': 'position_exit'}]}
            if symbol:
                query['symbol'] = symbol
            
            history = await self.collection.find(query).sort('_created_at', -1).limit(limit).to_list(limit)
            return history
        except (Exception, ValueError, TypeError, KeyError) as e:
            logger.error(f" Failed to get position history: {e}")
            return []

    async def get_portfolio_p_and_l(self) -> Dict[str, Any]:
        """
        Calculate total P&L from closed positions.
        
        Returns:
        {
            'total_closed_pnl': 150.50,
            'total_closed_pnl_pct': 2.15,
            'total_trades': 25,
            'winning_trades': 18,
            'losing_trades': 7,
            'win_rate': 0.72
        }
        """
        try:
            # Get all position exits
            exits = await self.collection.find({'type': 'position_exit'}).to_list(None)
            
            if not exits:
                return {
                    'total_closed_pnl': 0,
                    'total_closed_pnl_pct': 0,
                    'total_trades': 0,
                    'winning_trades': 0,
                    'losing_trades': 0,
                    'win_rate': 0
                }
            
            total_pnl = sum(exit.get('pnl', 0) for exit in exits)
            total_pnl_pct = sum(exit.get('pnl_pct', 0) for exit in exits)
            winning_trades = sum(1 for exit in exits if exit.get('pnl', 0) > 0)
            losing_trades = sum(1 for exit in exits if exit.get('pnl', 0) < 0)
            total_trades = len(exits)
            win_rate = winning_trades / total_trades if total_trades > 0 else 0
            
            return {
                'total_closed_pnl': round(total_pnl, 2),
                'total_closed_pnl_pct': round(total_pnl_pct, 2),
                'total_trades': total_trades,
                'winning_trades': winning_trades,
                'losing_trades': losing_trades,
                'win_rate': round(win_rate, 4)
            }
        except (Exception, ValueError, TypeError, KeyError) as e:
            logger.error(f" Failed to calculate P&L: {e}")
            return {}
