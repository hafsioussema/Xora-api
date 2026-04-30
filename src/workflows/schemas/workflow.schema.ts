import { Prop, Schema, SchemaFactory } from '@nestjs/mongoose';
import { Document, Types } from 'mongoose';
import { ApiProperty } from '@nestjs/swagger';
import { WorkflowVersion, WorkflowVersionSchema } from './workflow-version.schema';

export type WorkflowDocument = Workflow & Document;

@Schema({ _id: false })
export class WorkflowAssistantMessage {
  @Prop({ required: true })
  id: string;

  @Prop({ type: String, required: true, enum: ['user', 'assistant'] })
  role: 'user' | 'assistant';

  @Prop({ required: true })
  content: string;

  @Prop({ type: String, required: true, default: 'message', enum: ['message', 'clarification', 'proposal', 'status'] })
  type: 'message' | 'clarification' | 'proposal' | 'status';

  @Prop({ default: Date.now })
  createdAt: Date;
}

const WorkflowAssistantMessageSchema = SchemaFactory.createForClass(WorkflowAssistantMessage);

@Schema({ _id: false })
export class WorkflowAssistantThread {
  @Prop({ type: [WorkflowAssistantMessageSchema], default: [] })
  messages: WorkflowAssistantMessage[];

  @Prop({ default: false })
  readyToApply: boolean;

  @Prop({ type: String, default: null })
  pendingInstruction?: string | null;

  @Prop({ type: String, default: null })
  pendingSuggestion?: string | null;

  @Prop({ default: Date.now })
  updatedAt: Date;
}

const WorkflowAssistantThreadSchema = SchemaFactory.createForClass(WorkflowAssistantThread);

@Schema({ timestamps: true })
export class Workflow {
  @ApiProperty({ example: 'Bot Immobilier', description: 'Nom du workflow' })
  @Prop({ required: true })
  name: string;

  @ApiProperty({ example: 'Collecte de leads pour appartements', description: 'Description du bot' })
  @Prop()
  description: string;

  @ApiProperty({ example: '65c123...', description: 'ID de l\'utilisateur propriétaire' })
  @Prop({ required: true })
  userId: string;

  @ApiProperty({ example: '12345', description: 'ID du workflow sur l\'instance n8n' })
  @Prop()
  n8nWorkflowId: string;

  @ApiProperty({ example: true, description: 'Si le workflow est actif sur n8n' })
  @Prop({ default: false })
  n8nActive: boolean;

  @ApiProperty({ enum: ['telegram', 'whatsapp', 'discord', 'manual', 'n8n-import'], description: 'Type de trigger' })
  @Prop({ required: true, enum: ['telegram', 'whatsapp', 'discord', 'manual', 'n8n-import'] })
  triggerType: string;

  @ApiProperty({ example: 'telegram-lead-collector', description: 'ID du template source' })
  @Prop()
  templateId: string;

  @ApiProperty({ description: 'Structure JSON complète du workflow n8n' })
  @Prop({ type: Object })
  n8nWorkflowJson: Record<string, any>;

  @ApiProperty({ example: true, description: 'Statut global du bot' })
  @Prop({ default: true })
  isActive: boolean;

  @ApiProperty({ example: 'success', description: 'Statut de configuration automatique du webhook (WhatsApp)' })
  @Prop()
  webhookConfigStatus: string;

  @ApiProperty({ description: 'Métadonnées (tokens, IDs de credentials, etc.)' })
  @Prop({ type: Object })
  metadata: Record<string, any>;

  @ApiProperty({ description: 'Array of workflow version snapshots' })
  @Prop({ type: [WorkflowVersionSchema], default: [] })
  versions: WorkflowVersion[];

  @ApiProperty({ description: 'ID of the currently active version' })
  @Prop({ type: Types.ObjectId })
  currentVersionId: Types.ObjectId;

  @ApiProperty({ description: 'Workflow-scoped assistant conversation state', required: false })
  @Prop({ type: WorkflowAssistantThreadSchema, default: () => ({ messages: [], readyToApply: false, pendingInstruction: null, pendingSuggestion: null }) })
  assistantThread?: WorkflowAssistantThread;
}

export const WorkflowSchema = SchemaFactory.createForClass(Workflow);
