import { Prop, Schema, SchemaFactory } from '@nestjs/mongoose';
import { Document, Schema as MongooseSchema } from 'mongoose';

/** One embedded message — mirrors PromptChain-web ChatMessage shape */
@Schema({ _id: false })
export class StoredChatMessage {
  @Prop({ required: true })
  id: string;

  @Prop({ required: true })
  role: string;

  @Prop({ required: true })
  content: string;

  @Prop({ required: true })
  type: string;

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
}

const StoredChatMessageSchema = SchemaFactory.createForClass(StoredChatMessage);

@Schema({ timestamps: true, collection: 'omni_chat_sessions' })
export class OmniChatSession extends Document {
  @Prop({ required: true, unique: true, index: true })
  userId: string;

  @Prop({ type: [StoredChatMessageSchema], default: [] })
  messages: StoredChatMessage[];
}

export const OmniChatSessionSchema = SchemaFactory.createForClass(OmniChatSession);
