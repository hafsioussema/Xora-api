import { BadRequestException, Injectable, Logger } from '@nestjs/common';
import { InjectModel } from '@nestjs/mongoose';
import { Model } from 'mongoose';
import * as bcrypt from 'bcryptjs';
import { Types } from 'mongoose';
import { User, UserDocument } from './schemas/user.schema';
import { CreateUserDto, UpdateUserDto } from './dto/user.dto';

type HederaResolutionSource = 'hederaAccountId' | 'walletAddress' | 'none';

interface HederaAccountResolution {
  accountId: string | null;
  source: HederaResolutionSource;
  reason?: string;
}

/**
 * Service utilisateur
 * Gère les opérations CRUD et les interactions avec la base de données
 */
@Injectable()
export class UsersService {
  private readonly logger = new Logger(UsersService.name);
  /** Serialize PCTT allowance pulls / treasury refunds per billing key (userId or wallet). */
  private readonly pcttBillingChains = new Map<string, Promise<unknown>>();

  constructor(@InjectModel(User.name) private userModel: Model<UserDocument>) { }

  /**
   * Créer un nouvel utilisateur
   */
  async create(createUserDto: CreateUserDto): Promise<UserDocument> {
    // Hasher le mot de passe avant de le stocker (si fourni)
    const userWithHashedPassword = createUserDto.password
      ? {
        ...createUserDto,
        password: await bcrypt.hash(createUserDto.password, 10),
      }
      : createUserDto;

    const newUser = new this.userModel(userWithHashedPassword);
    return newUser.save();
  }

  /**
   * Trouver un utilisateur par email
   */
  async findByEmail(email: string): Promise<UserDocument | null> {
    return this.userModel.findOne({ email: email.toLowerCase() });
  }

  /**
   * Trouver un utilisateur par ID
   */
  async findById(id: string): Promise<UserDocument | null> {
    const user = await this.userModel.findById(id);
    if (user) {
    }
    return user;
  }

  /**
   * Trouver tous les utilisateurs
   */
  async findAll(): Promise<UserDocument[]> {
    return this.userModel.find({ isActive: true });
  }

  /**
   * Mettre à jour le profil utilisateur
   */
  async updateProfile(
    id: string,
    updateUserDto: UpdateUserDto,
  ): Promise<UserDocument> {
    return this.userModel.findByIdAndUpdate(id, updateUserDto, {
      new: true,
    });
  }



  /**
   * Mettre à jour le refresh token
   */
  async updateRefreshToken(
    id: string,
    refreshToken: string,
  ): Promise<UserDocument> {
    return this.userModel.findByIdAndUpdate(
      id,
      { refreshToken },
      { new: true },
    );
  }

  /**
   * Mettre à jour la date du dernier login
   */
  async updateLastLogin(id: string): Promise<UserDocument> {
    return this.userModel.findByIdAndUpdate(
      id,
      { lastLogin: new Date() },
      { new: true },
    );
  }

  /**
   * Incrémenter de manière atomique le compteur de sessions utilisateur.
   */
  async incrementSessionCount(id: string): Promise<UserDocument | null> {
    return this.userModel.findByIdAndUpdate(
      id,
      {
        $inc: { sessionCount: 1 },
        $set: { lastLogin: new Date() },
      },
      { new: true },
    );
  }

  /**
   * Supprimer un utilisateur (soft delete)
   */
  async softDelete(id: string): Promise<UserDocument> {
    return this.userModel.findByIdAndUpdate(
      id,
      { isActive: false },
      { new: true },
    );
  }

  /**
   * Vérifier si un utilisateur existe
   */
  async userExists(email: string): Promise<boolean> {
    const user = await this.findByEmail(email);
    return !!user;
  }

  /**
   * Trouver un utilisateur par adresse wallet
   */
  async findByWalletAddress(walletAddress: string): Promise<UserDocument | null> {
    return this.userModel.findOne({
      walletAddress: walletAddress.toLowerCase()
    });
  }

  async findByHederaAccountId(accountId: string): Promise<UserDocument | null> {
    const normalized = this.normalizeHederaAccountId(accountId);
    if (!normalized) {
      return null;
    }
    return this.userModel.findOne({ hederaAccountId: normalized });
  }

  private isHederaAccountId(value: string | null | undefined): boolean {
    if (!value) return false;
    return /^\d+\.\d+\.\d+$/.test(String(value).trim());
  }

  private normalizeHederaAccountId(value: string | null | undefined): string | null {
    if (!value) return null;
    const trimmed = String(value).trim();
    return this.isHederaAccountId(trimmed) ? trimmed : null;
  }

