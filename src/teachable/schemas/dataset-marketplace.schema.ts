import { Prop, Schema, SchemaFactory } from '@nestjs/mongoose';
import { Document, Types } from 'mongoose';

export type DatasetListingDocument = DatasetListing & Document;

@Schema({ _id: false })
export class DatasetClassPreview {
    @Prop({ required: true })
    name: string;

    @Prop({ required: true, default: 0 })
    sampleCount: number;

    @Prop({ type: [String], default: [] })
    previewThumbnails: string[]; // 3-5 small thumbnails for card previews
}

@Schema({ _id: false })
export class DatasetRating {
    @Prop({ type: Types.ObjectId, ref: 'User', required: true })
    userId: Types.ObjectId;

    @Prop({ required: true, min: 1, max: 5 })
    score: number;

    @Prop({ type: String, default: '' })
    comment: string;

    @Prop({ type: Date, default: Date.now })
    createdAt: Date;
}

@Schema({ timestamps: true })
export class DatasetListing {
    @Prop({ type: Types.ObjectId, ref: 'User', required: true, index: true })
    publisherId: Types.ObjectId;

    @Prop({ required: true })
    publisherName: string;

    @Prop({ required: true })
    name: string;

    @Prop({ required: true, default: '' })
    description: string;

    @Prop({ enum: ['image', 'audio', 'pose'], required: true, index: true })
    modality: string;

    @Prop({ required: true, default: 'other', index: true })
    category: string;

    @Prop({ type: [String], default: [], index: true })
    tags: string[];

    @Prop({ required: true, default: 0, min: 0 })
    price: number; // 0 = free, > 0 = PCTT coin cost

    @Prop({
        type: [DatasetClassPreview],
        default: [],
    })
    classes: DatasetClassPreview[];

    @Prop({ required: true, default: 0 })
    totalSamples: number;

    // Path to the JSON file on disk containing full sample data
    @Prop({ type: String, default: null })
    sampleDataPath: string;

    @Prop({ type: String, default: null })
    coverImage: string; // First preview thumbnail auto-set

    @Prop({ type: Number, default: 0 })
    downloads: number;

    @Prop({ type: Number, default: 0, index: true })
    rating: number; // Average rating

    @Prop({ type: Number, default: 0 })
    ratingCount: number;

    @Prop({
        type: [{
            userId: { type: Types.ObjectId, ref: 'User' },
            score: Number,
            comment: String,
            createdAt: { type: Date, default: Date.now },
        }],
        default: [],
    })
    ratings: DatasetRating[];

    @Prop({ default: false })
    isCurated: boolean; // Platform-provided datasets

    @Prop({ default: true })
    isPublished: boolean;

    // Track which users have purchased/downloaded (for paid datasets)
    @Prop({ type: [{ type: Types.ObjectId, ref: 'User' }], default: [] })
    purchasedBy: Types.ObjectId[];
}

export const DatasetListingSchema = SchemaFactory.createForClass(DatasetListing);

// Text index for search
DatasetListingSchema.index({ name: 'text', description: 'text', tags: 'text' });
// Compound index for common browse queries
DatasetListingSchema.index({ isPublished: 1, modality: 1, category: 1, downloads: -1 });
