"""
Wallet Analyzer — On-chain profile inference (BF-02, Task 1.5).

Analyses a Hedera wallet address via the Mirror Node REST API and infers
trader-profile fields:

  • traderLevel      (beginner / intermediate / expert)
  • preferredMarkets  (list of market categories)
    • riskTolerance     (conservative / medium / aggressive)

The inferred profile is written **directly to MongoDB** (same DB as NestJS)
to avoid circular auth issues with the NestJS REST API.

Designed to run as a fire-and-forget background task ~30s after wallet connect.
All failures are non-fatal — the user simply keeps the safe defaults.
"""
from __future__ import annotations

import structlog
import hmac
import hashlib
from datetime import datetime, timezone, timedelta
from typing import Any, Dict, List, Optional

import httpx
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.config import settings

logger = structlog.get_logger(__name__)


# ── Constants ────────────────────────────────────────────────────────────

# Thresholds for trader level inference
_LEVEL_TX_THRESHOLDS = {
    "beginner": 50,       # < 50 txs
    "intermediate": 200,  # 50–200 txs
    # > 200 → expert
}

# Thresholds for risk tolerance inference (in USD equiv.)
_RISK_VOLUME_THRESHOLDS = {
    "conservative": 1_000,         # < $1k total volume
    "medium": 50_000,     # $1k–$50k
    # > $50k → aggressive
}

# Known Hedera DeFi / NFT token IDs → market category mapping
# Extend this as the ecosystem grows
_TOKEN_MARKET_MAP: Dict[str, str] = {
    # Stablecoins
    "0.0.456858": "stablecoins",   # USDC
    "0.0.786931": "stablecoins",   # USDT (Hedera-native)
    # DeFi
    "0.0.731861": "defi",          # SaucerSwap (SAUCE)
    "0.0.1062296": "defi",         # HeliSwap (HELI)
    "0.0.1460200": "defi",         # Pangolin (PNG)
    # NFT / Gaming
    "0.0.1270555": "nft",          # HashPack NFTs ecosystem
}

# Minimum seconds between re-analyses for the same wallet
_MIN_REANALYSIS_INTERVAL = 3600  # 1 hour


