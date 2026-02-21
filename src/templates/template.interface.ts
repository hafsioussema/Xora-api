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

/**
 * Feature Extension — toggleable feature that injects code into the contract
 */
export interface FeatureExtension {
  id: string;
  name: string;
  description: string;
  category: 'security' | 'access' | 'utility' | 'compliance' | 'gas' | 'upgrade';
  incompatibleWith?: string[]; // IDs of mutually exclusive features
  requires?: string[]; // IDs of features this depends on
  imports: string[]; // Solidity imports added
  inheritances: string[]; // Contract inheritances added (e.g., "ERC20Pausable")
  constructorCode?: string; // Code inserted in constructor
  bodyCode: string; // Functions/modifiers inserted in contract body
  overrides?: string[]; // Function names that need override adjustment
  parameters?: TemplateParameter[]; // Extra parameters when feature is enabled
  gasImpact: 'none' | 'low' | 'medium' | 'high';
  securityNotes?: string;
}

/**
 * Custom event definition for event customization
 */
export interface CustomEventDef {
  id: string;
  name: string;
  description: string;
  parameters: { name: string; type: string; indexed: boolean }[];
  emitLocations: string[]; // function names where emit is suggested
}

/**
 * Network-specific configuration
 */
export interface NetworkConfig {
  chainId: number;
  name: string;
  rpcUrl: string;
  explorerUrl: string;
  nativeCurrency: string;
  recommended: boolean;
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

  // Advanced customization
  features?: FeatureExtension[]; // Toggleable features
  customEvents?: CustomEventDef[]; // Custom events user can add
  supportedNetworks?: NetworkConfig[]; // Target networks
  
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
