import { Prop, Schema, SchemaFactory } from '@nestjs/mongoose';
import { Document, Types } from 'mongoose';

/**
 * Enum for supported blockchain networks
 */
export enum ChainType {
  ETHEREUM = 'ethereum',
  HEDERA = 'hedera',
  POLYGON = 'polygon',
  BSC = 'bsc',
}

/**
 * Wallet Schema - Supports multiple wallets per user
 * Each wallet is chain-specific and must be verified before use
 */
@Schema({ timestamps: true })
export class Wallet extends Document {
  @Prop({ type: Types.ObjectId, ref: 'User', required: true, index: true })
  userId: Types.ObjectId;

  @Prop({ 
    required: true, 
    unique: true, 
    lowercase: true, 
    trim: true,
    index: true 
  })
  address: string;

  @Prop({ 
    type: String, 
    enum: ChainType, 
    required: true,
    index: true 
  })
  chainType: ChainType;

  @Prop({ default: false })
  isPrimary: boolean;

  @Prop({ default: false })
  isVerified: boolean;

  @Prop({ default: null })
  verifiedAt: Date | null;

  @Prop({ default: null })
  nonce: string | null;

  @Prop({ default: null })
  nonceExpiresAt: Date | null;

  @Prop({ default: null })
  lastUsedAt: Date | null;

  @Prop({ default: null })
  label: string | null; // Optional user-defined label like "Trading Wallet", "Cold Storage"

  // Timestamps (provided by Mongoose)
  createdAt: Date;
  updatedAt: Date;

  // timestamps: createdAt, updatedAt (automatic)
}

export const WalletSchema = SchemaFactory.createForClass(Wallet);

// Compound index: one user can have multiple wallets, but each address is globally unique
WalletSchema.index({ userId: 1, chainType: 1 });
WalletSchema.index({ address: 1 }, { unique: true });

export type WalletDocument = Wallet & Document;
