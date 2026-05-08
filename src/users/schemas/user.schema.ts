import mongoose, { Schema, Prop, SchemaFactory } from '@nestjs/mongoose';
import { Document } from 'mongoose';
import * as bcrypt from 'bcryptjs';

/**
 * Énumération des rôles utilisateur
 */
export enum UserRole {
  USER = 'user',
  ADMIN = 'admin',
  DEVELOPER = 'developer',
}

/**
 * Schéma User MongoDB
 * Gère les informations de base, l'authentification et les métadonnées utilisateur
 */
@Schema({ timestamps: true, minimize: false })
export class User extends Document {
  @Prop({ required: true, unique: true, sparse: false, lowercase: true, trim: true })
  email: string;

  @Prop({ required: true })
  password: string;

  @Prop({ required: false })
  firstName: string;

  @Prop({ required: false })
  lastName: string;

  @Prop({ default: '' })
  bio: string;

  // ⚠️ DEPRECATED: Use Wallet collection instead (multi-wallet support)
  // Kept for backward compatibility only
  @Prop({ default: undefined, unique: true, sparse: true })
  walletAddress?: string;

  /**
   * Canonical Hedera account id for PCTT billing (0.0.x).
   * Kept separate from walletAddress because walletAddress can be EVM (SIWE).
   */
  @Prop({ type: String, default: null, unique: true, sparse: true })
  hederaAccountId?: string | null;

  @Prop({ type: String, enum: ['mainnet', 'testnet', 'previewnet'], default: null })
  hederaNetwork?: 'mainnet' | 'testnet' | 'previewnet' | null;

  // ⚠️ DEPRECATED: Moved to Wallet collection
  @Prop({ type: String, default: null })
  nonce: string | null;

  // ⚠️ DEPRECATED: Moved to Wallet collection
  @Prop({ type: Date, default: null })
  nonceExpiresAt: Date | null;

  @Prop({ type: String, default: null })
  profilePicture: string | null;

  @Prop({ type: String, enum: UserRole, default: UserRole.USER })
  role: UserRole;

  @Prop({ default: false })
  isVerified: boolean;

  @Prop({ default: true })
  isActive: boolean;

  @Prop({ type: Date, default: null })
  lastLogin: Date | null;

  @Prop({ type: String, default: null })
  refreshToken: string | null;

  @Prop({ type: Date, default: null })
  walletLinkVerifiedAt: Date | null;

  @Prop({ default: 100 })
  credits: number;

  @Prop({ default: 0 })
  pctBalance: number;

  @Prop({ default: 0 })
  webMakerTrialUsed: number;
  @Prop({ type: Object, default: null })
  googleTokens?: {
    accessToken: string;      // Encrypted
    refreshToken: string;     // Encrypted
    expiryDate: number;       // Unix timestamp
    n8nCredentialId?: string; // Reference to n8n credential
  };

  @Prop({ type: Object, default: null })
  githubOAuth?: {
    accessToken: string;   // Encrypted
    tokenType?: string;
    scope?: string;
    login?: string;
    connectedAt?: Date;
    updatedAt?: Date;
  };

  @Prop({ type: Object, default: {} })
  n8nCredentials: Record<string, string>; // Map of service name -> n8n credential ID (e.g. { telegram: '1' })

  // ── Trader Profile (BF-02) ────────────────────────────────
  // Progressive profiling: all fields optional with safe defaults.
  // Existing users are unaffected — Mongoose returns defaults for missing fields.

  @Prop({ type: String, enum: ['beginner', 'intermediate', 'expert'], default: 'beginner' })
  traderLevel?: string;

  @Prop({ type: [String], default: [] })
  preferredMarkets?: string[];

  @Prop({ type: String, enum: ['conservative', 'medium', 'aggressive'], default: 'medium' })
  riskTolerance?: string;

  @Prop({ default: false })
  onboardingComplete?: boolean;

  @Prop({ default: 0 })
  sessionCount?: number;

  @Prop({ default: 0 })
  sandboxTradeCount?: number;

  @Prop({ type: String, enum: ['USD', 'EUR', 'GBP', 'JPY', 'CAD', 'CHF'], default: 'USD' })
  currency?: string;

  @Prop({ type: String, default: 'UTC' })
  timezone?: string;

  @Prop({ type: String, default: 'en-US' })
  locale?: string;

  @Prop({ type: [String], default: ['in_app'] })
  notificationChannels?: string[];

  @Prop({
    type: Object,
    default: {
      in_app: { enabled: true, granularity: 'important' },
      email: { enabled: false, digestFrequency: 'daily' },
      sms: { enabled: false },
      push: { enabled: false, granularity: 'important' },
      telegram: { enabled: false, handle: '' },
      webhook: { enabled: false, url: '', secret: '' },
    },
  })
  notificationSettings?: Record<string, any>;

  @Prop({ type: Object, default: null })
  walletAnalysis?: {
    analyzedAt: Date;
    txCount: number;
    defiProtocols: string[];
    tokenDiversity: number;
    totalVolumeUsd: number;
    walletAgeMonths: number;
    source: string;
  } | null;

  // Timestamps automatiques (createdAt, updatedAt)
}

/**
 * Instance du schéma User
 */
export const UserSchema = SchemaFactory.createForClass(User);

/**
 * Méthode pour comparer les mots de passe
 */
UserSchema.methods.comparePassword = async function (
  candidatePassword: string,
): Promise<boolean> {
  if (!this.password) {
    return false;
  }
  return bcrypt.compare(candidatePassword, this.password);
};

/**
 * Méthode pour masquer les données sensibles lors de la sérialisation
 */
UserSchema.methods.toJSON = function () {
  const userObj = this.toObject();

  // Explicitly ensure Mixed types are included directly from the document
  // This fixes issues where toObject() might strip them or handle them strictly
  if (this.n8nCredentials) userObj.n8nCredentials = this.n8nCredentials;
  if (this.googleTokens) userObj.googleTokens = this.googleTokens;

  delete userObj.githubOAuth;
  delete userObj.password;
  delete userObj.refreshToken;
  return userObj;
};

export type UserDocument = User & Document;
