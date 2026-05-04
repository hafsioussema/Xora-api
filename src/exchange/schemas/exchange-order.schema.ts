import { Prop, Schema, SchemaFactory } from '@nestjs/mongoose';
import { Document } from 'mongoose';

export type ExchangeOrderDocument = ExchangeOrder & Document;

@Schema({ timestamps: true })
export class ExchangeOrder extends Document {
  @Prop({ required: true, unique: true })
  orderId: string;

  @Prop({ required: true })
  userId: string;

  @Prop({ required: true })
  userAccountId: string;

  @Prop({ required: true, enum: ['buy', 'sell'] })
  direction: 'buy' | 'sell';

  @Prop({ required: true })
  amountHbar: number;

  @Prop({ required: true })
  amountPctt: number;

  @Prop({ required: true })
  rate: number;

  @Prop({ default: 0 })
  fee: number;

  @Prop({
    required: true,
    enum: ['pending', 'payment_verified', 'token_transferred', 'completed', 'failed', 'expired'],
    default: 'pending',
  })
  status: string;

  @Prop({ type: String, default: null })
  inboundTxId: string | null;

  @Prop({ type: String, default: null })
  outboundTxId: string | null;

  @Prop({ type: Date, default: null })
  completedAt: Date | null;

  @Prop({ type: String, default: null })
  error: string | null;

  @Prop({ type: Date, default: null })
  expiresAt: Date | null;
}

export const ExchangeOrderSchema = SchemaFactory.createForClass(ExchangeOrder);

// Index for fast lookup by userId and preventing duplicate txId processing
ExchangeOrderSchema.index({ userId: 1, createdAt: -1 });
ExchangeOrderSchema.index({ inboundTxId: 1 }, { sparse: true });
ExchangeOrderSchema.index({ status: 1, expiresAt: 1 });
