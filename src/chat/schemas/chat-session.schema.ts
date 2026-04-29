import { Prop, Schema, SchemaFactory } from '@nestjs/mongoose';
import { Document, Schema as MongooseSchema, Types } from 'mongoose';

/** One embedded message — mirrors PromptChain-web ChatMessage shape */
@Schema({ _id: false })
export class ChatMessage {
  @Prop({ required: true })
  id: string;

  @Prop({ type: String, required: true, enum: ['user', 'model', 'assistant'] })
  role: 'user' | 'model' | 'assistant';

  @Prop({ required: true })
  content: string;

  @Prop({ type: String, required: true, default: 'text', enum: ['text', 'tool_call', 'error', 'cost_confirm'] })
  type: 'text' | 'tool_call' | 'error' | 'cost_confirm';

  @Prop()
  tool?: string;

  @Prop({ type: MongooseSchema.Types.Mixed })
  data?: unknown;

  @Prop()
  pendingConfirmationId?: string;

  @Prop({ type: MongooseSchema.Types.Mixed })
  costs?: unknown;

  @Prop()
  buyPctPath?: string;

  @Prop({ default: Date.now })
  createdAt: Date;
}

const ChatMessageSchema = SchemaFactory.createForClass(ChatMessage);

@Schema({ timestamps: true, collection: 'chat_sessions' })
export class ChatSession extends Document {
  @Prop({ required: true, index: true })
  userId: string;

  @Prop({ required: true, default: () => `Chat ${new Date().toLocaleDateString()}` })
  title: string;

  @Prop({ type: [ChatMessageSchema], default: [] })
  messages: ChatMessage[];

  @Prop({ default: false })
  pinned: boolean;

  @Prop({ default: 0 })
  messageCount: number;

  @Prop()
  lastMessageAt?: Date;

  @Prop()
  preview?: string; // Preview of last message

  // Timestamps
  createdAt?: Date;
  updatedAt?: Date;
}

export const ChatSessionSchema = SchemaFactory.createForClass(ChatSession);

// Create indexes
ChatSessionSchema.index({ userId: 1, pinned: -1, updatedAt: -1 });
ChatSessionSchema.index({ userId: 1, updatedAt: -1 });