  private normalizeHederaNetwork(
    value: string | null | undefined,
  ): 'mainnet' | 'testnet' | 'previewnet' | null {
    if (!value) return null;
    const normalized = String(value).trim().toLowerCase();
    if (normalized === 'mainnet' || normalized === 'testnet' || normalized === 'previewnet') {
      return normalized;
    }
    return null;
  }

  private detectWalletAddressKind(value: string | null | undefined): 'hedera' | 'evm_or_other' | 'none' {
    if (!value) return 'none';
    return this.isHederaAccountId(value) ? 'hedera' : 'evm_or_other';
  }

  private maskAccountRef(value: string | null | undefined): string {
    if (!value) return 'none';
    const str = String(value);
    if (str.length <= 8) return str;
    return `${str.slice(0, 5)}...${str.slice(-3)}`;
  }

  private getMissingHederaBillingMessage(): string {
    return 'Hedera account not linked for billing. Connect HashPack to link your Hedera account (0.0.x) and try again.';
  }

  private resolveHederaAccountForUser(
    user: Pick<UserDocument, '_id' | 'walletAddress' | 'hederaAccountId'> | null | undefined,
  ): HederaAccountResolution {
    if (!user) {
      return { accountId: null, source: 'none', reason: 'user_not_found' };
    }

    const fromDedicatedField = this.normalizeHederaAccountId(user.hederaAccountId ?? null);
    if (fromDedicatedField) {
      return { accountId: fromDedicatedField, source: 'hederaAccountId' };
    }

    if (user.hederaAccountId) {
      return { accountId: null, source: 'none', reason: 'invalid_hedera_account_id_field' };
    }

    const fromLegacyWallet = this.normalizeHederaAccountId(user.walletAddress ?? null);
    if (fromLegacyWallet) {
      return { accountId: fromLegacyWallet, source: 'walletAddress' };
    }

    if (user.walletAddress) {
      return { accountId: null, source: 'none', reason: 'wallet_address_not_hedera_format' };
    }

    return { accountId: null, source: 'none', reason: 'wallet_not_linked' };
  }

  async resolvePcttBillingAccountByUserId(
    userId: string,
    options: { throwOnMissing?: boolean; context?: string } = {},
  ): Promise<HederaAccountResolution> {
    const context = options.context || 'pctt-billing';
    const user = await this.findById(userId);
    const resolution = this.resolveHederaAccountForUser(user);

    if (resolution.accountId) {
      this.logger.debug(
        `[PCTT][${context}] Hedera account resolved for user ${userId}: source=${resolution.source} account=${this.maskAccountRef(resolution.accountId)}`,
      );
      return resolution;
    }

    const walletKind = this.detectWalletAddressKind(user?.walletAddress ?? null);
    const hasDedicatedHedera = !!(user?.hederaAccountId && String(user.hederaAccountId).trim());

    this.logger.warn(
      `[PCTT][${context}] Missing Hedera billing account for user ${userId}: reason=${resolution.reason || 'unknown'} walletKind=${walletKind} hasHederaAccountId=${hasDedicatedHedera ? '1' : '0'}`,
    );

    if (options.throwOnMissing) {
      throw new BadRequestException(this.getMissingHederaBillingMessage());
    }

    return resolution;
  }

  async getPcttBillingDiagnosticsByUserId(userId: string): Promise<{
    userId: string;
    walletAddress: string | null;
    walletAddressKind: 'hedera' | 'evm_or_other' | 'none';
    hederaAccountId: string | null;
    hederaNetwork: string | null;
    resolvedHederaAccountId: string | null;
    resolutionSource: HederaResolutionSource;
    resolutionReason?: string;
    pcttBalance: number | null;
  }> {
    const user = await this.findById(userId);
    if (!user) {
      throw new BadRequestException('User not found');
    }

    const resolution = this.resolveHederaAccountForUser(user);
    const resolvedHederaAccountId = resolution.accountId;
    const pcttBalance = resolvedHederaAccountId
      ? await this.getPcttBalance(resolvedHederaAccountId)
      : null;

    return {
      userId,
      walletAddress: user.walletAddress || null,
      walletAddressKind: this.detectWalletAddressKind(user.walletAddress || null),
      hederaAccountId: user.hederaAccountId || null,
      hederaNetwork: user.hederaNetwork || null,
      resolvedHederaAccountId,
      resolutionSource: resolution.source,
      resolutionReason: resolution.reason,
      pcttBalance,
    };
  }

  async getPcttBillingDiagnosticsByWalletAddress(walletAddress: string): Promise<{
    userId: string;
    walletAddress: string | null;
    walletAddressKind: 'hedera' | 'evm_or_other' | 'none';
    hederaAccountId: string | null;
    hederaNetwork: string | null;
    resolvedHederaAccountId: string | null;
    resolutionSource: HederaResolutionSource;
    resolutionReason?: string;
    pcttBalance: number | null;
  }> {
    const normalized = String(walletAddress || '').trim();
    if (!normalized) {
      throw new BadRequestException('walletAddress is required');
    }

    const user =
      (await this.findByWalletAddress(normalized)) ||
      (await this.findByHederaAccountId(normalized));
    if (!user) {
      throw new BadRequestException(`No user found with wallet ${walletAddress}`);
    }

    return this.getPcttBillingDiagnosticsByUserId(user._id.toString());
  }

