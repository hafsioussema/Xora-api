import { Injectable, Logger } from '@nestjs/common';
import { InjectModel } from '@nestjs/mongoose';
import { Model } from 'mongoose';
import { randomUUID } from 'crypto';
import {
  Client,
  AccountId,
  PrivateKey,
  TokenId,
  TransferTransaction,
  Hbar,
} from '@hashgraph/sdk';
import { HederaMirrorService } from './hedera-mirror.service';
import { ExchangeOrder, ExchangeOrderDocument } from './schemas/exchange-order.schema';
import { UsersService } from '../users/users.service';

export interface ExchangeQuote {
  direction: 'buy' | 'sell';
  inputAmount: number;
  inputCurrency: string;
  outputAmount: number;
  outputCurrency: string;
  rate: number;
  fee: number;
  expiresAt: string;
}

export interface ExchangeResult {
  success: boolean;
  orderId?: string;
  direction?: string;
  inputAmount?: number;
  outputAmount?: number;
  outboundTxId?: string;
  newBalance?: number;
  error?: string;
}

@Injectable()
export class ExchangeService {
  private readonly logger = new Logger(ExchangeService.name);

  // Configuration
  private readonly pcttTokenId: string;
  private readonly pcttDecimals: number;
  private readonly ratePcttPerHbar: number;
  private readonly feePercent: number;
  private readonly minBuyHbar: number;
  private readonly maxBuyHbar: number;
  private readonly minSellPctt: number;
  private readonly treasuryAccountId: string;
  private readonly treasuryPrivateKey: string;
  private readonly network: string;
  private readonly quoteValidityMs = 120_000; // 2 minutes

  constructor(
    @InjectModel(ExchangeOrder.name)
    private readonly orderModel: Model<ExchangeOrderDocument>,
    private readonly mirror: HederaMirrorService,
    private readonly usersService: UsersService,
  ) {
    this.pcttTokenId = process.env.PCTT_TOKEN_ID || process.env.HEDERA_TEST_TOKEN_ID || '0.0.8628580';
    this.pcttDecimals = parseInt(process.env.PCTT_DECIMALS || process.env.HEDERA_TEST_TOKEN_DECIMALS || '2', 10);
    this.ratePcttPerHbar = parseInt(process.env.PCTT_RATE_PER_HBAR || '100', 10);
    this.feePercent = parseFloat(process.env.PCTT_EXCHANGE_FEE_PERCENT || '0');
    this.minBuyHbar = parseFloat(process.env.PCTT_MIN_BUY_HBAR || '0.1');
    this.maxBuyHbar = parseFloat(process.env.PCTT_MAX_BUY_HBAR || '1000');
    this.minSellPctt = parseFloat(process.env.PCTT_MIN_SELL_PCTT || '10');
    this.treasuryAccountId = process.env.PCT_TREASURY_ACCOUNT_ID || process.env.HEDERA_OPERATOR_ID || '';
    this.treasuryPrivateKey = process.env.PCT_TREASURY_PRIVATE_KEY || process.env.HEDERA_OPERATOR_KEY || '';
    this.network = (process.env.HEDERA_NETWORK || 'testnet').toLowerCase();

    this.logger.log(`💱 Exchange initialized — PCTT ${this.pcttTokenId} | Rate: ${this.ratePcttPerHbar} PCTT/HBAR | Treasury: ${this.treasuryAccountId}`);
  }

  // ─── Quote ─────────────────────────────────────────────────

  getQuote(direction: 'buy' | 'sell', amount: number): ExchangeQuote {
    const expiresAt = new Date(Date.now() + this.quoteValidityMs).toISOString();

    if (direction === 'buy') {
      // User sends HBAR, receives PCTT
      const grossPctt = amount * this.ratePcttPerHbar;
      const fee = grossPctt * (this.feePercent / 100);
      const netPctt = Math.floor(grossPctt - fee);

      return {
        direction: 'buy',
        inputAmount: amount,
        inputCurrency: 'HBAR',
        outputAmount: netPctt,
        outputCurrency: 'PCTT',
        rate: this.ratePcttPerHbar,
        fee,
        expiresAt,
      };
    } else {
      // User sends PCTT, receives HBAR
      const grossHbar = amount / this.ratePcttPerHbar;
      const fee = grossHbar * (this.feePercent / 100);
      const netHbar = parseFloat((grossHbar - fee).toFixed(8));

      return {
        direction: 'sell',
        inputAmount: amount,
        inputCurrency: 'PCTT',
        outputAmount: netHbar,
        outputCurrency: 'HBAR',
        rate: this.ratePcttPerHbar,
        fee,
        expiresAt,
      };
    }
  }

