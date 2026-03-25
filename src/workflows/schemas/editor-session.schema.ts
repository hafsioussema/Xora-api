import { Prop, Schema, SchemaFactory } from '@nestjs/mongoose';
import { Document } from 'mongoose';
import { ApiProperty } from '@nestjs/swagger';

export type EditorSessionDocument = EditorSession & Document;

/**
 * Schema for n8n editor sessions.
 * Stores JWT session tokens that authorize iframe access to n8n workflows.
 * Sessions are scoped to a user and a set of allowed workflow IDs.
 */
@Schema({ timestamps: true })
export class EditorSession {
  @ApiProperty({ example: '65c123...', description: 'ID of the user who owns this session' })
  @Prop({ required: true, index: true })
  userId: string;

  @ApiProperty({ description: 'JWT session token used to authenticate iframe requests' })
  @Prop({ required: true, unique: true, index: true })
  sessionToken: string;

  @ApiProperty({ description: 'Expiration date of this session' })
  @Prop({ required: true })
  expiresAt: Date;

  @ApiProperty({ description: 'n8n workflow IDs this session is allowed to access' })
  @Prop({ type: [String], default: [] })
  allowedWorkflowIds: string[];

  @ApiProperty({ description: 'Whether this session has been manually revoked' })
  @Prop({ default: false })
  isRevoked: boolean;

  @ApiProperty({ description: 'IP address of the client that created this session' })
  @Prop()
  ipAddress: string;

  @ApiProperty({ description: 'User-Agent of the client that created this session' })
  @Prop()
  userAgent: string;
}

export const EditorSessionSchema = SchemaFactory.createForClass(EditorSession);

// TTL index: MongoDB automatically deletes documents when expiresAt is reached
EditorSessionSchema.index({ expiresAt: 1 }, { expireAfterSeconds: 0 });
