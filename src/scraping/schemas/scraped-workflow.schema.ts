import { Prop, Schema, SchemaFactory } from '@nestjs/mongoose';
import { Document } from 'mongoose';

@Schema({ timestamps: true })
export class ScrapedWorkflow extends Document {
    @Prop({ required: true, unique: true })
    id: string;

    @Prop({ required: true })
    source: string; // 'n8n.io' or 'n8nworkflows.xyz'

    @Prop({ required: true })
    url: string;

    @Prop({ required: true })
    title: string;

    @Prop()
    description: string;

    @Prop()
    richDescription: string; // For embedding

    @Prop()
    category: string;

    @Prop({ type: [String], default: [] })
    integrations: string[];

    @Prop({ type: [String], default: [] })
    platforms: string[];

    @Prop({ type: [String], default: [] })
    features: string[];

    @Prop({ type: [String], default: [] })
    tags: string[];

    @Prop()
    useCase: string;

    @Prop()
    nodeCount: number;

    @Prop({ type: Object })
    workflowJson: any;

    @Prop()
    scrapedAt: Date;

    @Prop()
    embeddedAt: Date;

    @Prop({ default: false })
    isEmbedded: boolean;
}

export const ScrapedWorkflowSchema = SchemaFactory.createForClass(ScrapedWorkflow);

// Create indexes
ScrapedWorkflowSchema.index({ source: 1 });
ScrapedWorkflowSchema.index({ category: 1 });
ScrapedWorkflowSchema.index({ platforms: 1 });
ScrapedWorkflowSchema.index({ integrations: 1 });
ScrapedWorkflowSchema.index({
    title: 'text',
    description: 'text',
    integrations: 'text',
    category: 'text'
}, {
    weights: {
        title: 10,
        integrations: 5,
        category: 3,
        description: 1
    },
    name: 'WorkflowTextIndex'
});
