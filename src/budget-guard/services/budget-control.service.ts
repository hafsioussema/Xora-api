import { Injectable, Logger } from '@nestjs/common';
import {
  BudgetConfig,
  BudgetInterval,
  BudgetRiskLevel,
  BudgetValidation,
  CostEstimation,
  CostTracker,
  CostStep,
  ExecutionMode,
  AdaptiveSuggestion,
  ComplexityLevel,
} from '../interfaces/budget-guard.interface';
import { CostEstimationService } from './cost-estimation.service';
import { v4 as uuidv4 } from 'uuid';

/**
 * BudgetControlService
 *
 * Core budget enforcement engine:
 * - Validates user budget against estimation
 * - Computes allowed intervals and risk levels
 * - Tracks real-time coin consumption
 * - Enforces hard stop in safe mode
 * - Provides adaptive suggestions when budget is too low
 */
@Injectable()
export class BudgetControlService {
  private readonly logger = new Logger(BudgetControlService.name);

  /** Active cost trackers keyed by sessionId */
  private readonly activeSessions = new Map<string, CostTracker>();

  constructor(private readonly costEstimation: CostEstimationService) {}

  // ────────────────────────────────────────────
  // Budget Validation & Configuration
  // ────────────────────────────────────────────

  /**
   * Validate a user-supplied budget against the cost estimation.
   * Returns risk level, success rate, allowed interval, and warnings.
   */
  validateBudget(maxBudget: number, estimation: CostEstimation): BudgetValidation {
    const interval = this.computeInterval(estimation);
    const warnings: string[] = [];
    let suggestion: string | undefined;

    // Reject clearly insufficient budgets
    if (maxBudget < interval.allowedMin) {
      warnings.push(
        `Budget ${maxBudget} coins is below the minimum allowed (${interval.allowedMin}). Generation will likely fail or produce a simplified contract.`,
      );
      suggestion = `Increase your budget to at least ${interval.allowedMin} coins, or request a simpler contract.`;
    }

    // Warn for overly generous budgets
    if (maxBudget > interval.allowedMax * 1.5) {
      warnings.push(
        `Budget ${maxBudget} coins is much higher than needed (max ~${interval.allowedMax}). You won't overspend, but you're reserving more than necessary.`,
      );
    }

    const riskLevel = this.assessRisk(maxBudget, estimation);
    const estimatedSuccessRate = this.computeSuccessRate(maxBudget, estimation);

    return {
      valid: maxBudget >= interval.allowedMin,
      riskLevel,
      estimatedSuccessRate,
      interval,
      warnings,
      suggestion,
    };
  }

  /**
   * Build a full BudgetConfig from user input + estimation.
   */
  buildConfig(
    maxBudget: number,
    executionMode: ExecutionMode,
    estimation: CostEstimation,
  ): BudgetConfig {
    const interval = this.computeInterval(estimation);
    const riskLevel = this.assessRisk(maxBudget, estimation);
    const estimatedSuccessRate = this.computeSuccessRate(maxBudget, estimation);

    return {
      maxBudget,
      executionMode,
      interval,
      riskLevel,
      estimatedSuccessRate,
    };
  }

  /**
   * Compute the allowed budget interval from an estimation.
   *   estimation 40–55 → allowed 35–65 (±15% padding on each side)
   */
  computeInterval(estimation: CostEstimation): BudgetInterval {
    const padding = Math.max(5, Math.round(estimation.estimatedMin * 0.15));
    return {
      allowedMin: Math.max(5, estimation.estimatedMin - padding),
      allowedMax: estimation.estimatedMax + padding + 10,
    };
  }

  /**
   * Assess risk level from user budget vs estimation.
   */
  assessRisk(maxBudget: number, estimation: CostEstimation): BudgetRiskLevel {
    const midpoint = (estimation.estimatedMin + estimation.estimatedMax) / 2;
    const ratio = maxBudget / midpoint;

    if (ratio >= 1.3) return 'low';
    if (ratio >= 0.9) return 'medium';
    return 'high';
  }

  /**
   * Estimated probability (0-100) that the generation will complete within budget.
   */
  computeSuccessRate(maxBudget: number, estimation: CostEstimation): number {
    if (maxBudget >= estimation.estimatedMax * 1.2) return 98;
    if (maxBudget >= estimation.estimatedMax) return 92;
    if (maxBudget >= estimation.suggestedBudget) return 80;
    if (maxBudget >= estimation.estimatedMin) return 60;
    if (maxBudget >= estimation.estimatedMin * 0.7) return 30;
    return 10;
  }

  // ────────────────────────────────────────────
  // Real-Time Cost Tracking
  // ────────────────────────────────────────────

  /**
   * Create a new tracking session.
   */
  createSession(totalBudget: number, steps: string[]): CostTracker {
    const sessionId = uuidv4();

    const costSteps: CostStep[] = steps.map(name => ({
      name,
      coinCost: 0,
      startedAt: new Date().toISOString(),
      status: 'pending' as const,
    }));

    const tracker: CostTracker = {
      sessionId,
      totalBudget,
      coinsUsed: 0,
      coinsRemaining: totalBudget,
      percentComplete: 0,
      percentBudgetUsed: 0,
      currentStep: steps[0] || 'initializing',
      steps: costSteps,
      startedAt: new Date().toISOString(),
      status: 'running',
    };

    this.activeSessions.set(sessionId, tracker);
    this.logger.log(`📍 Session created: ${sessionId} | Budget: ${totalBudget} coins`);
    return tracker;
  }