  /**
   * Trouver ou créer un utilisateur par adresse wallet (BF-01 + BF-02)
   * ── AUTO-PROVISIONING on wallet connect ──
   *
   * • If a user with this wallet already exists → return them (no mutation).
   * • If no user exists → create a minimal profile with smart trader defaults.
   *
   * ✅ ADDITIVE ONLY: reuses findByWalletAddress, does NOT modify any existing method.
   * ✅ SAFE: random password satisfies the required field; wallet-only users never use password auth.
   * ✅ BF-02: sets progressive-profiling defaults so the onboarding flow can pick up later.
   */
  async findOrCreateByWallet(walletAddress: string): Promise<{ user: UserDocument; created: boolean }> {
    const normalizedWallet = walletAddress.toLowerCase();
    const hederaAccountId = this.normalizeHederaAccountId(normalizedWallet);
    const hederaNetwork = hederaAccountId
      ? (this.normalizeHederaNetwork(process.env.HEDERA_NETWORK) || 'testnet')
      : null;

    // 1. Try to find an existing user (reuses existing method)
    const existing = await this.findByWalletAddress(normalizedWallet);
    if (existing) {
      if (hederaAccountId) {
        const existingHedera = this.normalizeHederaAccountId(existing.hederaAccountId || null);
        if (!existingHedera) {
          await this.userModel.updateOne(
            { _id: existing._id },
            {
              $set: {
                hederaAccountId,
                hederaNetwork: existing.hederaNetwork || hederaNetwork,
              },
            },
          );
          existing.hederaAccountId = hederaAccountId;
          existing.hederaNetwork = existing.hederaNetwork || hederaNetwork;
        }
      }
      return { user: existing, created: false };
    }

    // 2. No user found → create with smart defaults
    //    Random password keeps the required schema field happy;
    //    wallet-only users authenticate via signature, never via password.
    const randomPassword = await bcrypt.hash(
      require('crypto').randomBytes(32).toString('hex'),
      10,
    );

    const newUser = new this.userModel({
      email: `${normalizedWallet}@wallet.local`,  // Placeholder — unique per wallet
      password: randomPassword,
      firstName: 'Trader',
      lastName: normalizedWallet.slice(-6),        // Last 6 chars as display name
      walletAddress: normalizedWallet,
      hederaAccountId,
      hederaNetwork,
      walletLinkVerifiedAt: new Date(),
      isVerified: true,
      // ── BF-02: Trader profile smart defaults ──
      traderLevel: 'beginner',
      preferredMarkets: [],
      riskTolerance: 'medium',
      onboardingComplete: false,
      sessionCount: 0,
      sandboxTradeCount: 0,
      walletAnalysis: null,
    });

    const saved = await newUser.save();
    return { user: saved, created: true };
  }

  /**
   * Déclencher l'analyse wallet en arrière-plan sans bloquer le flux auth.
   * Erreurs non bloquantes: le profil garde ses defaults si le service Python est indisponible.
   */
  async scheduleWalletAnalysis(walletAddress: string): Promise<void> {
    try {
      const baseUrl = process.env.AI_TRADING_ASSISTANT_URL || 'http://localhost:8001';
      const internalToken = process.env.WALLET_ANALYSIS_INTERNAL_TOKEN || '';
      const axios = (await import('axios')).default;

      await axios.post(
        `${baseUrl.replace(/\/$/, '')}/api/v1/internal/wallet/analyze`,
        {
          walletAddress,
          force: false,
        },
        {
          timeout: 3000,
          headers: internalToken
            ? {
                'x-internal-token': internalToken,
              }
            : undefined,
        },
      );
    } catch (error) {
      const errorMessage = error instanceof Error ? error.message : String(error);
      this.logger.debug(
        `Wallet analysis scheduling skipped for ${walletAddress}: ${errorMessage}`,
      );
    }
  }

