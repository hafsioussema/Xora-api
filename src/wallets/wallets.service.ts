import { Injectable } from '@nestjs/common';
import { InjectModel } from '@nestjs/mongoose';
import { Model, Types } from 'mongoose';
import { Wallet, WalletDocument, ChainType } from './schemas/wallet.schema';
import { randomBytes } from 'crypto';
import { SiweMessage } from 'siwe';
import * as https from 'https';
import { PublicKey } from '@hashgraph/sdk';

/**
 * Wallets Service
 * Manages multiple blockchain wallets per user
 */
@Injectable()
export class WalletsService {
  constructor(
    @InjectModel(Wallet.name) private walletModel: Model<WalletDocument>,
  ) { }

  private getMirrorNodeBaseUrl(): string {
    if (process.env.HEDERA_MIRROR_NODE_URL) {
      return process.env.HEDERA_MIRROR_NODE_URL;
    }

    const network = (process.env.HEDERA_NETWORK || '').toLowerCase();
    if (network === 'testnet') {
      return 'https://testnet.mirrornode.hedera.com';
    }
    if (network === 'previewnet') {
      return 'https://previewnet.mirrornode.hedera.com';
    }

    if (process.env.NODE_ENV !== 'production') {
      return 'https://testnet.mirrornode.hedera.com';
    }

    return 'https://mainnet-public.mirrornode.hedera.com';
  }

  private async fetchMirrorNodeAccount(accountId: string): Promise<any> {
    const url = `${this.getMirrorNodeBaseUrl()}/api/v1/accounts/${accountId}`;

    return new Promise((resolve, reject) => {
      https
        .get(url, (res) => {
          let data = '';
          res.on('data', (chunk) => {
            data += chunk;
          });
          res.on('end', () => {
            if (res.statusCode && res.statusCode >= 400) {
              reject(new Error(`Mirror node error: ${res.statusCode}`));
              return;
            }
            try {
              resolve(JSON.parse(data));
            } catch (error) {
              reject(new Error('Invalid mirror node response'));
            }
          });
        })
        .on('error', (error) => reject(error));
    });
  }

  private extractHederaAccountId(message: string): string | null {
    const match = message.match(/\b\d+\.\d+\.\d+\b/);
    return match ? match[0] : null;
  }

  private parsePublicKey(keyValue: string): PublicKey {
    const trimmed = keyValue.trim();

    if (trimmed.startsWith('0x')) {
      return PublicKey.fromBytes(Buffer.from(trimmed.slice(2), 'hex'));
    }

    if (/^[0-9a-fA-F]+$/.test(trimmed)) {
      return PublicKey.fromBytes(Buffer.from(trimmed, 'hex'));
    }

    try {
      const base64Bytes = Buffer.from(trimmed, 'base64');
      if (base64Bytes.length > 0) {
        return PublicKey.fromBytes(base64Bytes);
      }
    } catch (error) {
      // Ignore and try string parsing below
    }

    return PublicKey.fromString(trimmed);
  }

  private decodeSignature(signature: string): Buffer {
    const trimmed = signature.trim();

    if (trimmed.startsWith('0x')) {
      return Buffer.from(trimmed.slice(2), 'hex');
    }

    if (/^[0-9a-fA-F]+$/.test(trimmed)) {
      return Buffer.from(trimmed, 'hex');
    }

    return Buffer.from(trimmed, 'base64');
  }

  private prefixHederaMessage(message: string): string {
    return `\x19Hedera Signed Message:\n${message.length}${message}`;
  }

  private async verifyHederaSignature(wallet: WalletDocument, message: string, signature: string): Promise<void> {
    if (!message.includes(wallet.address)) {
      throw new Error('Message does not reference wallet address');
    }

    if (!wallet.nonce || !message.includes(wallet.nonce)) {
      throw new Error('Invalid or expired nonce');
    }

    if (!wallet.nonceExpiresAt || wallet.nonceExpiresAt < new Date()) {
      throw new Error('Nonce expired');
    }

    const accountId = wallet.address;
    const accountData = await this.fetchMirrorNodeAccount(accountId);

    const keyValue =
      accountData?.key?.key ||
      accountData?.key?.ed25519 ||
      accountData?.key?.ecdsa_secp256k1 ||
      accountData?.key?.public_key ||
      accountData?.key;

    if (!keyValue || typeof keyValue !== 'string') {
      throw new Error('Unable to resolve Hedera public key');
    }

    const publicKey = this.parsePublicKey(keyValue);
    const messageBytes = Buffer.from(message, 'utf8');
    const prefixedMessageBytes = Buffer.from(this.prefixHederaMessage(message), 'utf8');
    const signatureBytes = this.decodeSignature(signature);

    const isValid =
      publicKey.verify(prefixedMessageBytes, signatureBytes) ||
      publicKey.verify(messageBytes, signatureBytes);
    if (!isValid) {
      throw new Error('Invalid signature');
    }

    wallet.nonce = null;
    wallet.nonceExpiresAt = null;
    wallet.lastUsedAt = new Date();
  }