  /**
   * Record coin usage for a step. Returns updated tracker.
   * Throws if budget exceeded in safe mode.
   */
  recordCost(
    sessionId: string,
    stepName: string,
    coinCost: number,
    executionMode: ExecutionMode,
  ): { tracker: CostTracker; overBudget: boolean } {
    const tracker = this.activeSessions.get(sessionId);
    if (!tracker) throw new Error(`Session ${sessionId} not found`);

    const wouldExceed = tracker.coinsUsed + coinCost > tracker.totalBudget;

    if (wouldExceed && executionMode === 'safe') {
      tracker.status = 'over-budget';
      this.logger.warn(
        `🛑 HARD STOP — session ${sessionId}: ${tracker.coinsUsed + coinCost} > ${tracker.totalBudget}`,
      );
      return { tracker: { ...tracker }, overBudget: true };
    }

    // Update tracker
    tracker.coinsUsed += coinCost;
    tracker.coinsRemaining = Math.max(0, tracker.totalBudget - tracker.coinsUsed);
    tracker.percentBudgetUsed = Math.round((tracker.coinsUsed / tracker.totalBudget) * 100);
    tracker.currentStep = stepName;

    // Update step
    const step = tracker.steps.find(s => s.name === stepName);
    if (step) {
      step.coinCost += coinCost;
      step.status = 'running';
    }

    return { tracker: { ...tracker }, overBudget: false };
  }

  /**
   * Mark a step as completed and advance progress.
   */
  completeStep(sessionId: string, stepName: string): CostTracker {
    const tracker = this.activeSessions.get(sessionId);
    if (!tracker) throw new Error(`Session ${sessionId} not found`);

    const step = tracker.steps.find(s => s.name === stepName);
    if (step) {
      step.status = 'completed';
      step.completedAt = new Date().toISOString();
    }

    const completedCount = tracker.steps.filter(s => s.status === 'completed').length;
    tracker.percentComplete = Math.round((completedCount / tracker.steps.length) * 100);

    return { ...tracker };
  }

  /**
   * Finalize a session (completed or stopped).
   */
  finalizeSession(sessionId: string, status: 'completed' | 'stopped'): CostTracker {
    const tracker = this.activeSessions.get(sessionId);
    if (!tracker) throw new Error(`Session ${sessionId} not found`);

    tracker.status = status;
    if (status === 'completed') tracker.percentComplete = 100;

    // Skip remaining steps
    tracker.steps
      .filter(s => s.status === 'pending' || s.status === 'running')
      .forEach(s => {
        if (status === 'stopped') s.status = 'skipped';
        else if (s.status === 'running') {
          s.status = 'completed';
          s.completedAt = new Date().toISOString();
        }
      });

    this.activeSessions.delete(sessionId);
    return { ...tracker };
  }

  getSession(sessionId: string): CostTracker | undefined {
    const t = this.activeSessions.get(sessionId);
    return t ? { ...t } : undefined;
  }

  // ────────────────────────────────────────────
  // Adaptive Suggestions
  // ────────────────────────────────────────────

  /**
   * When the budget is too low, suggest a simplified contract version.
   */
  generateAdaptiveSuggestion(
    prompt: string,
    maxBudget: number,
    estimation: CostEstimation,
  ): AdaptiveSuggestion | null {
    if (maxBudget >= estimation.estimatedMin) return null; // budget is sufficient

    const detectedFeatures = estimation.featureScores.filter(f => f.detected);

    // Sort by cost descending — remove the most expensive features first
    const sortedByExpense = [...detectedFeatures]
      .filter(f => f.feature !== 'base_contract') // never remove base
      .sort((a, b) => b.score - a.score);

    const kept: string[] = ['base_contract'];
    const removed: string[] = [];
    let runningCost = estimation.featureScores.find(f => f.feature === 'base_contract')!.score;

    for (const feat of sortedByExpense) {
      if (runningCost + feat.score <= maxBudget * 0.85) {
        kept.push(feat.feature);
        runningCost += feat.score;
      } else {
        removed.push(feat.label);
      }
    }

    // Build a simplified prompt
    const keptLabels = estimation.featureScores
      .filter(f => kept.includes(f.feature) && f.feature !== 'base_contract')
      .map(f => f.label);

    const simplifiedPrompt =
      keptLabels.length > 0
        ? `Create a simple smart contract with: ${keptLabels.join(', ')}. Keep it minimal.`
        : `Create a minimal smart contract based on: ${prompt.substring(0, 80)}. Use the simplest implementation possible.`;

    const newEstimation = this.costEstimation.estimateCost(simplifiedPrompt);

    const suggestedComplexity: ComplexityLevel =
      kept.length <= 2 ? 'simple' : kept.length <= 4 ? 'medium' : 'complex';

    return {
      originalComplexity: estimation.complexity,
      suggestedComplexity,
      removedFeatures: removed,
      keptFeatures: keptLabels,
      newEstimatedCost: newEstimation,
      simplifiedPrompt,
    };
  }
}
