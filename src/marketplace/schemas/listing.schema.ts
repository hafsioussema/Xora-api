import { Prop, Schema, SchemaFactory } from '@nestjs/mongoose';
import { Document } from 'mongoose';

export type ListingDocument = Listing & Document & { createdAt: Date; updatedAt: Date };

export type ListingStatus = 'active' | 'sold' | 'cancelled';
export type SupportedCurrency = 'ETH' | 'HBAR' | 'MATIC' | 'SOL' | 'BNB';
export type SupportedChain = 'ethereum' | 'hedera' | 'polygon' | 'solana' | 'binance';

const SUPPORTED_CURRENCIES: SupportedCurrency[] = ['ETH', 'HBAR', 'MATIC', 'SOL', 'BNB'];
const SUPPORTED_CHAINS: SupportedChain[] = ['ethereum', 'hedera', 'polygon', 'solana', 'binance'];
const LISTING_STATUSES: ListingStatus[] = ['active', 'sold', 'cancelled'];

@Schema({ timestamps: true })
export class Listing {
    @Prop({ required: true })
    sellerId: string;

    /** Optional reference to an in-platform generated NFT */
    @Prop()
    nftId?: string;

    // Denormalized fields for fast reads / external NFTs
    @Prop({ required: true })
    imageUrl: string;

    @Prop({ required: true })
    name: string;

    @Prop()
    description?: string;

    @Prop({ required: true, type: Number })
    price: number;

    @Prop({ type: String, required: true, enum: SUPPORTED_CURRENCIES, default: 'ETH' })
    currency: SupportedCurrency;

    @Prop({ type: String, required: true, enum: SUPPORTED_CHAINS, default: 'ethereum' })
    blockchain: SupportedChain;

    /** Contract address of the NFT (on-chain) */
    @Prop()
    contractAddress?: string;

    /** Token ID on the blockchain */
    @Prop()
    tokenId?: string;

    @Prop({ type: String, enum: LISTING_STATUSES, default: 'active' })
    status: ListingStatus;

    /** IPFS URI for metadata */
    @Prop()
    tokenURI?: string;

    /** The seller's wallet address */
    @Prop()
    sellerAddress?: string;
}

export const ListingSchema = SchemaFactory.createForClass(Listing);

ListingSchema.index({ status: 1, createdAt: -1 });
ListingSchema.index({ sellerId: 1 });
ListingSchema.index({ blockchain: 1, currency: 1 });
