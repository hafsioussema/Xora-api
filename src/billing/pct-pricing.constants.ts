export type BillableFeature =
  | 'contract-generation'
  | 'workflow-generation'
  | 'workflow-ai-edit'
  | 'screenshot-analysis'
  | 'sketch-analysis'
  | 'workflow-analysis'
  | 'security-audit'
  | 'gas-optimization';

export type BillingComplexity = 'simple' | 'medium' | 'complex';

export interface FeaturePricing {
  basePct: number;
  minPct: number;
  maxPct: number;
}

export const COMPLEXITY_MULTIPLIERS: Record<BillingComplexity, number> = {
  simple: 1.0,
  medium: 1.5,
  complex: 2.2,
};

export const FEATURE_PRICING: Record<BillableFeature, FeaturePricing> = {
  'contract-generation': { basePct: 30, minPct: 25, maxPct: 140 },
  'workflow-generation': { basePct: 14, minPct: 10, maxPct: 45 },
  'workflow-ai-edit': { basePct: 7, minPct: 5, maxPct: 18 },
  'screenshot-analysis': { basePct: 22, minPct: 16, maxPct: 55 },
  'sketch-analysis': { basePct: 20, minPct: 15, maxPct: 50 },
  'workflow-analysis': { basePct: 8, minPct: 6, maxPct: 20 },
  'security-audit': { basePct: 12, minPct: 8, maxPct: 30 },
  'gas-optimization': { basePct: 9, minPct: 6, maxPct: 22 },
};