  /**
   * Appliquer une synchronisation de profil trader reçue via endpoint interne.
   * Règle de sécurité produit: si onboarding est déjà complété, on ne force pas
   * les préférences trader (mais on garde walletAnalysis à jour).
   */
  async applyWalletProfileSync(payload: {
    walletAddress: string;
    traderLevel: string;
    preferredMarkets: string[];
    riskTolerance: string;
    walletAnalysis: {
      analyzedAt: string;
      txCount: number;
      defiProtocols: string[];
      tokenDiversity: number;
      totalVolumeUsd: number;
      walletAgeMonths: number;
      source: string;
      confidence?: number;
    };
  }): Promise<{ updated: boolean; reason?: string }> {
    const walletAddress = payload.walletAddress.toLowerCase();
    const user = await this.findByWalletAddress(walletAddress);

    if (!user) {
      return { updated: false, reason: 'user_not_found' };
    }

    const update: Record<string, any> = {
      walletAnalysis: {
        analyzedAt: new Date(payload.walletAnalysis.analyzedAt),
        txCount: payload.walletAnalysis.txCount,
        defiProtocols: payload.walletAnalysis.defiProtocols,
        tokenDiversity: payload.walletAnalysis.tokenDiversity,
        totalVolumeUsd: payload.walletAnalysis.totalVolumeUsd,
        walletAgeMonths: payload.walletAnalysis.walletAgeMonths,
        source: payload.walletAnalysis.source,
        confidence: typeof payload.walletAnalysis.confidence === 'number' ? payload.walletAnalysis.confidence : null,
        inferredLevel: payload.traderLevel,
        inferredRiskTolerance: payload.riskTolerance,
        inferredPreferredMarkets: payload.preferredMarkets,
      },
    };

    if (!user.onboardingComplete) {
      update.traderLevel = payload.traderLevel;
      update.preferredMarkets = payload.preferredMarkets;
      update.riskTolerance = payload.riskTolerance;
    }

    const result = await this.userModel.updateOne(
      { walletAddress },
      { $set: update },
    );

    return { updated: result.modifiedCount > 0 };
  }

  /**
   * Appliquer un recalibrage profil basé sur le comportement sandbox.
   */
  async applyBehaviorProfileSync(payload: {
    userId: string;
    sandboxTradeCount: number;
    traderLevel: string;
    preferredMarkets: string[];
    riskTolerance: string;
    behaviorProfile: {
      analyzedAt: string;
      source: string;
      symbolDiversity: number;
      winRate: number;
      avgPositionPct: number;
      sellTrades: number;
    };
  }): Promise<{ updated: boolean; reason?: string }> {
    if (!Types.ObjectId.isValid(payload.userId)) {
      return { updated: false, reason: 'invalid_user_id' };
    }

    const userId = new Types.ObjectId(payload.userId);
    const user = await this.userModel.findById(userId);
    if (!user) {
      return { updated: false, reason: 'user_not_found' };
    }

    const existingWalletAnalysis = (user.walletAnalysis as Record<string, any> | null) || null;
    const mergedWalletAnalysis = {
      ...(existingWalletAnalysis || {}),
      analyzedAt: new Date(payload.behaviorProfile.analyzedAt),
      source: payload.behaviorProfile.source,
      txCount: Math.max(Number(existingWalletAnalysis?.txCount || 0), Number(payload.sandboxTradeCount || 0)),
      inferredLevel: payload.traderLevel,
      inferredRiskTolerance: payload.riskTolerance,
      inferredPreferredMarkets: payload.preferredMarkets,
      behaviorProfile: {
        symbolDiversity: payload.behaviorProfile.symbolDiversity,
        winRate: payload.behaviorProfile.winRate,
        avgPositionPct: payload.behaviorProfile.avgPositionPct,
        sellTrades: payload.behaviorProfile.sellTrades,
      },
    };

    const result = await this.userModel.updateOne(
      { _id: userId },
      {
        $set: {
          sandboxTradeCount: payload.sandboxTradeCount,
          traderLevel: payload.traderLevel,
          preferredMarkets: payload.preferredMarkets,
          riskTolerance: payload.riskTolerance,
          walletAnalysis: mergedWalletAnalysis,
        },
      },
    );

    return { updated: result.modifiedCount > 0 };
  }

  /**
   * Mettre à jour le nonce pour un utilisateur existant (ne crée PAS de nouveau user)
   */
  async updateNonce(
    walletAddress: string,
    nonce: string,
    expiresAt: Date,
  ): Promise<UserDocument | null> {
    return this.userModel.findOneAndUpdate(
      { walletAddress: walletAddress.toLowerCase() },
      { nonce, nonceExpiresAt: expiresAt },
      { new: true },
    );
  }

  /**
   * Valider et invalider le nonce de manière atomique
   * ✅ ATOMIC OPERATION: Verifies nonce validity and clears it in one DB operation
   * ✅ Prevents replay attacks from race conditions
   * 
   * Returns the user if nonce is valid, throws error if invalid/expired
   */
  async validateAndInvalidateNonce(
    walletAddress: string,
    expectedNonce: string,
  ): Promise<UserDocument> {
    const normalizedWallet = walletAddress.toLowerCase();

    // Atomic operation: verify nonce is correct AND not expired AND invalidate in single DB call
    const updatedUser = await this.userModel.findOneAndUpdate(
      {
        walletAddress: normalizedWallet,
        nonce: expectedNonce,
        nonceExpiresAt: { $gt: new Date() }, // Only match if nonce is NOT expired
      },
      {
        $set: { nonce: null, nonceExpiresAt: null },
      },
      { new: true }
    );

    if (!updatedUser) {
      throw new Error('Invalid nonce or nonce expired');
    }

    return updatedUser;
  }

