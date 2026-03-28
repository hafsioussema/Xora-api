/**
 * Screenshot & Sketch Analysis DTOs
 * For AI-powered workflow generation from images and diagrams
 */

import { IsArray, IsNotEmpty, IsObject, IsOptional, IsString } from 'class-validator';

// ==================== INPUT DTOs ====================

export class ScreenshotUploadDto {
  file: Express.Multer.File;
  userNotes?: string;
}

export class SketchGenerateDto {
  sketchData: string; // Canvas JSON or SVG
  userNotes?: string;
}

export class ValidateImageQualityDto {
  file: Express.Multer.File;
}

// ==================== ANALYSIS DTOs ====================

export interface DetectedWorkflowStep {
  id: string;
  order: number;
  description: string;
  suggestedNodeType: string; // 'webhook', 'http', 'email', 'code', 'db', 'filter', 'merge', etc.
  confidence: 'high' | 'medium' | 'low';
  detectedServices?: string[]; // ['Gmail', 'Salesforce', 'Slack', 'API']
  ambiguities?: string[]; // What's unclear about this step
}

export interface WorkflowStructureAnalysis {
  detectedSteps: DetectedWorkflowStep[];
  overallStructureConfidence: 'clear' | 'unclear' | 'corrupted';
  qualityIssues?: string[]; // 'Low resolution', 'Partially obscured', 'Too complex'
  sourceType: 'screenshot' | 'sketch';
  rawDescription: string; // What the AI observed
}

export interface QualityReport {
  quality: 'good' | 'fair' | 'poor';
  warnings?: string[];
  estimatedUsability: number; // 0-100
}

// ==================== CORRECTION & GENERATION DTOs ====================

export interface StepCorrection {
  stepId: string;
  correctedDescription?: string;
  selectedService?: string; // User-chosen provider from detected options
}

export class WorkflowCorrectionDto {
  analysis: WorkflowStructureAnalysis;
  userCorrections: StepCorrection[];
}

// ==================== OUTPUT DTOs ====================

export interface WorkflowPreviewDto {
  workflow: any; // n8n workflow JSON
  analysis: WorkflowStructureAnalysis;
  correctionsMade: boolean;
  suggestedIntegrations: string[];
}

export class ApplyScreenshotWorkflowDto {
  @IsString()
  @IsNotEmpty()
  name: string;

  @IsObject()
  analysis: WorkflowStructureAnalysis;

  @IsOptional()
  @IsArray()
  corrections?: StepCorrection[];

  @IsOptional()
  @IsObject()
  workflow?: any;
}

export interface ApplyScreenshotResponseDto {
  workflow: any; // Full workflow object
  id: string;
  workflowId?: string;
  message: string;
}
