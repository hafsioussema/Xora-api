import { Injectable, Logger } from '@nestjs/common';

/**
 * Hedera Mirror Node Service
 * Verifies on-chain transactions and queries token balances
 * via the public Mirror Node REST API.
 */
@Injectable()
export class HederaMirrorService {
  private readonly logger = new Logger(HederaMirrorService.name);
  private readonly mirrorBaseUrl: string;

  constructor() {
    const network = (process.env.HEDERA_NETWORK || 'testnet').toLowerCase();
    this.mirrorBaseUrl =
      network === 'mainnet'
        ? 'https://mainnet-public.mirrornode.hedera.com'
        : 'https://testnet.mirrornode.hedera.com';
  }

  // ─── Transaction Verification ──────────────────────────────

  /**
   * Verify an HBAR transfer on-chain.
   * Returns true only if the transaction:
   *  - exists and succeeded
   *  - includes a credit of >= expectedAmount (tinybars) to expectedReceiver
   */
  async verifyHbarTransfer(
    txId: string,
    expectedAmountHbar: number,
    expectedReceiver: string,
  ): Promise<{ verified: boolean; reason?: string }> {
    try {
      const normalizedTxId = this.normalizeTxId(txId);
      const url = `${this.mirrorBaseUrl}/api/v1/transactions/${normalizedTxId}`;
      this.logger.log(`🔍 Verifying HBAR transfer: ${url}`);

      const res = await fetch(url);
      if (!res.ok) {
        return { verified: false, reason: `Mirror node returned ${res.status}` };
      }

      const data = await res.json();
      const txList = data.transactions || [data];
      const tx = txList[0];

      if (!tx || tx.result !== 'SUCCESS') {
        return { verified: false, reason: `Transaction status: ${tx?.result || 'NOT_FOUND'}` };
      }

      // Check transfers for HBAR credit to the expected receiver
      const expectedTinybars = Math.round(expectedAmountHbar * 1e8);
      const transfers: Array<{ account: string; amount: number }> = tx.transfers || [];
      const receiverCredit = transfers.find(
        (t) => t.account === expectedReceiver && t.amount >= expectedTinybars,
      );

      if (!receiverCredit) {
        return {
          verified: false,
          reason: `No HBAR credit ≥ ${expectedAmountHbar} to ${expectedReceiver}`,
        };
      }

      return { verified: true };
    } catch (error: any) {
      this.logger.error(`❌ HBAR verification failed: ${error.message}`);
      return { verified: false, reason: error.message };
    }
  }

  /**
   * Verify a token transfer on-chain.
   * Returns true if the transaction transferred >= expectedAmount of the given tokenId
   * as a credit to the expectedReceiver.
   */
  async verifyTokenTransfer(
    txId: string,
    tokenId: string,
    expectedAmount: number,
    expectedReceiver: string,
  ): Promise<{ verified: boolean; reason?: string }> {
    try {
      const normalizedTxId = this.normalizeTxId(txId);
      const url = `${this.mirrorBaseUrl}/api/v1/transactions/${normalizedTxId}`;
      this.logger.log(`🔍 Verifying token transfer: ${url}`);

      const res = await fetch(url);
      if (!res.ok) {
        return { verified: false, reason: `Mirror node returned ${res.status}` };
      }

      const data = await res.json();
      const txList = data.transactions || [data];
      const tx = txList[0];

      if (!tx || tx.result !== 'SUCCESS') {
        return { verified: false, reason: `Transaction status: ${tx?.result || 'NOT_FOUND'}` };
      }

      const tokenTransfers: Array<{ token_id: string; account: string; amount: number }> =
        tx.token_transfers || [];

      const credit = tokenTransfers.find(
        (t) => t.token_id === tokenId && t.account === expectedReceiver && t.amount >= expectedAmount,
      );

      if (!credit) {
        return {
          verified: false,
          reason: `No token credit ≥ ${expectedAmount} of ${tokenId} to ${expectedReceiver}`,
        };
      }

      return { verified: true };
    } catch (error: any) {
      this.logger.error(`❌ Token verification failed: ${error.message}`);
      return { verified: false, reason: error.message };
    }
  }

  // ─── Balance Queries ───────────────────────────────────────

  /**
   * Get the on-chain balance of a specific HTS token for an account.
   * Returns the raw token amount (respecting decimals stored on-chain).
   */
  async getTokenBalance(accountId: string, tokenId: string): Promise<number> {
    try {
      const url = `${this.mirrorBaseUrl}/api/v1/accounts/${accountId}/tokens?token.id=${tokenId}`;
      const res = await fetch(url);
      if (!res.ok) return 0;

      const data = await res.json();
      const tokenEntry = (data.tokens || []).find(
        (t: any) => t.token_id === tokenId,
      );
      return tokenEntry ? Number(tokenEntry.balance) : 0;
    } catch (error: any) {
      this.logger.error(`❌ getTokenBalance failed: ${error.message}`);
      return 0;
    }
  }

  /**
   * Get the current allowance for a specific spender to spend the owner's tokens.
   */
  async getTokenAllowance(ownerId: string, spenderId: string, tokenId: string): Promise<number> {
    try {
      const url = `${this.mirrorBaseUrl}/api/v1/accounts/${ownerId}/allowances/tokens?token.id=${tokenId}`;
      const res = await fetch(url);
      if (!res.ok) return 0;

      const data = await res.json();
      const allowanceEntry = (data.allowances || []).find(
        (a: any) => a.token_id === tokenId && a.spender === spenderId,
      );
      return allowanceEntry ? Number(allowanceEntry.amount) : 0;
    } catch (error: any) {
      this.logger.error(`❌ getTokenAllowance failed: ${error.message}`);
      return 0;
    }
  }

  /**
   * Get HBAR balance for an account (in HBAR, not tinybars).
   */
  async getHbarBalance(accountId: string): Promise<number> {
    try {
      const url = `${this.mirrorBaseUrl}/api/v1/accounts/${accountId}`;
      const res = await fetch(url);
      if (!res.ok) return 0;

      const data = await res.json();
      return Number(data.balance?.balance || 0) / 1e8;
    } catch (error: any) {
      this.logger.error(`❌ getHbarBalance failed: ${error.message}`);
      return 0;
    }
  }

  /**
   * Check if an account has associated a specific token.
   */
  async isTokenAssociated(accountId: string, tokenId: string): Promise<boolean> {
    try {
      const url = `${this.mirrorBaseUrl}/api/v1/accounts/${accountId}/tokens?token.id=${tokenId}`;
      const res = await fetch(url);
      if (!res.ok) return false;

      const data = await res.json();
      return (data.tokens || []).some((t: any) => t.token_id === tokenId);
    } catch {
      return false;
    }
  }

  // ─── Utilities ─────────────────────────────────────────────

  /**
   * Normalize a Hedera transaction ID to the format expected by the Mirror Node.
   * Input formats:
   *  - "0.0.12345@1234567890.123456789"
   *  - "0.0.12345-1234567890-123456789"
   * Output: "0.0.12345-1234567890-123456789"
   */
  private normalizeTxId(txId: string): string {
    const parts = txId.split('@');
    if (parts.length === 2) {
      return `${parts[0]}-${parts[1].replace('.', '-')}`;
    }
    return txId;
  }
}
