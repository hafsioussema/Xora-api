"""
Portfolio & Wallet API Endpoints (Phase 2).
Exposes real portfolio state, balance, positions, and P&L tracking.
"""
import structlog
from fastapi import APIRouter, Depends, Query
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.dependencies import get_authenticated_user_id, get_database
from app.services.orchestrators_portfolio import PortfolioOrchestrator
from app.services.portfolio_analytics import PortfolioAnalyticsService

logger = structlog.get_logger(__name__)

router = APIRouter(
    prefix="/api/v1/portfolio",
    tags=["portfolio"],
    dependencies=[Depends(get_authenticated_user_id)],
)


# ─────────────────────────────────────────────────────────────
#  Portfolio State Endpoints
# ─────────────────────────────────────────────────────────────

@router.get("/correlation")
async def get_portfolio_correlation(
    symbols: str = Query(..., description="Comma-separated list of symbols (e.g. BTC/USDT,ETH/USDT)"),
    timeframe: str = Query(default="1h"),
    db: AsyncIOMotorDatabase = Depends(get_database)
):
    """
    Get Pearson correlation matrix for a list of assets.
    """
    try:
        if not db:
            return {'status': 'error', 'message': 'Database connection failed'}
            
        symbol_list = [s.strip() for s in symbols.split(",") if s.strip()]
        
        analytics_svc = PortfolioAnalyticsService(db)
        result = await analytics_svc.get_correlation_matrix(symbol_list, timeframe)
        
        if "error" in result:
            return {
                'status': 'error',
                'message': result["error"]
            }
            
        return {
            'status': 'success',
            **result
        }
    except (Exception, ValueError, TypeError, KeyError) as exc:
        logger.error(f" Failed to calculate correlation: {exc}")
        return {
            'status': 'error',
            'message': str(exc)
        }


@router.get("/summary")
async def get_portfolio_summary(db: AsyncIOMotorDatabase = Depends(get_database)):
    """
    Get comprehensive portfolio summary.
    
    Returns:
    {
        'total_value': 10500.50,
        'available': 9750.00,
        'locked': 750.50,
        'positions': {...},
        'open_orders': 2,
        'closed_pnl': 150.50,
        'win_rate': 0.72,
        'total_trades': 25
    }
    """
    try:
        if not db:
            return {
                'status': 'error',
                'message': 'Database connection failed'
            }
        
        portfolio = PortfolioOrchestrator(db)
        summary = await portfolio.get_portfolio_summary()
        return summary
    
    except (Exception, ValueError, TypeError, KeyError) as exc:
        logger.error(f" Failed to get portfolio summary: {exc}")
        return {
            'status': 'error',
            'message': str(exc)
        }


@router.get("/value")
async def get_portfolio_value(db: AsyncIOMotorDatabase = Depends(get_database)):
    """Get current portfolio value in USD."""
    try:
        if not db:
            return {'status': 'error', 'message': 'Database connection failed', 'value': 0}
        
        portfolio = PortfolioOrchestrator(db)
        value = await portfolio.get_portfolio_value()
        
        return {
            'status': 'success',
            'portfolio_value': value,
            'currency': 'USD'
        }
    
    except (Exception, ValueError, TypeError, KeyError) as exc:
        logger.error(f" Failed to get portfolio value: {exc}")
        return {
            'status': 'error',
            'message': str(exc),
            'value': 0
        }


@router.get("/balance")
async def get_account_balance(db: AsyncIOMotorDatabase = Depends(get_database)):
    """
    Get account balance from Binance.
    
    Returns:
    {
        'total_usd_value': 10500.50,
        'available_usd_value': 9750.00,
        'locked_usd_value': 750.50,
        'balances': {
            'USDT': {free: 9750, used: 0},
            'HBAR': {free: 100000, used: 50000}
        },
        'balances_usd': {
            'USDT': 9750,
            'HBAR': 8100
        }
    }
    """
    try:
        if not db:
            return {
                'status': 'error',
                'message': 'Database connection failed'
            }
        
        portfolio = PortfolioOrchestrator(db)
        balance = await portfolio.update_portfolio_state()
        return balance
    
    except (Exception, ValueError, TypeError, KeyError) as exc:
        logger.error(f" Failed to get balance: {exc}")
        return {
            'status': 'error',
            'message': str(exc)
        }


