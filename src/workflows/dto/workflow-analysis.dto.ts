/**
 * Data Transfer Objects and Interfaces for Workflow Analysis
 */

export type RecommendationCategory =
  | 'security'
  | 'performance'
  | 'cost'
  | 'error-handling'
  | 'efficiency';

export type ImpactLevel = 'High' | 'Medium' | 'Low';
export type EffortLevel = 'Easy' | 'Medium' | 'Hard';

/**
 * Base recommendation (before AI enrichment)
 */
export interface Recommendation {
  id: string;
  category: RecommendationCategory;
  title: string;
  description: string;
  affectedNodeIds: string[];
  priority?: number; // 1-10
}

/**
 * Scored recommendation (after AI enrichment)
 */
export interface ScoredRecommendation {
  id: string;
  category: RecommendationCategory;
  title: string;
  description: string;
  impact: ImpactLevel;
  impactScore: number; // 0-10
  effort: EffortLevel;
  effortScore: number; // 0-10
  estimatedSavings?: string; // "saves $50/month" or "2x faster"
  whyThisHelps: string; // Detailed explanation
  preview: {
    changes: string[]; // e.g., ["Add error handler to Airtable node"]
    affectedNodeIds: string[]; // n8n node IDs
    visualChange: string; // What user will see in editor
  };
  implementation?: {
    nodesToAdd?: any[]; // New nodes to add
    nodesToRemove?: string[]; // Node IDs to remove
    nodesToModify?: any[]; // Nodes to update
  };
}

/**
 * Category grouping
 */
export interface AnalysisByCategory {
  security: ScoredRecommendation[];
  performance: ScoredRecommendation[];
  cost: ScoredRecommendation[];
  'error-handling': ScoredRecommendation[];
  efficiency: ScoredRecommendation[];
}

/**
 * Category score details
 */
export interface CategoryScore {
  score: number; // 0-10
  recommendationCount: number;
  topRecommendation?: ScoredRecommendation;
}

/**
 * Full analysis result
 */
export interface WorkflowAnalysisResult {
  workflowId: string;
  workflowName: string;
  analyzedAt: Date;
  scores: {
    overall: number; // 0-10 weighted average
    security: number;
    performance: number;
    cost: number;
    errorHandling: number;
    efficiency: number;
  };
  recommendations: ScoredRecommendation[];
  categorized: AnalysisByCategory;
  summary: string; // AI-generated 2-3 sentence summary
  stats: {
    totalRecommendations: number;
    estimatedMonthlySavings?: number;
    performanceImprovement?: string;
    criticalSecurityIssues: number;
  };
}

/**
 * DTO for analyze endpoint
 */
export class AnalyzeWorkflowDto {
  workflowId: string;
}

/**
 * Result of applying recommendations
 */
export interface ApplyResult {
  success: boolean;
  appliedRecommendations: string[]; // recommendation IDs
  changedWorkflow: any; // Updated n8n workflow
  errors?: string[];
  syncedToN8n: boolean;
  mode?: 'legacy' | 'regenerate';
  allIssuesResolved?: boolean;
  blockingIssues?: ScoredRecommendation[];
  reanalysis?: WorkflowAnalysisResult;
  attemptId?: string;
}

/**
 * DTO for apply-all endpoint
 */
export class ApplyAllRecommendationsDto {
  recommendations: ScoredRecommendation[];
}

/**
 * DTO for apply-single endpoint
 */
export class ApplySingleRecommendationDto {
  recommendation: ScoredRecommendation;
}
