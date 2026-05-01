import { Prop, Schema, SchemaFactory } from '@nestjs/mongoose';
import { Document, Schema as MongooseSchema } from 'mongoose';

export type PctIdempotencyDocument = PctIdempotency & Document;

@Schema({ timestamps: true })
export class PctIdempotency {
  @Prop({ required: true, unique: true, index: true })
  idempotencyKey: string;

  @Prop({ required: true, enum: ['PENDING', 'SUCCESS', 'FAILED'] })
  status: string;

  @Prop({ type: MongooseSchema.Types.Mixed })
  result?: any;

  @Prop()
  error?: string;

  @Prop({ type: Date })
  lockedUntil?: Date;

  @Prop({ type: Date, expires: 86400, default: Date.now })
  createdAt: Date;
}

export const PctIdempotencySchema = SchemaFactory.createForClass(PctIdempotency);