  /**
   * Valider et invalider le nonce pour un utilisateur (par userId, pas par wallet)
   * ✅ ATOMIC OPERATION: Used for wallet linking where user is already authenticated
   * ✅ Prevents replay attacks and ensures nonce is cleared atomically
   */
  async validateAndInvalidateNonceByUserId(
    userId: string,
    expectedNonce: string,
  ): Promise<UserDocument> {
    // Atomic operation: verify nonce matches AND is not expired AND invalidate in single DB call
    const updatedUser = await this.userModel.findOneAndUpdate(
      {
        _id: userId,
        nonce: expectedNonce,
        nonceExpiresAt: { $gt: new Date() }, // Only match if nonce is NOT expired
      },
      {
        $set: { nonce: null, nonceExpiresAt: null },
      },
      { new: true }
    );

    if (!updatedUser) {
      throw new Error('Invalid nonce or nonce expired');
    }

    return updatedUser;
  }

  /**
   * Lier un wallet à un utilisateur existant (pour la conversion Web2 -> Web2+Web3).
   * Uses uniqueness checks + unique indexes (works on standalone Mongo and replica sets).
   */
  async linkWalletToUser(
    userId: string,
    walletAddress: string,
  ): Promise<UserDocument> {
    const normalizedWallet = walletAddress.toLowerCase();
    const normalizedHedera = this.normalizeHederaAccountId(walletAddress);

    const conflictingUser = await this.userModel.findOne({
      walletAddress: normalizedWallet,
      _id: { $ne: userId },
    });
    if (conflictingUser) {
      throw new Error('Wallet already linked to another account');
    }

    if (normalizedHedera) {
      const conflictingHedera = await this.userModel.findOne({
        hederaAccountId: normalizedHedera,
        _id: { $ne: userId },
      });
      if (conflictingHedera) {
        throw new Error('Hedera account already linked to another account');
      }
    }

    try {
      const updatedUser = await this.userModel.findOneAndUpdate(
        { _id: userId },
        {
          walletAddress: normalizedWallet,
          ...(normalizedHedera
            ? {
                hederaAccountId: normalizedHedera,
                hederaNetwork: this.normalizeHederaNetwork(process.env.HEDERA_NETWORK) || 'testnet',
              }
            : {}),
          walletLinkVerifiedAt: new Date(),
          isVerified: true,
        },
        { new: true },
      );

      if (!updatedUser) {
        throw new Error('User not found');
      }

      return updatedUser;
    } catch (error: any) {
      if (error?.code === 11000) {
        const duplicateOn = Object.keys(error?.keyPattern || {}).join(',');
        if (duplicateOn.includes('hederaAccountId')) {
          throw new Error('Hedera account already linked to another account');
        }
        throw new Error('Wallet already linked to another account');
      }
      throw error;
    }
  }

  async linkHederaAccountToUser(
    userId: string,
    accountId: string,
    network?: string,
  ): Promise<UserDocument> {
    const normalizedHedera = this.normalizeHederaAccountId(accountId);
    if (!normalizedHedera) {
      throw new Error('Invalid Hedera account id format');
    }
    const hederaNetwork =
      this.normalizeHederaNetwork(network) ||
      this.normalizeHederaNetwork(process.env.HEDERA_NETWORK) ||
      'testnet';

    const conflictingHedera = await this.userModel.findOne({
      hederaAccountId: normalizedHedera,
      _id: { $ne: userId },
    });
    if (conflictingHedera) {
      throw new Error('Hedera account already linked to another account');
    }

    const currentUser = await this.userModel.findById(userId);
    if (!currentUser) {
      throw new Error('User not found');
    }

    const shouldMirrorOnWalletAddress =
      !currentUser.walletAddress ||
      this.isHederaAccountId(currentUser.walletAddress);

    const update: Record<string, any> = {
      hederaAccountId: normalizedHedera,
      hederaNetwork,
      walletLinkVerifiedAt: new Date(),
      isVerified: true,
    };
    if (shouldMirrorOnWalletAddress) {
      update.walletAddress = normalizedHedera;
    }

    try {
      const updatedUser = await this.userModel.findOneAndUpdate(
        { _id: userId },
        update,
        { new: true },
      );
      if (!updatedUser) {
        throw new Error('User not found');
      }

      this.logger.log(
        `[PCTT][link-hedera-wallet] Linked Hedera account for user ${userId}: account=${this.maskAccountRef(normalizedHedera)} network=${hederaNetwork}`,
      );

      return updatedUser;
    } catch (error: any) {
      if (error?.code === 11000) {
        throw new Error('Hedera account already linked to another account');
      }
      throw error;
    }
  }

