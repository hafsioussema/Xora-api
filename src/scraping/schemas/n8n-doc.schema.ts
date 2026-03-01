import { Prop, Schema, SchemaFactory } from '@nestjs/mongoose';
import { Document } from 'mongoose';

/**
 * Schema for scraped n8n documentation pages
 */
@Schema({ timestamps: true })
export class N8nDoc extends Document {
    /** Unique URL used as document ID */
    @Prop({ required: true, unique: true })
    url: string;

    /** Page title */
    @Prop({ required: true })
    title: string;

    /**
     * Category: 'node', 'workflow', 'concept', 'integration', 'api'
     */
    @Prop({ required: true })
    category: string;

    /** Full markdown content of the page */
    @Prop()
    content: string;

    /** For Pinecone embedding — concatenated rich text */
    @Prop()
    richText: string;

    /** If category is 'node', this is the n8n node type (e.g., n8n-nodes-base.telegram) */
    @Prop()
    nodeType: string;

    /** Code examples extracted from the page */
    @Prop({ type: [String], default: [] })
    codeExamples: string[];

    /** Internal links found on the page */
    @Prop({ type: [String], default: [] })
    relatedLinks: string[];

    @Prop()
    scrapedAt: Date;

    @Prop()
    embeddedAt: Date;

    @Prop({ default: false })
    isEmbedded: boolean;
}

export const N8nDocSchema = SchemaFactory.createForClass(N8nDoc);

// Text search index for fallback search
N8nDocSchema.index({ url: 1 });
N8nDocSchema.index({ category: 1 });
N8nDocSchema.index({ nodeType: 1 });
N8nDocSchema.index({
    title: 'text',
    content: 'text',
    nodeType: 'text',
}, {
    weights: { title: 10, nodeType: 8, content: 1 },
    name: 'DocTextIndex',
});