  getRate(): { rate: number; tokenId: string; decimals: number; symbol: string } {
    return {
      rate: this.ratePcttPerHbar,
      tokenId: this.pcttTokenId,
      decimals: this.pcttDecimals,
      symbol: 'PCTT',
    };
  }

  // ─── Buy Flow: HBAR → PCTT ────────────────────────────────

  /**
   * Step 1: User has already sent HBAR to treasury via HashConnect.
   * Step 2: Backend verifies HBAR receipt on Mirror Node.
   * Step 3: Backend sends PCTT from treasury to user on-chain.
   */
  async confirmBuy(
    userId: string,
    userAccountId: string,
    hbarTxId: string,
    amountHbar: number,
  ): Promise<ExchangeResult> {
    this.logger.log(`💰 Buy confirmation: ${amountHbar} HBAR from ${userAccountId} | txId: ${hbarTxId}`);

    // Validate amount
    if (amountHbar < this.minBuyHbar || amountHbar > this.maxBuyHbar) {
      return { success: false, error: `Amount must be between ${this.minBuyHbar} and ${this.maxBuyHbar} HBAR` };
    }

    // Prevent double-processing
    const existingOrder = await this.orderModel.findOne({ inboundTxId: hbarTxId });
    if (existingOrder) {
      this.logger.warn(`⚠️ Duplicate txId detected: ${hbarTxId}`);
      if (existingOrder.status === 'completed') {
        return {
          success: true,
          orderId: existingOrder.orderId,
          direction: 'buy',
          inputAmount: existingOrder.amountHbar,
          outputAmount: existingOrder.amountPctt,
          outboundTxId: existingOrder.outboundTxId,
        };
      }
      return { success: false, error: 'This transaction is already being processed' };
    }

    // Calculate quote
    const quote = this.getQuote('buy', amountHbar);

    // Create order
    const order = await this.orderModel.create({
      orderId: randomUUID(),
      userId,
      userAccountId,
      direction: 'buy',
      amountHbar,
      amountPctt: quote.outputAmount,
      rate: quote.rate,
      fee: quote.fee,
      status: 'pending',
      inboundTxId: hbarTxId,
      expiresAt: new Date(Date.now() + 10 * 60 * 1000), // 10 min to complete
    });

    try {
      // Step 1: Verify HBAR payment on Mirror Node (with retry — mirror node has ~5s delay)
      const verified = await this.verifyWithRetry(
        () => this.mirror.verifyHbarTransfer(hbarTxId, amountHbar, this.treasuryAccountId),
        5,
        3000,
      );

      if (!verified.verified) {
        await this.orderModel.updateOne(
          { _id: order._id },
          { $set: { status: 'failed', error: `HBAR verification failed: ${verified.reason}` } },
        );
        return { success: false, error: `HBAR payment verification failed: ${verified.reason}` };
      }

      await this.orderModel.updateOne({ _id: order._id }, { $set: { status: 'payment_verified' } });
      this.logger.log(`✅ HBAR payment verified: ${amountHbar} HBAR`);

      // Step 2: Check token association
      const associated = await this.mirror.isTokenAssociated(userAccountId, this.pcttTokenId);
      if (!associated) {
        await this.orderModel.updateOne(
          { _id: order._id },
          { $set: { status: 'failed', error: 'User has not associated PCTT token' } },
        );
        return { success: false, error: 'You must associate the PCTT token before buying. Please associate token ' + this.pcttTokenId + ' in your wallet.' };
      }

      // Step 3: Transfer PCTT from treasury to user
      const pcttTxId = await this.transferPcttFromTreasury(userAccountId, quote.outputAmount);
      await this.orderModel.updateOne(
        { _id: order._id },
        { $set: { status: 'completed', outboundTxId: pcttTxId, completedAt: new Date() } },
      );


      this.logger.log(`✅ Buy complete: ${quote.outputAmount} PCTT → ${userAccountId} | txId: ${pcttTxId}`);

      return {
        success: true,
        orderId: order.orderId,
        direction: 'buy',
        inputAmount: amountHbar,
        outputAmount: quote.outputAmount,
        outboundTxId: pcttTxId,
      };
    } catch (error: any) {
      await this.orderModel.updateOne(
        { _id: order._id },
        { $set: { status: 'failed', error: error.message } },
      );
      this.logger.error(`❌ Buy failed: ${error.message}`);
      return { success: false, error: error.message };
    }
  }

  // ─── Sell Flow: PCTT → HBAR ───────────────────────────────

