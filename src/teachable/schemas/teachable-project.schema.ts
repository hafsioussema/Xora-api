import { Prop, Schema, SchemaFactory } from '@nestjs/mongoose';
import { Document, Types } from 'mongoose';

export type TeachableProjectDocument = TeachableProject & Document;

@Schema({ timestamps: true })
export class TeachableProject {
    @Prop({ type: Types.ObjectId, ref: 'User', required: true, index: true })
    userId: Types.ObjectId;

    @Prop({ required: true, default: 'My Teachable Model' })
    name: string;

    @Prop({ enum: ['image', 'audio', 'pose'], default: 'image' })
    modality: string;

    @Prop({
        type: [{
            id: String,
            name: String,
            sampleCount: Number,
        }],
        default: [],
    })
    classes: { id: string; name: string; sampleCount: number }[];

    @Prop({ type: String, default: '{}' })
    modelWeights: string;

    @Prop({
        type: {
            epochs: { type: Number, default: 50 },
            learningRate: { type: Number, default: 0.001 },
            batchSize: { type: Number, default: 16 },
        },
        default: { epochs: 50, learningRate: 0.001, batchSize: 16 },
    })
    hyperparameters: { epochs: number; learningRate: number; batchSize: number };

    @Prop({ type: String, unique: true, sparse: true })
    shareToken: string;

    @Prop({ default: false })
    isPublic: boolean;

    // ── API Deployment ──

    @Prop({ type: String, unique: true, sparse: true, index: true })
    apiKey: string;

    @Prop({ default: false })
    isDeployed: boolean;

    @Prop({ type: String, default: null })
    deployedModelTopology: string;

    @Prop({ type: String, default: null })
    deployedModelWeightSpecs: string;

    @Prop({ type: String, default: null })
    deployedModelWeightData: string;

    @Prop({
        type: [{
            index: Number,
            id: String,
            name: String,
        }],
        default: [],
    })
    deployedClassLabels: { index: number; id: string; name: string }[];

    @Prop({ type: Number, default: 0 })
    apiCallCount: number;
}

export const TeachableProjectSchema = SchemaFactory.createForClass(TeachableProject);
