import { Prop, Schema, SchemaFactory } from '@nestjs/mongoose';
import { Document, Types } from 'mongoose';

export type NFTDocument = NFT & Document & {
  createdAt: Date;
  updatedAt: Date;
};

@Schema({ timestamps: true })
export class NFT {
  @Prop({ required: true })
  prompt: string;

  @Prop({ required: true })
  modelId: string;

  @Prop({ required: true })
  supply: number;

  @Prop({ type: [String], default: [] })
  styles: string[];

  @Prop({ required: true })
  imageUrl: string;

  @Prop({ required: true })
  userId: string;

  @Prop({ default: false })
  isDeployed: boolean;

  @Prop()
  transactionHash?: string;

  @Prop()
  contractAddress?: string;

  @Prop()
  tokenId?: string;

  @Prop()
  ipfsImageUrl?: string;

  @Prop()
  tokenURI?: string;

  @Prop()
  hederaTokenId?: string;

  @Prop()
  hederaSerialNumber?: number;

  @Prop({ type: Object })
  metadata?: {
    name: string;
    description: string;
    attributes?: Array<{
      trait_type: string;
      value: string;
    }>;
  };

  @Prop({ default: 1 })
  creditsUsed: number;

  @Prop({ default: false })
  web3Minted: boolean;

  @Prop()
  web3TxHash?: string;

  @Prop({ default: false })
  solanaMinted: boolean;

  @Prop()
  solanaTxHash?: string;

  @Prop({ default: true })
  generatorDraft: boolean;
}

export const NFTSchema = SchemaFactory.createForClass(NFT);

// Index for faster queries
NFTSchema.index({ userId: 1, createdAt: -1 });
NFTSchema.index({ modelId: 1 });