class WalletAnalyzer:
    """
    Analyses a Hedera wallet on-chain to infer a trader profile.

    Usage:
        analyzer = WalletAnalyzer(db)
        result = await analyzer.analyze_and_update("0.0.123456")
    """

    def __init__(self, db: AsyncIOMotorDatabase):
        self.db = db
        self.base_url = settings.hedera_mirror_node_url.rstrip("/")

    # ── Public API ───────────────────────────────────────────────────────

    async def analyze_and_update(
        self,
        wallet_address: str,
        *,
        force: bool = False,
    ) -> Dict[str, Any]:
        """
        Full pipeline: fetch on-chain data → infer profile → update user in DB.

        Args:
            wallet_address: Hedera account ID (e.g. "0.0.123456") or EVM address.
            force: Skip the "already analysed recently" check.

        Returns:
            dict with inferred profile fields + raw wallet analysis data,
            or {"skipped": True} if recently analysed.
        """
        normalized = wallet_address.lower().strip()

        # ── Guard: skip if analysed recently ─────────────────────────────
        if not force:
            should_skip = await self._was_recently_analyzed(normalized)
            if should_skip:
                logger.info(
                    "  Wallet %s was analysed recently — skipping",
                    normalized,
                )
                return {"skipped": True, "wallet": normalized}

        logger.info(" Analyzing wallet: %s", normalized)

        try:
            # ── Stage 1: Fetch on-chain data ─────────────────────────────
            raw = await self._fetch_chain_data(normalized)

            # ── Stage 2: Infer profile fields ────────────────────────────
            inferred_level = self._infer_level(raw)
            inferred_markets = self._infer_markets(raw)
            inferred_risk = self._infer_risk_tolerance(raw)

            wallet_analysis = {
                "analyzedAt": datetime.now(timezone.utc),
                "txCount": raw["tx_count"],
                "defiProtocols": raw.get("defi_protocols", []),
                "tokenDiversity": raw.get("unique_tokens", 0),
                "totalVolumeUsd": raw.get("total_volume_usd", 0.0),
                "walletAgeMonths": raw.get("wallet_age_months", 0),
                "source": "hedera_mirror_node",
            }

            profile_update = {
                "traderLevel": inferred_level,
                "preferredMarkets": inferred_markets,
                "riskTolerance": inferred_risk,
                "walletAnalysis": wallet_analysis,
            }

            # ── Stage 3: Write directly to MongoDB ──────────────────────
            updated = await self._update_user_profile(normalized, profile_update)

            logger.info(
                " Wallet analysis complete: %s → level=%s, markets=%s, risk=%s (updated=%s)",
                normalized,
                inferred_level,
                inferred_markets,
                inferred_risk,
                updated,
            )

            return {
                "wallet": normalized,
                "profile": profile_update,
                "raw": raw,
                "db_updated": updated,
            }

        except (Exception, ValueError, TypeError, KeyError) as exc:
            logger.error(
                " Wallet analysis failed for %s: %s",
                normalized, exc, exc_info=True,
            )
            return {"wallet": normalized, "error": str(exc)}

    # ── On-chain data fetching ───────────────────────────────────────────

    async def _fetch_chain_data(self, wallet_address: str) -> Dict[str, Any]:
        """
        Fetch transaction history + token balances from Hedera Mirror Node.
        Returns a normalized dict with: tx_count, unique_tokens,
        defi_protocols, first_tx_date, total_hbar_transferred, token_ids.
        """
        async with httpx.AsyncClient(timeout=15.0) as client:
            # Parallel requests for speed
            tx_data = await self._fetch_transactions(client, wallet_address)
            token_data = await self._fetch_token_balances(client, wallet_address)
            account_info = await self._fetch_account_info(client, wallet_address)

        # Merge results
        result: Dict[str, Any] = {
            "tx_count": tx_data.get("tx_count", 0),
            "first_tx_date": tx_data.get("first_tx_date"),
            "total_hbar_transferred": tx_data.get("total_hbar_transferred", 0),
            "total_volume_usd": tx_data.get("total_hbar_transferred", 0) * 0.05,
            "unique_tokens": token_data.get("unique_tokens", 0),
            "token_ids": token_data.get("token_ids", []),
            "defi_protocols": token_data.get("defi_protocols", []),
            "nft_count": token_data.get("nft_count", 0),
            "account_created": account_info.get("created_timestamp"),
            "wallet_age_months": self._calc_wallet_age_months(
                account_info.get("created_timestamp")
            ),
        }
        return result

    async def _fetch_transactions(
        self, client: httpx.AsyncClient, wallet_address: str
    ) -> Dict[str, Any]:
        """Fetch recent transactions for the wallet."""
        try:
            url = f"{self.base_url}/api/v1/transactions"
            params = {
                "account.id": wallet_address,
                "limit": 100,
                "order": "desc",
            }
            resp = await client.get(url, params=params)
            resp.raise_for_status()
            data = resp.json()

            transactions = data.get("transactions", [])
            tx_count = len(transactions)

            # Try to get total from pagination (if available)
            # The mirror node doesn't give total count, so we approximate
            # If we got 100 results, the user likely has more
            if tx_count >= 100:
                # Fetch one more page to get a better estimate
                next_link = data.get("links", {}).get("next")
                if next_link:
                    try:
                        next_url = f"{self.base_url}{next_link}"
                        resp2 = await client.get(next_url)
                        if resp2.status_code == 200:
                            page2 = resp2.json().get("transactions", [])
                            tx_count += len(page2)
                            transactions.extend(page2)
                    except Exception:
                        pass  # Non-fatal — 100 is already enough to classify

            # Calculate total HBAR transferred
            total_hbar = 0
            first_tx_date = None
            for tx in transactions:
                # Sum up transfer amounts
                for transfer in tx.get("transfers", []):
                    if transfer.get("account") == wallet_address:
                        amount = abs(int(transfer.get("amount", 0)))
                        total_hbar += amount

                # Track earliest transaction
                tx_ts = tx.get("consensus_timestamp")
                if tx_ts:
                    try:
                        ts = float(tx_ts.split(".")[0])
                        tx_date = datetime.fromtimestamp(ts, tz=timezone.utc)
                        if first_tx_date is None or tx_date < first_tx_date:
                            first_tx_date = tx_date
                    except (ValueError, IndexError):
                        pass

            return {
                "tx_count": tx_count,
                "first_tx_date": first_tx_date,
                "total_hbar_transferred": total_hbar / 1e8,  # tinybars → HBAR
            }

        except (Exception, ValueError, TypeError, KeyError) as exc:
            logger.warning("  Failed to fetch transactions for %s: %s", wallet_address, exc)
            return {"tx_count": 0, "first_tx_date": None, "total_hbar_transferred": 0}

    async def _fetch_token_balances(
        self, client: httpx.AsyncClient, wallet_address: str
    ) -> Dict[str, Any]:
        """Fetch token balances (fungible + NFT) for the wallet."""
        try:
            url = f"{self.base_url}/api/v1/accounts/{wallet_address}/tokens"
            params = {"limit": 100}
            resp = await client.get(url, params=params)
            resp.raise_for_status()
            data = resp.json()

            tokens = data.get("tokens", [])
            token_ids = [t.get("token_id", "") for t in tokens]
            unique_tokens = len(set(token_ids))

            # Identify DeFi protocols and NFTs
            defi_protocols: List[str] = []
            nft_count = 0

            for token in tokens:
                token_id = token.get("token_id", "")
                balance = int(token.get("balance", 0))

                # Check against known token mapping
                market = _TOKEN_MARKET_MAP.get(token_id)
                if market and market not in defi_protocols:
                    defi_protocols.append(market)

                # NFT detection: balance of exactly 1 or very small amounts
                # for non-fungible tokens
                if balance == 1:
                    nft_count += 1

            return {
                "unique_tokens": unique_tokens,
                "token_ids": token_ids,
                "defi_protocols": defi_protocols,
                "nft_count": nft_count,
            }

        except (Exception, ValueError, TypeError, KeyError) as exc:
            logger.warning("  Failed to fetch tokens for %s: %s", wallet_address, exc)
            return {"unique_tokens": 0, "token_ids": [], "defi_protocols": [], "nft_count": 0}

    async def _fetch_account_info(
        self, client: httpx.AsyncClient, wallet_address: str
    ) -> Dict[str, Any]:
        """Fetch account creation timestamp."""
        try:
            url = f"{self.base_url}/api/v1/accounts/{wallet_address}"
            resp = await client.get(url)
            resp.raise_for_status()
            data = resp.json()

            created_ts = data.get("created_timestamp")
            return {"created_timestamp": created_ts}

        except (Exception, ValueError, TypeError, KeyError) as exc:
            logger.warning("  Failed to fetch account info for %s: %s", wallet_address, exc)
            return {"created_timestamp": None}

    # ── Inference logic ──────────────────────────────────────────────────

    def _infer_level(self, raw: Dict[str, Any]) -> str:
        """
        Infer trader level from on-chain activity.

        Factors:
          - Transaction count (primary)
          - Wallet age (booster: +1 level if > 24 months)
          - Token diversity (booster: +1 level if > 10 tokens)
        """
        tx_count = raw.get("tx_count", 0)
        wallet_age = raw.get("wallet_age_months", 0)
        unique_tokens = raw.get("unique_tokens", 0)

        # Base level from tx count
        if tx_count < _LEVEL_TX_THRESHOLDS["beginner"]:
            base_score = 0  # beginner
        elif tx_count < _LEVEL_TX_THRESHOLDS["intermediate"]:
            base_score = 1  # intermediate
        else:
            base_score = 2  # expert

        # Boosters
        if wallet_age > 24:
            base_score = min(base_score + 1, 2)
        if unique_tokens > 10:
            base_score = min(base_score + 1, 2)

        levels = ["beginner", "intermediate", "expert"]
        return levels[min(base_score, 2)]

    def _infer_markets(self, raw: Dict[str, Any]) -> List[str]:
        """
        Infer preferred markets from token holdings.
        Always includes 'crypto' as base. Adds categories based on holdings.
        """
        markets = ["crypto"]  # Base — everyone on Hedera is in crypto

        defi_protocols = raw.get("defi_protocols", [])
        nft_count = raw.get("nft_count", 0)
        unique_tokens = raw.get("unique_tokens", 0)

        if "defi" in defi_protocols:
            markets.append("defi")
        if "stablecoins" in defi_protocols:
            markets.append("stablecoins")
        if nft_count > 0 or "nft" in defi_protocols:
            markets.append("nft")

        # High token diversity suggests altcoin interest
        if unique_tokens > 5:
            markets.append("altcoins")

        return list(dict.fromkeys(markets))  # Deduplicate while preserving order

    def _infer_risk_tolerance(self, raw: Dict[str, Any]) -> str:
        """
        Infer risk tolerance from total HBAR volume transferred.
        Uses conservative thresholds — it's better to underestimate
        than overestimate risk tolerance.
        """
        # Approximate USD volume: use a rough HBAR price (conservative)
        # In production, fetch live price — here we use $0.05 as floor
        hbar_price_usd = 0.05
        total_hbar = raw.get("total_hbar_transferred", 0)
        approx_usd = total_hbar * hbar_price_usd

        if approx_usd < _RISK_VOLUME_THRESHOLDS["conservative"]:
            return "conservative"
        elif approx_usd < _RISK_VOLUME_THRESHOLDS["medium"]:
            return "medium"
        else:
            return "aggressive"

    # ── MongoDB operations ───────────────────────────────────────────────

    async def _update_user_profile(
        self, wallet_address: str, profile_data: Dict[str, Any]
    ) -> bool:
        """
        Push wallet analysis profile update to NestJS via signed internal API.
        """
        try:
            timestamp = str(int(datetime.now(timezone.utc).timestamp() * 1000))
            payload = {
                "walletAddress": wallet_address,
                "traderLevel": profile_data["traderLevel"],
                "preferredMarkets": profile_data["preferredMarkets"],
                "riskTolerance": profile_data["riskTolerance"],
                "walletAnalysis": {
                    **profile_data["walletAnalysis"],
                    "analyzedAt": profile_data["walletAnalysis"]["analyzedAt"].isoformat(),
                },
            }

            message = self._build_internal_sync_message(timestamp, payload)
            secret = settings.wallet_analysis_internal_secret.strip()
            if not secret:
                logger.warning("  Wallet internal sync secret is empty — refusing unsigned profile sync")
                return False

            signature = hmac.new(
                secret.encode("utf-8"),
                message.encode("utf-8"),
                hashlib.sha256,
            ).hexdigest()

            headers = {
                "x-internal-timestamp": timestamp,
                "x-internal-signature": signature,
            }

            async with httpx.AsyncClient(timeout=8.0) as client:
                response = await client.post(
                    settings.wallet_profile_sync_url,
                    json=payload,
                    headers=headers,
                )
                response.raise_for_status()

            return bool(response.json().get("updated", True))

        except (Exception, ValueError, TypeError, KeyError) as exc:
            logger.error(
                " Failed to sync wallet profile to NestJS: %s", exc, exc_info=True
            )
            return False

    @staticmethod
    def _build_internal_sync_message(timestamp: str, payload: Dict[str, Any]) -> str:
        preferred_markets = ",".join(sorted([m.lower() for m in payload.get("preferredMarkets", [])]))
        wallet_analysis = payload.get("walletAnalysis", {})
        protocols = ",".join(sorted([p.lower() for p in wallet_analysis.get("defiProtocols", [])]))

        return "|".join([
            timestamp,
            str(payload.get("walletAddress", "")).lower(),
            str(payload.get("traderLevel", "")),
            preferred_markets,
            str(payload.get("riskTolerance", "")),
            str(wallet_analysis.get("analyzedAt", "")),
            str(wallet_analysis.get("txCount", 0)),
            protocols,
            str(wallet_analysis.get("tokenDiversity", 0)),
            str(wallet_analysis.get("totalVolumeUsd", 0)),
            str(wallet_analysis.get("walletAgeMonths", 0)),
            str(wallet_analysis.get("source", "")),
        ])

    async def _was_recently_analyzed(self, wallet_address: str) -> bool:
        """Check if this wallet was analyzed within the last hour."""
        try:
            users_collection = self.db.client[settings.mongo_db_name]["users"]
            user = await users_collection.find_one(
                {"walletAddress": wallet_address},
                {"walletAnalysis.analyzedAt": 1},
            )

            if not user:
                return False

            analysis = user.get("walletAnalysis")
            if not analysis:
                return False

            analyzed_at = analysis.get("analyzedAt")
            if not analyzed_at:
                return False

            if isinstance(analyzed_at, datetime):
                elapsed = (datetime.now(timezone.utc) - analyzed_at).total_seconds()
                return elapsed < _MIN_REANALYSIS_INTERVAL

            return False

        except Exception:
            return False  # On error, allow re-analysis

    # ── Helpers ──────────────────────────────────────────────────────────

    @staticmethod
    def _calc_wallet_age_months(created_timestamp: Optional[str]) -> int:
        """Calculate wallet age in months from Hedera consensus timestamp."""
        if not created_timestamp:
            return 0
        try:
            ts = float(str(created_timestamp).split(".")[0])
            created = datetime.fromtimestamp(ts, tz=timezone.utc)
            now = datetime.now(timezone.utc)
            delta = now - created
            return max(0, int(delta.days / 30.44))  # Average days per month
        except (ValueError, TypeError):
            return 0