  /**
   * Délier un wallet d'un utilisateur
   */
  async unlinkWallet(userId: string): Promise<UserDocument> {
    return this.userModel.findByIdAndUpdate(
      userId,
      {
        walletAddress: null,
        hederaAccountId: null,
        hederaNetwork: null,
        walletLinkVerifiedAt: null,
        nonce: null,
        nonceExpiresAt: null,
      },
      { new: true },
    );
  }

  // ─── PCTT On-Chain Balance Management (Hedera Mirror Node) ───

  private getPcttDecimals(): number {
    return parseInt(
      process.env.PCTT_DECIMALS || process.env.HEDERA_TEST_TOKEN_DECIMALS || '2',
      10,
    );
  }

  private enqueuePcttBilling<T>(key: string, fn: () => Promise<T>): Promise<T> {
    const prev = this.pcttBillingChains.get(key) ?? Promise.resolve();
    const next = prev
      .catch(() => undefined)
      .then(() => fn()) as Promise<T>;
    this.pcttBillingChains.set(key, next.catch(() => undefined));
    return next;
  }

  private getPcttTreasuryCredentials(): { treasuryIdStr: string; treasuryKeyStr: string } {
    return {
      treasuryIdStr:
        process.env.PCT_TREASURY_ACCOUNT_ID ||
        process.env.TREASURY_ACCOUNT_ID ||
        process.env.HEDERA_OPERATOR_ID ||
        '',
      treasuryKeyStr:
        process.env.PCT_TREASURY_PRIVATE_KEY ||
        process.env.TREASURY_PRIVATE_KEY ||
        process.env.HEDERA_OPERATOR_KEY ||
        '',
    };
  }

  private parseHederaPrivateKey(key: string): any {
    const { PrivateKey } = require('@hashgraph/sdk');
    const trimmed = String(key || '').trim();
    const raw = trimmed.startsWith('0x') ? trimmed.slice(2) : trimmed;
    // Try raw key first (common in .env), then fallback to SDK's generic parser (DER, mnemonic, etc.)
    try {
      return PrivateKey.fromStringECDSA(raw);
    } catch {
      try {
        return PrivateKey.fromStringED25519(raw);
      } catch {
        return PrivateKey.fromString(trimmed);
      }
    }
  }

  /**
   * Obtenir le solde PCTT On-Chain d'un utilisateur par wallet address (accountId Hedera)
   */
  async getPcttBalance(walletAddress: string): Promise<number> {
    try {
      const network = (process.env.HEDERA_NETWORK || 'testnet').toLowerCase();
      const mirrorBaseUrl = network === 'mainnet'
        ? 'https://mainnet-public.mirrornode.hedera.com'
        : 'https://testnet.mirrornode.hedera.com';
      const tokenId = process.env.PCTT_TOKEN_ID || process.env.HEDERA_TEST_TOKEN_ID || '0.0.8628580';
      const url = `${mirrorBaseUrl}/api/v1/accounts/${walletAddress}/tokens?token.id=${tokenId}`;
      
      const res = await fetch(url);
      if (!res.ok) {
        this.logger.error(`❌ Mirror node returned ${res.status}: ${res.statusText} for wallet ${walletAddress}`);
        return 0;
      }
      
      const data = await res.json();
      const tokenEntry = (data.tokens || []).find((t: any) => t.token_id === tokenId);
      if (!tokenEntry) {
        this.logger.warn(`⚠️  Token ${tokenId} not found/associated for wallet ${walletAddress}. Tokens available: ${data.tokens?.map((t: any) => t.token_id).join(', ') || 'none'}`);
        return 0;
      }
      
      const decimals = this.getPcttDecimals();
      const formattedBalance = Number(tokenEntry.balance) / Math.pow(10, decimals);
      this.logger.debug(`✅ Retrieved PCTT balance for ${walletAddress}: ${tokenEntry.balance} (raw) = ${formattedBalance} (formatted)`);
      return formattedBalance;
    } catch (e: any) {
      this.logger.error(`❌ Error fetching on-chain balance for ${walletAddress}: ${e.message}`);
      return 0;
    }
  }

  /**
   * Déduire des PCTT tokens par wallet Hedera (délègue à deductPcttBalanceById).
   */
  async deductPcttBalance(
    walletAddress: string,
    amount: number,
  ): Promise<{ success: boolean; newBalance: number; error?: string }> {
    const existing =
      (await this.findByWalletAddress(walletAddress)) ||
      (await this.findByHederaAccountId(walletAddress));
    if (!existing) {
      return { success: false, newBalance: 0, error: `No user found with wallet ${walletAddress}` };
    }
    return this.deductPcttBalanceById(existing._id.toString(), amount);
  }

