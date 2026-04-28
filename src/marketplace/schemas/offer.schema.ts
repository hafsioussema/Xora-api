import { Prop, Schema, SchemaFactory } from '@nestjs/mongoose';
import { Document } from 'mongoose';

export type OfferDocument = Offer & Document & { createdAt: Date };

export type OfferStatus = 'pending' | 'accepted' | 'rejected' | 'expired';

const OFFER_STATUSES: OfferStatus[] = ['pending', 'accepted', 'rejected', 'expired'];

@Schema({ timestamps: { createdAt: true, updatedAt: false } })
export class Offer {
    @Prop({ required: true })
    listingId: string;

    @Prop({ required: true })
    buyerId: string;

    @Prop({ required: true, type: Number })
    amount: number;

    @Prop({ required: true })
    currency: string;

    @Prop({ type: String, enum: OFFER_STATUSES, default: 'pending' })
    status: OfferStatus;

    @Prop()
    expiresAt?: Date;

    /** Buyer's wallet address */
    @Prop()
    buyerAddress?: string;
}

export const OfferSchema = SchemaFactory.createForClass(Offer);

OfferSchema.index({ listingId: 1, status: 1 });
OfferSchema.index({ buyerId: 1 });
