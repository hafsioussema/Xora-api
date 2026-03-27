/**
 * Smart Budget Guard — Interfaces & Types
 * Cost estimation, budget control, and generation tracking types.
 */

// ── Complexity & Feature Scoring ──

export type ComplexityLevel = 'simple' | 'medium' | 'complex';

export interface FeatureScore {
  feature: string;
  label: string;
  score: number;       // coin cost for this feature
  detected: boolean;
}

export interface CostEstimation {
  estimatedMin: number;    // lower bound of coin cost
  estimatedMax: number;    // upper bound of coin cost
  complexity: ComplexityLevel;
  featureScores: FeatureScore[];
  totalFeatureScore: number;
  confidencePercent: number; // 0-100
  suggestedBudget: number;
  estimatedAt: string;       // ISO date
}

// ── Budget Control ──

export type ExecutionMode = 'safe' | 'unlimited';

export type BudgetRiskLevel = 'low' | 'medium' | 'high';

export interface BudgetInterval {
  allowedMin: number;
  allowedMax: number;
}

export interface BudgetConfig {
  maxBudget: number;
  executionMode: ExecutionMode;
  interval: BudgetInterval;
  riskLevel: BudgetRiskLevel;
  estimatedSuccessRate: number; // 0-100%
}

export interface BudgetValidation {
  valid: boolean;
  riskLevel: BudgetRiskLevel;
  estimatedSuccessRate: number;
  interval: BudgetInterval;
  warnings: string[];
  suggestion?: string;
}

// ── Real-time Cost Tracking ──

export interface CostTracker {
  sessionId: string;
  totalBudget: number;
  coinsUsed: number;
  coinsRemaining: number;
  percentComplete: number;
  percentBudgetUsed: number;
  currentStep: string;
  steps: CostStep[];
  startedAt: string;
  status: 'running' | 'completed' | 'stopped' | 'over-budget';
}

export interface CostStep {
  name: string;
  coinCost: number;
  startedAt: string;
  completedAt?: string;
  status: 'pending' | 'running' | 'completed' | 'skipped';
}

// ── Adaptive Generation ──

export interface AdaptiveSuggestion {
  originalComplexity: ComplexityLevel;
  suggestedComplexity: ComplexityLevel;
  removedFeatures: string[];
  keptFeatures: string[];
  newEstimatedCost: CostEstimation;
  simplifiedPrompt: string;
}

// ── Generation with Budget ──

export interface BudgetGuardRequest {
  prompt: string;
  maxBudget: number;
  executionMode: ExecutionMode;
  maxIterations?: number;
}

export interface BudgetGuardResponse {
  success: boolean;
  estimation: CostEstimation;
  budgetConfig: BudgetConfig;
  tracker: CostTracker;
  generation?: {
    code: string;
    contractName: string;
    compilation: {
      success: boolean;
      errors: Array<{ message: string; line: number }>;
      abi?: string;
      bytecode?: string;
    };
    iterations: number;
    generationTime: number;
  };
  adaptiveSuggestion?: AdaptiveSuggestion;
  message: string;
  totalCoinsUsed: number;
}

// ── SSE Streaming Events ──

export type BudgetStreamEventType = 'estimation' | 'budget-check' | 'generation-progress' | 'cost-update' | 'adaptive-suggestion' | 'complete' | 'error' | 'budget-warning';

export interface BudgetStreamEvent {
  type: BudgetStreamEventType;
  message: string;
  data?: Partial<BudgetGuardResponse>;
  tracker?: CostTracker;
  timestamp: number;
}
