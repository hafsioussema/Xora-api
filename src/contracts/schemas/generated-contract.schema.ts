import { Schema, Prop, SchemaFactory } from '@nestjs/mongoose';
import { Document, Types } from 'mongoose';
import { ContractBlueprint, CompilationResult } from '../../codegen/interfaces/blueprint.interface';

@Schema({ timestamps: true })
export class GeneratedContract extends Document {
  @Prop({ required: true })
  contractName: string;

  @Prop({ required: true })
  userPrompt: string;

  @Prop({ type: Object, required: true })
  blueprint: ContractBlueprint;

  @Prop({ required: true })
  solidityCode: string;

  @Prop({ type: Object, required: true })
  compilation: CompilationResult;

  @Prop({ required: true })
  success: boolean;

  @Prop({ default: 1 })
  totalIterations: number;

  @Prop()
  abi?: string;

  @Prop()
  bytecode?: string;

  @Prop({ default: new Date() })
  generatedAt: Date;

  @Prop()
  userId?: string;

  @Prop()
  tags?: string[];

  @Prop({ type: String, enum: ['draft', 'validated', 'deployed', 'archived'], default: 'draft' })
  status: 'draft' | 'validated' | 'deployed' | 'archived';

  @Prop()
  deploymentAddress?: string;

  @Prop()
  deploymentNetwork?: string;

  @Prop()
  deploymentHash?: string;

  @Prop({ type: Object })
  metadata?: Record<string, any>;

  @Prop({ type: Object })
  auditResult?: Record<string, any>;

  @Prop()
  lastAuditedAt?: Date;
}

export const GeneratedContractSchema = SchemaFactory.createForClass(GeneratedContract);

// Create indexes
GeneratedContractSchema.index({ contractName: 1 });
GeneratedContractSchema.index({ userId: 1, createdAt: -1 });
GeneratedContractSchema.index({ success: 1, status: 1 });
GeneratedContractSchema.index({ deploymentNetwork: 1, deploymentAddress: 1 });
