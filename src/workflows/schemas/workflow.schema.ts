import { Prop, Schema, SchemaFactory } from '@nestjs/mongoose';
import { Document } from 'mongoose';

export type WorkflowDocument = Workflow & Document;

@Schema({ timestamps: true })
export class Workflow {
  @Prop({ required: true })
  name: string;

  @Prop()
  description: string;

  @Prop({ required: true })
  userId: string;

  @Prop()
  n8nWorkflowId: string;

  @Prop({ default: false })
  n8nActive: boolean;

  @Prop({ required: true, enum: ['telegram', 'whatsapp', 'manual', 'n8n-import'] })
  triggerType: string;

  @Prop()
  templateId: string; // The ID of the template used (or 'custom')

  @Prop({ type: Object })
  n8nWorkflowJson: Record<string, any>; // Store full n8n JSON for sync

  @Prop({ default: true })
  isActive: boolean;

  @Prop({ type: Object })
  metadata: Record<string, any>; // Store extra data like bot tokens, prompts used, etc.
}

export const WorkflowSchema = SchemaFactory.createForClass(Workflow);