  /**
   * Step 1: Create a sell order (pending)
   */
  async initiateSell(
    userId: string,
    userAccountId: string,
    amountPctt: number,
  ): Promise<{ orderId: string; treasuryAccountId: string; pcttTokenId: string; amountPctt: number } | { error: string }> {
    if (amountPctt < this.minSellPctt) {
      return { error: `Minimum sell amount is ${this.minSellPctt} PCTT` };
    }

    // Check user has enough on-chain PCTT
    const onChainBalance = await this.mirror.getTokenBalance(userAccountId, this.pcttTokenId);
    if (onChainBalance < amountPctt) {
      return { error: `Insufficient on-chain PCTT balance: ${onChainBalance} available, ${amountPctt} required` };
    }

    const quote = this.getQuote('sell', amountPctt);
    const order = await this.orderModel.create({
      orderId: randomUUID(),
      userId,
      userAccountId,
      direction: 'sell',
      amountHbar: quote.outputAmount,
      amountPctt: amountPctt,
      rate: quote.rate,
      fee: quote.fee,
      status: 'pending',
      expiresAt: new Date(Date.now() + 10 * 60 * 1000),
    });

    return {
      orderId: order.orderId,
      treasuryAccountId: this.treasuryAccountId,
      pcttTokenId: this.pcttTokenId,
      amountPctt,
    };
  }

  /**
   * Step 2: User has sent PCTT to treasury. Verify and send HBAR back.
   */
  async confirmSell(
    userId: string,
    orderId: string,
    pcttTxId: string,
  ): Promise<ExchangeResult> {
    this.logger.log(`💸 Sell confirmation: orderId=${orderId} | pcttTxId=${pcttTxId}`);

    const order = await this.orderModel.findOne({ orderId, userId });
    if (!order) {
      return { success: false, error: 'Order not found' };
    }
    if (order.status !== 'pending') {
      return { success: false, error: `Order already ${order.status}` };
    }
    if (order.expiresAt && new Date() > order.expiresAt) {
      await this.orderModel.updateOne({ _id: order._id }, { $set: { status: 'expired' } });
      return { success: false, error: 'Order has expired' };
    }

    // Prevent double-processing
    const existingTx = await this.orderModel.findOne({ inboundTxId: pcttTxId });
    if (existingTx && existingTx.orderId !== orderId) {
      return { success: false, error: 'This transaction ID has already been used' };
    }

    await this.orderModel.updateOne({ _id: order._id }, { $set: { inboundTxId: pcttTxId } });

    try {
      // Step 1: Verify PCTT transfer to treasury on Mirror Node
      const rawPcttAmount = Math.round(order.amountPctt * Math.pow(10, this.pcttDecimals));
      const verified = await this.verifyWithRetry(
        () => this.mirror.verifyTokenTransfer(pcttTxId, this.pcttTokenId, rawPcttAmount, this.treasuryAccountId),
        5,
        3000,
      );

      if (!verified.verified) {
        await this.orderModel.updateOne(
          { _id: order._id },
          { $set: { status: 'failed', error: `PCTT verification failed: ${verified.reason}` } },
        );
        return { success: false, error: `PCTT payment verification failed: ${verified.reason}` };
      }

      await this.orderModel.updateOne({ _id: order._id }, { $set: { status: 'payment_verified' } });
      this.logger.log(`✅ PCTT payment verified: ${order.amountPctt} PCTT`);

      // Step 2: Check treasury has enough HBAR
      const treasuryHbar = await this.mirror.getHbarBalance(this.treasuryAccountId);
      if (treasuryHbar < order.amountHbar + 1) { // +1 HBAR buffer for fees
        await this.orderModel.updateOne(
          { _id: order._id },
          { $set: { status: 'failed', error: 'Treasury has insufficient HBAR' } },
        );
        return { success: false, error: 'Exchange temporarily unavailable — insufficient liquidity' };
      }

      // Step 3: Send HBAR from treasury to user
      const hbarTxId = await this.transferHbarFromTreasury(order.userAccountId, order.amountHbar);
      await this.orderModel.updateOne(
        { _id: order._id },
        { $set: { status: 'completed', outboundTxId: hbarTxId, completedAt: new Date() } },
      );


      this.logger.log(`✅ Sell complete: ${order.amountHbar} HBAR → ${order.userAccountId} | txId: ${hbarTxId}`);

      return {
        success: true,
        orderId: order.orderId,
        direction: 'sell',
        inputAmount: order.amountPctt,
        outputAmount: order.amountHbar,
        outboundTxId: hbarTxId,
      };
    } catch (error: any) {
      await this.orderModel.updateOne(
        { _id: order._id },
        { $set: { status: 'failed', error: error.message } },
      );
      this.logger.error(`❌ Sell failed: ${error.message}`);
      return { success: false, error: error.message };
    }
  }

  // ─── On-Chain Balance ─────────────────────────────────────