  /**
   * Get all wallets for a user
   */
  async findAllByUserId(userId: string): Promise<WalletDocument[]> {
    return this.walletModel
      .find({ userId: new Types.ObjectId(userId) })
      .sort({ isPrimary: -1, createdAt: 1 })
      .exec();
  }

  /**
   * Get primary wallet for a user
   */
  async findPrimaryWallet(userId: string): Promise<WalletDocument | null> {
    return this.walletModel
      .findOne({
        userId: new Types.ObjectId(userId),
        isPrimary: true
      })
      .exec();
  }

  /**
   * Find wallet by address (global lookup)
   */
  async findByAddress(address: string): Promise<WalletDocument | null> {
    return this.walletModel
      .findOne({ address: address.toLowerCase() })
      .exec();
  }

  /**
   * Find wallet by ID
   */
  async findById(walletId: string): Promise<WalletDocument | null> {
    return this.walletModel.findById(walletId).exec();
  }

  /**
   * Create a new wallet connection (unverified initially)
   */
  async createWallet(
    userId: string,
    address: string,
    chainType: ChainType,
    label?: string,
  ): Promise<WalletDocument> {
    const normalizedAddress = address.toLowerCase();

    // Check if wallet already exists for ANY user
    const existingWallet = await this.findByAddress(normalizedAddress);
    if (existingWallet) {
      throw new Error('Wallet address already linked to an account');
    }

    // Check if user already has wallets
    const userWallets = await this.findAllByUserId(userId);
    const isFirstWallet = userWallets.length === 0;

    // Create wallet
    const wallet = new this.walletModel({
      userId: new Types.ObjectId(userId),
      address: normalizedAddress,
      chainType,
      isPrimary: isFirstWallet, // First wallet is automatically primary
      isVerified: false,
      label: label || null,
    });

    return wallet.save();
  }

  /**
   * Generate nonce for wallet verification
   */
  async generateNonceForWallet(walletId: string): Promise<{ nonce: string; wallet: WalletDocument }> {
    const wallet = await this.findById(walletId);
    if (!wallet) {
      throw new Error('Wallet not found');
    }

    const nonce = randomBytes(16).toString('hex');
    const expiresAt = new Date(Date.now() + 10 * 60 * 1000); // 10 minutes

    wallet.nonce = nonce;
    wallet.nonceExpiresAt = expiresAt;
    await wallet.save();

    return { nonce, wallet };
  }

  /**
   * Generate nonce for login (wallet already verified)
   */
  async generateLoginNonce(address: string): Promise<{ nonce: string; wallet: WalletDocument }> {
    const wallet = await this.findByAddress(address);
    if (!wallet) {
      throw new Error('Wallet not found or not linked to any account');
    }

    if (!wallet.isVerified) {
      throw new Error('Wallet not verified. Please verify your wallet first.');
    }

    const nonce = randomBytes(16).toString('hex');
    const expiresAt = new Date(Date.now() + 10 * 60 * 1000);

    wallet.nonce = nonce;
    wallet.nonceExpiresAt = expiresAt;
    await wallet.save();

    return { nonce, wallet };
  }

  /**
   * Verify login signature (SIWE for EVM). Wallet must already be verified.
   */
  async verifyLoginSignature(message: string, signature: string): Promise<WalletDocument> {
    let siweMessage: SiweMessage | null = null;

    try {
      siweMessage = new SiweMessage(message);
    } catch (error) {
      siweMessage = null;
    }

    if (siweMessage) {
      const fields = await siweMessage.verify({ signature });

      if (!fields.success) {
        throw new Error('Invalid signature');
      }

      const walletAddress = siweMessage.address.toLowerCase();
      const wallet = await this.findByAddress(walletAddress);

      if (!wallet) {
        throw new Error('Wallet not linked to any account');
      }

      if (!wallet.isVerified) {
        throw new Error('Wallet not verified. Please verify your wallet first.');
      }

      if (!wallet.nonce || siweMessage.nonce !== wallet.nonce) {
        throw new Error('Invalid or expired nonce');
      }

      if (!wallet.nonceExpiresAt || wallet.nonceExpiresAt < new Date()) {
        throw new Error('Nonce expired');
      }

      wallet.nonce = null;
      wallet.nonceExpiresAt = null;
      wallet.lastUsedAt = new Date();

      return wallet.save();
    }

    const accountId = this.extractHederaAccountId(message);
    if (!accountId) {
      throw new Error('Unable to determine wallet address from message');
    }

    const wallet = await this.findByAddress(accountId);
    if (!wallet) {
      throw new Error('Wallet not linked to any account');
    }

    if (!wallet.isVerified) {
      throw new Error('Wallet not verified. Please verify your wallet first.');
    }

    if (wallet.chainType !== ChainType.HEDERA) {
      throw new Error('Wallet chain type does not match Hedera signature');
    }

    await this.verifyHederaSignature(wallet, message, signature);
    return wallet.save();
  }