@router.get("/positions")
async def get_held_positions(db: AsyncIOMotorDatabase = Depends(get_database)):
    """
    Get currently held positions.
    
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
        if not db:
            return {'status': 'error', 'message': 'Database connection failed'}
        
        portfolio = PortfolioOrchestrator(db)
        positions = await portfolio.wallet_svc.get_held_positions()
        
        return {
            'status': 'success',
            'positions': positions,
            'total_positions': len(positions)
        }
    
    except (Exception, ValueError, TypeError, KeyError) as exc:
        logger.error(f" Failed to get positions: {exc}")
        return {
            'status': 'error',
            'message': str(exc)
        }


@router.get("/position/{symbol}")
async def get_position_allocation(
    symbol: str,
    db: AsyncIOMotorDatabase = Depends(get_database)
):
    """
    Get allocation for a specific position (e.g., HBAR/USDT).
    
    Returns:
    {
        'symbol': 'HBAR/USDT',
        'amount': 100000,
        'usd_value': 8100,
        'pct_of_portfolio': 0.77
    }
    """
    try:
        if not db:
            return {'status': 'error', 'message': 'Database connection failed'}
        
        portfolio = PortfolioOrchestrator(db)
        allocation = await portfolio.get_position_allocation(symbol)
        
        if not allocation:
            return {
                'status': 'not_found',
                'symbol': symbol,
                'message': 'No position held'
            }
        
        return {
            'status': 'success',
            **allocation
        }
    
    except (Exception, ValueError, TypeError, KeyError) as exc:
        logger.error(f" Failed to get position allocation: {exc}")
        return {
            'status': 'error',
            'message': str(exc)
        }


# ─────────────────────────────────────────────────────────────
#  P&L Tracking Endpoints
# ─────────────────────────────────────────────────────────────

@router.get("/pnl")
async def get_closed_pnl(db: AsyncIOMotorDatabase = Depends(get_database)):
    """
    Get P&L from closed positions.
    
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
        if not db:
            return {'status': 'error', 'message': 'Database connection failed'}
        
        portfolio = PortfolioOrchestrator(db)
        pnl = await portfolio.portfolio_repo.get_portfolio_p_and_l()
        
        return {
            'status': 'success',
            **pnl
        }
    
    except (Exception, ValueError, TypeError, KeyError) as exc:
        logger.error(f" Failed to get P&L: {exc}")
        return {
            'status': 'error',
            'message': str(exc)
        }


@router.post("/position/entry")
async def record_position_entry(
    symbol: str,
    entry_price: float,
    amount: float,
    db: AsyncIOMotorDatabase = Depends(get_database)
):
    """
    Record a position entry (trade opened).
    
    Payload:
    {
        'symbol': 'HBAR/USDT',
        'entry_price': 0.081,
        'amount': 1000
    }
    """
    try:
        if not db:
            return {'status': 'error', 'message': 'Database connection failed'}
        
        portfolio = PortfolioOrchestrator(db)
        entry_id = await portfolio.record_entry(symbol, entry_price, amount)
        
        return {
            'status': 'success',
            'entry_id': entry_id,
            'symbol': symbol,
            'entry_price': entry_price,
            'amount': amount,
            'entry_value': round(entry_price * amount, 2)
        }
    
    except (Exception, ValueError, TypeError, KeyError) as exc:
        logger.error(f" Failed to record entry: {exc}")
        return {
            'status': 'error',
            'message': str(exc)
        }


@router.post("/position/exit")
async def record_position_exit(
    entry_id: str,
    exit_price: float,
    db: AsyncIOMotorDatabase = Depends(get_database)
):
    """
    Record a position exit (trade closed) and calculate P&L.
    
    Payload:
    {
        'entry_id': 'ObjectId(...)',
        'exit_price': 0.090
    }
    """
    try:
        if not db:
            return {'status': 'error', 'message': 'Database connection failed'}
        
        portfolio = PortfolioOrchestrator(db)
        exit_doc = await portfolio.record_exit(entry_id, exit_price)
        
        return {
            'status': 'success',
            **exit_doc
        }
    
    except (Exception, ValueError, TypeError, KeyError) as exc:
        logger.error(f" Failed to record exit: {exc}")
        return {
            'status': 'error',
            'message': str(exc)
        }


@router.get("/history")
async def get_trading_history(
    symbol: str = None,
    limit: int = 100,
    db: AsyncIOMotorDatabase = Depends(get_database)
):
    """
    Get trading history (position entries and exits).
    
    Returns:
    [
        {
            'type': 'position_entry',
            'symbol': 'HBAR/USDT',
            'entry_price': 0.081,
            'amount': 1000,
            'entry_value': 81.00,
            'entry_time': '2025-02-15T10:05:00Z'
        },
        {
            'type': 'position_exit',
            'exit_price': 0.090,
            'exit_value': 90.00,
            'pnl': 9.00,
            'pnl_pct': 11.11,
            'exit_time': '2025-02-15T11:05:00Z'
        }
    ]
    """
    try:
        if not db:
            return {'status': 'error', 'message': 'Database connection failed'}
        
        portfolio = PortfolioOrchestrator(db)
        history = await portfolio.portfolio_repo.get_position_history(symbol, limit)
        
        return {
            'status': 'success',
            'symbol': symbol,
            'total_records': len(history),
            'history': history
        }
    
    except (Exception, ValueError, TypeError, KeyError) as exc:
        logger.error(f" Failed to get history: {exc}")
        return {
            'status': 'error',
            'message': str(exc)
        }
