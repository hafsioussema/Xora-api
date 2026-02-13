/**
 * Template Structure for Smart Contracts
 * Used in Phase 2: Template Selection with RAG
 */

export interface TemplateParameter {
  key: string;
  label: string;
  type: 'string' | 'number' | 'boolean' | 'enum';
  description: string;
  required: boolean;
  defaultValue?: any;
  enum?: string[]; // For enum types
  pattern?: string; // For string validation
  min?: number; // For number types
  max?: number;
}

export interface SmartContractTemplate {
  // Metadata
  id: string;
  name: string;
  category: 'token' | 'nft' | 'dao' | 'defi' | 'governance' | 'other';
  version: string;
  description: string;
  tags: string[];
  
  // Template content
  baseCode: string; // Core Solidity code
  imports: string[]; // OpenZeppelin imports needed
  
  // Parameter schema for dynamic form generation
  parameters: TemplateParameter[];
  
  // Metadata for selection
  complexity: 'beginner' | 'intermediate' | 'advanced';
  estimatedGasUsage: string; // E.g., "2.5M"
  auditStatus: 'reviewed' | 'pending' | 'none';
  lastUpdated: string; // ISO date
  
  // For template matching (Phase 2)
  matchKeywords: string[]; // Words that trigger this template
  relatedFeatures: string[]; // Features from Phase 1 analysis
}

export interface TemplateSelectionResult {
  templateId: string;
  matchScore: number; // 0-100
  matchedKeywords: string[];
  foundParameters: string[]; // Parameters that were auto-detected
}