  /**
   * Verify wallet signature (SIWE for Ethereum, custom for Hedera)
   */
  async verifyWalletSignature(
    walletId: string,
    message: string,
    signature: string,
  ): Promise<WalletDocument> {
    const wallet = await this.findById(walletId);
    if (!wallet) {
      throw new Error('Wallet not found');
    }

    // Verify signature based on chain type
    if (wallet.chainType === ChainType.ETHEREUM ||
      wallet.chainType === ChainType.POLYGON ||
      wallet.chainType === ChainType.BSC) {
      // SIWE verification for EVM chains
      const siweMessage = new SiweMessage(message);
      const fields = await siweMessage.verify({ signature });

      if (!fields.success) {
        throw new Error('Invalid signature');
      }

      // Verify address matches
      if (siweMessage.address.toLowerCase() !== wallet.address) {
        throw new Error('Signature address does not match wallet address');
      }

      // Verify nonce
      if (siweMessage.nonce !== wallet.nonce) {
        throw new Error('Invalid or expired nonce');
      }
    } else if (wallet.chainType === ChainType.HEDERA) {
      await this.verifyHederaSignature(wallet, message, signature);
    }

    // Check nonce expiration for EVM flows (Hedera verification already consumes nonce)
    if (wallet.chainType !== ChainType.HEDERA) {
      if (!wallet.nonceExpiresAt || wallet.nonceExpiresAt < new Date()) {
        throw new Error('Nonce expired');
      }
    }

    // Mark wallet as verified
    wallet.isVerified = true;
    wallet.verifiedAt = new Date();
    wallet.nonce = null;
    wallet.nonceExpiresAt = null;
    wallet.lastUsedAt = new Date();

    return wallet.save();
  }

  /**
   * Set a wallet as primary
   */
  async setPrimaryWallet(userId: string, walletId: string): Promise<WalletDocument> {
    const session = await this.walletModel.startSession();
    session.startTransaction();

    try {
      // Verify wallet belongs to user
      const wallet = await this.walletModel.findOne({
        _id: walletId,
        userId: new Types.ObjectId(userId),
      }).session(session);

      if (!wallet) {
        throw new Error('Wallet not found or does not belong to user');
      }

      if (!wallet.isVerified) {
        throw new Error('Cannot set unverified wallet as primary');
      }

      // Remove primary status from all user's wallets
      await this.walletModel.updateMany(
        { userId: new Types.ObjectId(userId) },
        { isPrimary: false },
        { session },
      );

      // Set this wallet as primary
      wallet.isPrimary = true;
      wallet.lastUsedAt = new Date();
      await wallet.save({ session });

      await session.commitTransaction();
      return wallet;
    } catch (error) {
      await session.abortTransaction();
      throw error;
    } finally {
      await session.endSession();
    }
  }

  /**
   * Remove a wallet
   */
  async removeWallet(userId: string, walletId: string): Promise<void> {
    const wallet = await this.walletModel.findOne({
      _id: walletId,
      userId: new Types.ObjectId(userId),
    });

    if (!wallet) {
      throw new Error('Wallet not found or does not belong to user');
    }

    if (wallet.isPrimary) {
      // Check if user has other wallets
      const userWallets = await this.findAllByUserId(userId);
      const remainingWallets = userWallets.filter(w => w.id !== walletId && w._id.toString() !== walletId);

      if (remainingWallets.length > 0) {
        // Automatically set the most recently used (or first available) as primary
        // findAllByUserId sorts by isPrimary descending, then createdAt ascending
        // So just pick the first one from the filtered list
        const newPrimary = remainingWallets[0];
        newPrimary.isPrimary = true;
        await newPrimary.save();
      }
    }

    await this.walletModel.deleteOne({ _id: walletId });
  }

  /**
   * Update wallet label
   */
  async updateWalletLabel(userId: string, walletId: string, label: string): Promise<WalletDocument> {
    const wallet = await this.walletModel.findOne({
      _id: walletId,
      userId: new Types.ObjectId(userId),
    });

    if (!wallet) {
      throw new Error('Wallet not found or does not belong to user');
    }

    wallet.label = label;
    return wallet.save();
  }

  /**
   * Update last used timestamp
   */
  async updateLastUsed(walletId: string): Promise<void> {
    await this.walletModel.updateOne(
      { _id: walletId },
      { lastUsedAt: new Date() },
    );
  }

  /**
   * Format wallet for response (exclude sensitive data)
   */
  formatWalletResponse(wallet: WalletDocument) {
    return {
      id: wallet._id.toString(),
      address: wallet.address,
      chainType: wallet.chainType,
      isPrimary: wallet.isPrimary,
      isVerified: wallet.isVerified,
      verifiedAt: wallet.verifiedAt,
      label: wallet.label,
      createdAt: wallet.createdAt,
      updatedAt: wallet.updatedAt,
    };
  }
}
