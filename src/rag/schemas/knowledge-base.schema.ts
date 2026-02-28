import { Prop, Schema, SchemaFactory } from '@nestjs/mongoose';
import { Document } from 'mongoose';

@Schema({ timestamps: true })
export class KnowledgeBase extends Document {
    @Prop({ required: true })
    userId: string;

    @Prop({ required: true })
    workflowId: string; // Associated workflow

    @Prop({ required: true })
    name: string; // Knowledge base name

    @Prop()
    description: string;

    @Prop({ type: [Object], default: [] })
    files: Array<{
        id: string;
        filename: string;
        originalName: string;
        mimeType: string;
        size: number;
        uploadedAt: Date;
        processed: boolean;
        chunkCount: number;
        path: string;
    }>;

    @Prop({ required: true })
    pineconeNamespace: string; // Unique namespace for this KB

    @Prop({ default: 0 })
    totalChunks: number;

    @Prop({ default: 0 })
    totalTokens: number;

    @Prop({ default: 'active' })
    status: string; // 'active' | 'processing' | 'error'
}

export const KnowledgeBaseSchema = SchemaFactory.createForClass(KnowledgeBase);

// Indexes
KnowledgeBaseSchema.index({ userId: 1 });
KnowledgeBaseSchema.index({ workflowId: 1 });
KnowledgeBaseSchema.index({ pineconeNamespace: 1 });
