"""
Portfolio Analytics Service
Calculates advanced metrics like Pearson Correlation Matrix across assets.
"""
import logging
import pandas as pd
import numpy as np
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.repositories.market_data_repo import MarketDataRepository

logger = logging.getLogger(__name__)

class PortfolioAnalyticsService:
    def __init__(self, db: AsyncIOMotorDatabase):
        self.market_repo = MarketDataRepository(db)

    async def get_correlation_matrix(
        self, 
        symbols: list[str], 
        timeframe: str = "1h", 
        limit: int = 500
    ) -> dict:
        """
        Calculate Pearson correlation matrix for a given list of symbols.
        Requires at least 2 symbols to perform correlation.
        """
        if not symbols or len(symbols) < 2:
            return {"error": "At least 2 symbols required for correlation matrix"}

        series_data = {}
        for symbol in symbols:
            candles = await self.market_repo.get_candles(symbol, timeframe, limit=limit)
            if not candles or len(candles) < 10:
                logger.warning(f"Insufficient data for {symbol} to compute correlation.")
                continue

            df = pd.DataFrame(candles)
            if df.empty or 'close' not in df.columns or 'timestamp' not in df.columns:
                continue

            # Sort chronologically properly
            df = df.sort_values(by="timestamp", ascending=True)
            df['timestamp'] = pd.to_datetime(df['timestamp'])
            df.set_index('timestamp', inplace=True)
            
            # We use closing prices to calculate returns
            series_data[symbol] = df['close']

        if len(series_data) < 2:
            return {"error": "Not enough data found for the provided symbols to compute correlation."}

        # Combine into a single DataFrame, forward-fill missing values
        combined_df = pd.DataFrame(series_data).ffill()
        
        # Calculate percentage returns
        returns_df = combined_df.pct_change().dropna()
        
        # Calculate Pearson correlation matrix
        corr_matrix = returns_df.corr(method="pearson")
        
        # Replace NaNs with None for JSON serialization
        corr_dict = corr_matrix.replace({np.nan: None}).to_dict()

        return {
            "symbols": list(corr_dict.keys()),
            "matrix": corr_dict,
            "data_points": len(returns_df)
        }
