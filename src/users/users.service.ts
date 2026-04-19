import { Injectable } from '@nestjs/common';
import { InjectModel } from '@nestjs/mongoose';
import { Model } from 'mongoose';
import * as bcrypt from 'bcryptjs';
import { Logger } from '@nestjs/common';
import { Types } from 'mongoose';
import { User, UserDocument } from './schemas/user.schema';
import { CreateUserDto, UpdateUserDto } from './dto/user.dto';

/**
 * Service utilisateur
 * Gère les opérations CRUD et les interactions avec la base de données
 */
@Injectable()
export class UsersService {
  private readonly logger = new Logger(UsersService.name);
  private readonly welcomePctBonus = 30;
  private readonly dailyPctBonus = 3;
  private readonly dailyPctBonusWindowMs = 24 * 60 * 60 * 1000;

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
    newUser.pctBalance = this.welcomePctBonus;
    newUser.lastPctGrantAt = new Date();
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
   * Attribuer le bonus quotidien PCT si le dernier crédit date d'au moins 24h.
   */
  async grantDailyPctBonusIfDue(id: string): Promise<UserDocument | null> {
    const user = await this.userModel.findById(id);
    if (!user) {
      return null;
    }

    const lastGrant = user.lastPctGrantAt ? new Date(user.lastPctGrantAt) : null;
    const due = !lastGrant || (Date.now() - lastGrant.getTime()) >= this.dailyPctBonusWindowMs;
    if (!due) {
      return user;
    }

    return this.userModel.findByIdAndUpdate(
      id,
      {
        $inc: { pctBalance: this.dailyPctBonus },
        $set: { lastPctGrantAt: new Date() },
      },
      { new: true },
    );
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

    // 1. Try to find an existing user (reuses existing method)
    const existing = await this.findByWalletAddress(normalizedWallet);
    if (existing) {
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
      walletLinkVerifiedAt: new Date(),
      isVerified: true,
      pctBalance: this.welcomePctBonus,
      lastPctGrantAt: new Date(),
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
   * Lier un wallet à un utilisateur existant (pour la conversion Web2 -> Web2+Web3)
   * ✅ ATOMIC OPERATION: Uses MongoDB transaction to prevent race conditions
   * ✅ Ensures wallet uniqueness even under concurrent requests
   */
  async linkWalletToUser(
    userId: string,
    walletAddress: string,
  ): Promise<UserDocument> {
    const normalizedWallet = walletAddress.toLowerCase();

    // Start atomic transaction to prevent race condition
    const session = await this.userModel.startSession();
    session.startTransaction();

    try {
      // Step 1: Atomic check - verify wallet is not linked to another user
      const conflictingUser = await this.userModel.findOne(
        {
          walletAddress: normalizedWallet,
          _id: { $ne: userId } // Exclude current user
        },
        {},
        { session }
      );

      if (conflictingUser) {
        throw new Error('Wallet already linked to another account');
      }

      // Step 2: Atomic update - link wallet to this user
      // Use findOneAndUpdate with _id filter to ensure we're updating the right user
      const updatedUser = await this.userModel.findOneAndUpdate(
        { _id: userId },
        {
          walletAddress: normalizedWallet,
          walletLinkVerifiedAt: new Date(),
          isVerified: true,
        },
        { new: true, session }
      );

      if (!updatedUser) {
        throw new Error('User not found');
      }

      // Step 3: Commit transaction (all or nothing)
      await session.commitTransaction();
      return updatedUser;
    } catch (error) {
      // Rollback transaction on error
      await session.abortTransaction();
      throw error;
    } finally {
      await session.endSession();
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
        walletLinkVerifiedAt: null,
        nonce: null,
        nonceExpiresAt: null,
      },
      { new: true },
    );
  }

  // ─── PCT Balance Management (MongoDB-backed) ───

  /**
   * Obtenir le solde PCT d'un utilisateur par wallet address (accountId Hedera)
   */
  async getPctBalance(walletAddress: string): Promise<number> {
    const user = await this.findByWalletAddress(walletAddress);
    return user?.pctBalance ?? 0;
  }

  /**
   * Créditer des PCT tokens au solde d'un utilisateur (après achat HBAR)
   * ✅ ATOMIC OPERATION: Uses $inc to prevent race conditions
   */
  async creditPctBalance(walletAddress: string, amount: number): Promise<{ newBalance: number }> {
    if (amount <= 0) throw new Error('Credit amount must be positive');

    const user = await this.userModel.findOneAndUpdate(
      { walletAddress: walletAddress.toLowerCase() },
      { $inc: { pctBalance: amount } },
      { new: true },
    );

    if (!user) {
      throw new Error(`No user found with wallet ${walletAddress}`);
    }

    return { newBalance: user.pctBalance };
  }

  /**
   * Déduire des PCT tokens du solde d'un utilisateur (après génération de contrat)
   * ✅ ATOMIC OPERATION: Uses $inc with negative value + balance check in one query
   * ✅ Prevents negative balance via query filter
   */
  async deductPctBalance(
    walletAddress: string,
    amount: number,
  ): Promise<{ success: boolean; newBalance: number; error?: string }> {
    if (amount <= 0) {
      return { success: false, newBalance: 0, error: 'Deduct amount must be positive' };
    }

    // Atomic: only decrement if current balance >= amount (prevents negative balance)
    const user = await this.userModel.findOneAndUpdate(
      {
        walletAddress: walletAddress.toLowerCase(),
        pctBalance: { $gte: amount },
      },
      { $inc: { pctBalance: -amount } },
      { new: true },
    );

    if (!user) {
      // Check if user exists but has insufficient balance
      const existing = await this.findByWalletAddress(walletAddress);
      if (!existing) {
        return { success: false, newBalance: 0, error: `No user found with wallet ${walletAddress}` };
      }
      return {
        success: false,
        newBalance: existing.pctBalance,
        error: `Insufficient balance: ${existing.pctBalance} PCT available, ${amount} PCT required`,
      };
    }

    return { success: true, newBalance: user.pctBalance };
  }

  // ─── PCT Balance Management by User ID (JWT-based) ───

  /**
   * Obtenir le solde PCT d'un utilisateur par son ID MongoDB
   */
  async getPctBalanceById(userId: string): Promise<number> {
    const user = await this.findById(userId);
    return user?.pctBalance ?? 0;
  }

  /**
   * Créditer des PCT tokens par user ID (après achat HBAR)
   * ✅ ATOMIC OPERATION
   */
  async creditPctBalanceById(userId: string, amount: number): Promise<{ newBalance: number }> {
    if (amount <= 0) throw new Error('Credit amount must be positive');

    const user = await this.userModel.findByIdAndUpdate(
      userId,
      { $inc: { pctBalance: amount } },
      { new: true },
    );

    if (!user) {
      throw new Error(`No user found with id ${userId}`);
    }

    return { newBalance: user.pctBalance };
  }

  /**
   * Déduire des PCT tokens par user ID (après génération de contrat)
   * ✅ ATOMIC OPERATION: prevents negative balance
   */
  async deductPctBalanceById(
    userId: string,
    amount: number,
  ): Promise<{ success: boolean; newBalance: number; error?: string }> {
    if (amount <= 0) {
      return { success: false, newBalance: 0, error: 'Deduct amount must be positive' };
    }

    const user = await this.userModel.findOneAndUpdate(
      {
        _id: userId,
        pctBalance: { $gte: amount },
      },
      { $inc: { pctBalance: -amount } },
      { new: true },
    );

    if (!user) {
      const existing = await this.findById(userId);
      if (!existing) {
        return { success: false, newBalance: 0, error: `No user found with id ${userId}` };
      }
      return {
        success: false,
        newBalance: existing.pctBalance,
        error: `Insufficient balance: ${existing.pctBalance} PCT available, ${amount} PCT required`,
      };
    }

    return { success: true, newBalance: user.pctBalance };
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