  async getOnChainBalance(accountId: string): Promise<{
    pcttBalance: number;
    hbarBalance: number;
    tokenId: string;
    isAssociated: boolean;
  }> {
    const [rawPcttBalance, hbarBalance, isAssociated] = await Promise.all([
      this.mirror.getTokenBalance(accountId, this.pcttTokenId),
      this.mirror.getHbarBalance(accountId),
      this.mirror.isTokenAssociated(accountId, this.pcttTokenId),
    ]);

    const pcttBalance = rawPcttBalance / Math.pow(10, this.pcttDecimals);

    return {
      pcttBalance,
      hbarBalance,
      tokenId: this.pcttTokenId,
      isAssociated,
    };
  }

  // ─── Order History ────────────────────────────────────────

  async getOrderHistory(userId: string, limit = 20): Promise<ExchangeOrderDocument[]> {
    return this.orderModel
      .find({ userId })
      .sort({ createdAt: -1 })
      .limit(limit)
      .exec();
  }

  // ─── Hedera On-Chain Transfers ────────────────────────────

  /**
   * Transfer PCTT tokens from treasury to a user account.
   * Signed by the treasury operator key.
   */
  private async transferPcttFromTreasury(toAccountId: string, amount: number): Promise<string> {
    const client = this.getHederaClient();

    try {
      const rawAmount = Math.round(amount * Math.pow(10, this.pcttDecimals));
      const tx = new TransferTransaction()
        .addTokenTransfer(
          TokenId.fromString(this.pcttTokenId),
          AccountId.fromString(this.treasuryAccountId),
          -rawAmount,
        )
        .addTokenTransfer(
          TokenId.fromString(this.pcttTokenId),
          AccountId.fromString(toAccountId),
          rawAmount,
        )
        .setMaxTransactionFee(new Hbar(5));

      const response = await tx.execute(client);
      const receipt = await response.getReceipt(client);

      if (receipt.status.toString() !== 'SUCCESS') {
        throw new Error(`PCTT transfer failed: ${receipt.status.toString()}`);
      }

      const txId = response.transactionId.toString();
      this.logger.log(`✅ PCTT transfer: ${amount} PCTT → ${toAccountId} | txId: ${txId}`);
      return txId;
    } finally {
      client.close();
    }
  }

  /**
   * Transfer HBAR from treasury to a user account.
   * Signed by the treasury operator key.
   */
  private async transferHbarFromTreasury(toAccountId: string, amountHbar: number): Promise<string> {
    const client = this.getHederaClient();

    try {
      const tx = new TransferTransaction()
        .addHbarTransfer(AccountId.fromString(this.treasuryAccountId), new Hbar(-amountHbar))
        .addHbarTransfer(AccountId.fromString(toAccountId), new Hbar(amountHbar))
        .setMaxTransactionFee(new Hbar(1));

      const response = await tx.execute(client);
      const receipt = await response.getReceipt(client);

      if (receipt.status.toString() !== 'SUCCESS') {
        throw new Error(`HBAR transfer failed: ${receipt.status.toString()}`);
      }

      const txId = response.transactionId.toString();
      this.logger.log(`✅ HBAR transfer: ${amountHbar} HBAR → ${toAccountId} | txId: ${txId}`);
      return txId;
    } finally {
      client.close();
    }
  }

  private getHederaClient(): Client {
    if (!this.treasuryAccountId || !this.treasuryPrivateKey) {
      throw new Error('Treasury account not configured');
    }

    const key = this.treasuryPrivateKey.startsWith('0x')
      ? this.treasuryPrivateKey.slice(2)
      : this.treasuryPrivateKey;

    const client =
      this.network === 'mainnet'
        ? Client.forMainnet()
        : Client.forTestnet();

    let privateKey: PrivateKey;
    try {
      privateKey = PrivateKey.fromStringECDSA(key);
    } catch {
      try {
        privateKey = PrivateKey.fromStringED25519(key);
      } catch {
        privateKey = PrivateKey.fromString(key);
      }
    }

    client.setOperator(AccountId.fromString(this.treasuryAccountId), privateKey);
    return client;
  }

  // ─── Retry Helper ─────────────────────────────────────────

  private async verifyWithRetry(
    fn: () => Promise<{ verified: boolean; reason?: string }>,
    maxRetries: number,
    delayMs: number,
  ): Promise<{ verified: boolean; reason?: string }> {
    for (let attempt = 1; attempt <= maxRetries; attempt++) {
      const result = await fn();
      if (result.verified) return result;

      if (attempt < maxRetries) {
        this.logger.log(`⏳ Verification attempt ${attempt}/${maxRetries} — retrying in ${delayMs}ms...`);
        await new Promise((res) => setTimeout(res, delayMs));
      } else {
        return result;
      }
    }
    return { verified: false, reason: 'Max retries exceeded' };
  }
}