  /**
   * Obtenir le solde PCTT On-Chain d'un utilisateur par son ID MongoDB
   */
  async getPcttBalanceById(userId: string): Promise<number> {
    const resolution = await this.resolvePcttBillingAccountByUserId(userId, {
      context: 'balance-read',
      throwOnMissing: false,
    });
    if (!resolution.accountId) {
      return 0;
    }
    return this.getPcttBalance(resolution.accountId);
  }

  /**
   * Pull `amount` PCTT (human units) from user via allowance; does not enqueue — use only inside billing queue or alone.
   */
  private async executePcttAllowancePullByUserId(
    userId: string,
    amount: number,
  ): Promise<{ success: boolean; error?: string }> {
    const { TransferTransaction, Client, AccountId, TokenId, TransactionId, Hbar } = require('@hashgraph/sdk');

    const resolution = await this.resolvePcttBillingAccountByUserId(userId, {
      context: 'allowance-pull',
      throwOnMissing: false,
    });
    if (!resolution.accountId) {
      return { success: false, error: this.getMissingHederaBillingMessage() };
    }
    const billingAccountId = resolution.accountId;

    const { treasuryIdStr, treasuryKeyStr } = this.getPcttTreasuryCredentials();
    const tokenIdStr = process.env.PCTT_TOKEN_ID || process.env.HEDERA_TEST_TOKEN_ID || '';

    if (!treasuryIdStr || !treasuryKeyStr || !tokenIdStr) {
      return { success: false, error: 'Missing Hedera environment variables' };
    }

    const network = (process.env.HEDERA_NETWORK || 'testnet').toLowerCase();
    const client = network === 'mainnet' ? Client.forMainnet() : Client.forTestnet();

    try {
      const treasuryId = AccountId.fromString(treasuryIdStr);
      const treasuryKey = this.parseHederaPrivateKey(treasuryKeyStr);
      const tokenId = TokenId.fromString(tokenIdStr);
      const userAccountId = AccountId.fromString(billingAccountId);

      client.setOperator(treasuryId, treasuryKey);

      const decimals = this.getPcttDecimals();
      const rawAmount = Math.round(amount * Math.pow(10, decimals));

      const transaction = new TransferTransaction()
        .addApprovedTokenTransfer(tokenId, userAccountId, -rawAmount)
        .addTokenTransfer(tokenId, treasuryId, rawAmount)
        .setTransactionId(TransactionId.generate(treasuryId))
        .setMaxTransactionFee(new Hbar(5))
        .freezeWith(client);

      const txResponse = await transaction.execute(client);
      const receipt = await txResponse.getReceipt(client);

      if (receipt.status.toString() === 'SUCCESS') {
        this.logger.log(`✅ Successfully pulled ${amount} PCTT from ${billingAccountId} via allowance (raw=${rawAmount}).`);
        return { success: true };
      }
      return { success: false, error: `Hedera tx failed with status: ${receipt.status}` };
    } catch (error: any) {
      if (error.status?.toString() === 'SPENDER_DOES_NOT_HAVE_ALLOWANCE') {
        return { success: false, error: 'Insufficient allowance. Please approve PCTT spending.' };
      }
      this.logger.error(`❌ Allowance pull failed: ${error.message}`);
      return { success: false, error: error.message };
    } finally {
      try {
        client.close();
      } catch {
        /* ignore */
      }
    }
  }

