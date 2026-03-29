import { Prop, Schema, SchemaFactory } from '@nestjs/mongoose';
import { Document, Types } from 'mongoose';

export type WorkflowVersionDocument = WorkflowVersion & Document;

@Schema({ _id: true, timestamps: true })
export class WorkflowVersion {
  @Prop({ type: Types.ObjectId, auto: true })
  _id?: Types.ObjectId;

  @Prop({ required: true })
  versionNumber: number;

  @Prop({ type: Object, required: true })
  workflowSnapshot: Record<string, any>;

  @Prop({ required: true })
  message: string;

  @Prop({ required: true })
  author: string;

  @Prop({
    type: {
      nodesAdded: Number,
      nodesRemoved: Number,
      connectionsChanged: Number
    },
    default: {
      nodesAdded: 0,
      nodesRemoved: 0,
      connectionsChanged: 0
    }
  })
  changes: {
    nodesAdded: number;
    nodesRemoved: number;
    connectionsChanged: number;
  };

  @Prop({ type: String, enum: ['major', 'minor'], default: 'minor' })
  type: 'major' | 'minor';

  @Prop({ type: Date, default: () => new Date() })
  createdAt: Date;

  @Prop({ type: [String], default: [] })
  tags: string[];
}

export const WorkflowVersionSchema = SchemaFactory.createForClass(WorkflowVersion);