  /**
   * Treasury sends PCTT back to user (human units). Used to refund failed paid actions.
   */
  private async executeTreasurySendPcttToUser(
    userId: string,
    amount: number,
  ): Promise<{ success: boolean; error?: string }> {
    const { TransferTransaction, Client, AccountId, TokenId, Hbar } = require('@hashgraph/sdk');

    const resolution = await this.resolvePcttBillingAccountByUserId(userId, {
      context: 'treasury-refund',
      throwOnMissing: false,
    });
    if (!resolution.accountId) {
      return { success: false, error: this.getMissingHederaBillingMessage() };
    }
    const billingAccountId = resolution.accountId;

    const { treasuryIdStr, treasuryKeyStr } = this.getPcttTreasuryCredentials();
    const tokenIdStr = process.env.PCTT_TOKEN_ID || process.env.HEDERA_TEST_TOKEN_ID || '';

    if (!treasuryIdStr || !treasuryKeyStr || !tokenIdStr) {
      return { success: false, error: 'Missing Hedera environment variables' };
    }

    const network = (process.env.HEDERA_NETWORK || 'testnet').toLowerCase();
    const client = network === 'mainnet' ? Client.forMainnet() : Client.forTestnet();

    try {
      const treasuryId = AccountId.fromString(treasuryIdStr);
      const treasuryKey = this.parseHederaPrivateKey(treasuryKeyStr);
      const tokenId = TokenId.fromString(tokenIdStr);
      const userAccountId = AccountId.fromString(billingAccountId);

      client.setOperator(treasuryId, treasuryKey);

      const decimals = this.getPcttDecimals();
      const rawAmount = Math.round(amount * Math.pow(10, decimals));

      const transaction = new TransferTransaction()
        .addTokenTransfer(tokenId, treasuryId, -rawAmount)
        .addTokenTransfer(tokenId, userAccountId, rawAmount)
        .setMaxTransactionFee(new Hbar(5))
        .freezeWith(client);

      const txResponse = await transaction.execute(client);
      const receipt = await txResponse.getReceipt(client);

      if (receipt.status.toString() === 'SUCCESS') {
        this.logger.log(`✅ Refunded ${amount} PCTT to ${billingAccountId} (raw=${rawAmount}).`);
        return { success: true };
      }
      return { success: false, error: `Hedera refund tx failed with status: ${receipt.status}` };
    } catch (error: any) {
      this.logger.error(`❌ Treasury refund failed: ${error.message}`);
      return { success: false, error: error.message };
    } finally {
      try {
        client.close();
      } catch {
        /* ignore */
      }
    }
  }

  /**
   * Déduire des PCTT tokens par user ID (pull allowance, human token amount).
   */
  async deductPcttBalanceById(
    userId: string,
    amount: number,
  ): Promise<{ success: boolean; newBalance: number; error?: string }> {
    if (amount <= 0) {
      const newBalance = await this.getPcttBalanceById(userId);
      return { success: false, newBalance, error: 'Deduct amount must be positive' };
    }

    return this.enqueuePcttBilling(userId, async () => {
      const pull = await this.executePcttAllowancePullByUserId(userId, amount);
      const newBalance = await this.getPcttBalanceById(userId);
      return { success: pull.success, newBalance, error: pull.error };
    });
  }

  /**
   * Serialized balance check + pull for billing (avoids TOCTOU between mirror read and pull).
   */
  async settlePcttAllowanceCharge(
    userId: string,
    amount: number,
  ): Promise<{ success: boolean; balanceBefore: number; newBalance: number; error?: string }> {
    if (amount <= 0) {
      const newBalance = await this.getPcttBalanceById(userId);
      return { success: false, balanceBefore: newBalance, newBalance, error: 'Charge amount must be positive' };
    }

    return this.enqueuePcttBilling(userId, async () => {
      const balanceBefore = await this.getPcttBalanceById(userId);
      if (balanceBefore < amount) {
        return {
          success: false,
          balanceBefore,
          newBalance: balanceBefore,
          error: 'Insufficient PCTT balance',
        };
      }

      const pull = await this.executePcttAllowancePullByUserId(userId, amount);
      const newBalance = await this.getPcttBalanceById(userId);
      return {
        success: pull.success,
        balanceBefore,
        newBalance,
        error: pull.error,
      };
    });
  }

  /**
   * Refund PCTT from treasury to user wallet (human units).
   */
  async refundPcttBalanceById(
    userId: string,
    amount: number,
  ): Promise<{ success: boolean; newBalance: number; error?: string }> {
    if (amount <= 0) {
      const newBalance = await this.getPcttBalanceById(userId);
      return { success: false, newBalance, error: 'Refund amount must be positive' };
    }

    return this.enqueuePcttBilling(userId, async () => {
      const refund = await this.executeTreasurySendPcttToUser(userId, amount);
      const newBalance = await this.getPcttBalanceById(userId);
      return { success: refund.success, newBalance, error: refund.error };
    });
  }

  /**
   * Consommer un free trial Web Maker (atomic)
   */
  async consumeWebMakerTrialById(
    userId: string,
    trialLimit: number,
  ): Promise<{ success: boolean; trialsUsed: number; trialsRemaining: number }> {
    const user = await this.userModel.findOneAndUpdate(
      {
        _id: userId,
        $or: [
          { webMakerTrialUsed: { $lt: trialLimit } },
          { webMakerTrialUsed: { $exists: false } },
        ],
      },
      { $inc: { webMakerTrialUsed: 1 } },
      { new: true },
    );

    if (user) {
      const trialsUsed = user.webMakerTrialUsed ?? 0;
      return {
        success: true,
        trialsUsed,
        trialsRemaining: Math.max(0, trialLimit - trialsUsed),
      };
    }

    const existing = await this.findById(userId);
    const trialsUsed = existing?.webMakerTrialUsed ?? 0;
    return {
      success: false,
      trialsUsed,
      trialsRemaining: Math.max(0, trialLimit - trialsUsed),
    };
  }
}
