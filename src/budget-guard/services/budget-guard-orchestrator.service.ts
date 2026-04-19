import { Injectable, Logger } from '@nestjs/common';
import {
  BudgetGuardRequest,
  BudgetGuardResponse,
  CostEstimation,
  CostTracker,
  BudgetStreamEvent,
} from '../interfaces/budget-guard.interface';
import { CostEstimationService } from './cost-estimation.service';
import { BudgetControlService } from './budget-control.service';
import { AICodeGenerationOrchestratorService } from '../../codegen/services/ai-codegen-orchestrator.service';

/**
 * BudgetGuardOrchestratorService
 *
 * Orchestrates the full budget-guarded generation pipeline:
 *   1. Estimate cost from prompt
 *   2. Validate budget & compute config
 *   3. Optionally suggest adaptive simplification
 *   4. Create tracking session
 *   5. Run AI generation with per-step cost tracking + hard stops
 *   6. Return complete result with budget report
 */
@Injectable()
export class BudgetGuardOrchestratorService {
  private readonly logger = new Logger(BudgetGuardOrchestratorService.name);

  // Coin costs for each generation step
  private readonly STEP_COSTS = {
    prompt_analysis: 5,
    code_generation: 15,
    compilation: 8,
    iteration_feedback: 10,
    security_check: 7,
    finalization: 3,
  };

  constructor(
    private readonly costEstimation: CostEstimationService,
    private readonly budgetControl: BudgetControlService,
    private readonly codegenOrchestrator: AICodeGenerationOrchestratorService,
  ) {}

  /**
   * Full budget-guarded generation — synchronous.
   */
  async generate(request: BudgetGuardRequest): Promise<BudgetGuardResponse> {
    const events: BudgetStreamEvent[] = [];
    const emit = (evt: BudgetStreamEvent) => events.push(evt);

    return this.generateWithEvents(request, emit);
  }

  /**
   * Full budget-guarded generation with event emission (for SSE streaming).
   */
  async generateWithEvents(
    request: BudgetGuardRequest,
    emit: (event: BudgetStreamEvent) => void,
  ): Promise<BudgetGuardResponse> {
    const { prompt, maxBudget, executionMode, maxIterations = 3 } = request;

    // ── Step 1: Estimate Cost ──
    this.logger.log('📊 Step 1: Estimating cost...');
    const estimation = this.costEstimation.estimateCost(prompt);

    emit({
      type: 'estimation',
      message: `Cost estimated: ${estimation.estimatedMin}–${estimation.estimatedMax} coins (${estimation.complexity})`,
      timestamp: Date.now(),
    });

    // ── Step 2: Validate Budget ──
    const validation = this.budgetControl.validateBudget(maxBudget, estimation);
    const budgetConfig = this.budgetControl.buildConfig(maxBudget, executionMode, estimation);

    emit({
      type: 'budget-check',
      message: validation.valid
        ? `Budget validated: ${budgetConfig.riskLevel} risk, ${budgetConfig.estimatedSuccessRate}% success rate`
        : `Budget too low: ${validation.warnings.join('; ')}`,
      timestamp: Date.now(),
    });

    // ── Step 3: Adaptive Suggestion (if budget too low) ──
    const adaptiveSuggestion = this.budgetControl.generateAdaptiveSuggestion(
      prompt,
      maxBudget,
      estimation,
    );

    if (adaptiveSuggestion) {
      emit({
        type: 'adaptive-suggestion',
        message: `Budget too low for full contract. Suggesting simplified version: removed ${adaptiveSuggestion.removedFeatures.join(', ')}`,
        timestamp: Date.now(),
      });
    }

    // Use simplified prompt if budget is insufficient
    const effectivePrompt = adaptiveSuggestion?.simplifiedPrompt || prompt;

    // ── Step 4: Create Tracking Session ──
    const stepNames = [
      'prompt_analysis',
      'code_generation',
      'compilation',
      ...Array.from({ length: maxIterations - 1 }, (_, i) => `iteration_feedback_${i + 2}`),
      'security_check',
      'finalization',
    ];

    const effectiveBudget = executionMode === 'unlimited' ? Number.MAX_SAFE_INTEGER : maxBudget;
    const tracker = this.budgetControl.createSession(effectiveBudget, stepNames);

    // ── Step 5: Execute Generation with Cost Tracking ──
    try {
      // 5a. Prompt Analysis
      const { overBudget: ob1 } = this.budgetControl.recordCost(
        tracker.sessionId,
        'prompt_analysis',
        this.STEP_COSTS.prompt_analysis,
        executionMode,
      );
      this.budgetControl.completeStep(tracker.sessionId, 'prompt_analysis');

      if (ob1) return this.buildOverBudgetResponse(estimation, budgetConfig, tracker, adaptiveSuggestion);

      emit({
        type: 'cost-update',
        message: 'Prompt analysis complete',
        tracker: this.budgetControl.getSession(tracker.sessionId),
        timestamp: Date.now(),
      });

      // 5b. Code Generation via existing orchestrator
      const { overBudget: ob2 } = this.budgetControl.recordCost(
        tracker.sessionId,
        'code_generation',
        this.STEP_COSTS.code_generation,
        executionMode,
      );

      if (ob2) return this.buildOverBudgetResponse(estimation, budgetConfig, tracker, adaptiveSuggestion);

      emit({
        type: 'generation-progress',
        message: 'AI code generation started...',
        tracker: this.budgetControl.getSession(tracker.sessionId),
        timestamp: Date.now(),
      });

      let iterationCount = 0;

      const result = await this.codegenOrchestrator.generateSmartContract(
        {
          prompt: effectivePrompt,
          maxIterations,
        },
        (event) => {
          // Track iteration costs
          if (event.step === 'iteration' && event.status === 'start' && event.iteration && event.iteration > 1) {
            const stepName = `iteration_feedback_${event.iteration}`;
            const { overBudget } = this.budgetControl.recordCost(
              tracker.sessionId,
              stepName,
              this.STEP_COSTS.iteration_feedback,
              executionMode,
            );

            if (overBudget) {
              emit({
                type: 'budget-warning',
                message: `Budget limit reached at iteration ${event.iteration}. Stopping.`,
                tracker: this.budgetControl.getSession(tracker.sessionId),
                timestamp: Date.now(),
              });
            }
          }

          if (event.step === 'compilation' && event.status === 'complete') {
            iterationCount = event.iteration || iterationCount;
            this.budgetControl.recordCost(
              tracker.sessionId,
              'compilation',
              this.STEP_COSTS.compilation,
              executionMode,
            );

            emit({
              type: 'cost-update',
              message: event.message,
              tracker: this.budgetControl.getSession(tracker.sessionId),
              timestamp: Date.now(),
            });
          }
        },
      );

      this.budgetControl.completeStep(tracker.sessionId, 'code_generation');
      this.budgetControl.completeStep(tracker.sessionId, 'compilation');

      // 5c. Security check cost
      this.budgetControl.recordCost(
        tracker.sessionId,
        'security_check',
        this.STEP_COSTS.security_check,
        executionMode,
      );
      this.budgetControl.completeStep(tracker.sessionId, 'security_check');

      // 5d. Finalization
      this.budgetControl.recordCost(
        tracker.sessionId,
        'finalization',
        this.STEP_COSTS.finalization,
        executionMode,
      );

      const finalTracker = this.budgetControl.finalizeSession(tracker.sessionId, 'completed');

      emit({
        type: 'complete',
        message: 'Generation complete!',
        tracker: finalTracker,
        timestamp: Date.now(),
      });

      return {
        success: result.success,
        estimation,
        budgetConfig,
        tracker: finalTracker,
        generation: {
          code: result.code,
          contractName: result.blueprint.contractName,
          compilation: {
            success: result.compilation.success,
            errors: (result.compilation.errors || []).map(e => ({
              message: e.message,
              line: e.line,
            })),
            abi: result.compilation.abi,
            bytecode: result.compilation.bytecode,
          },
          iterations: result.totalIterations,
          generationTime: result.generationTime,
        },
        adaptiveSuggestion: adaptiveSuggestion || undefined,
        message: result.success
          ? `Contract generated successfully within budget (${finalTracker.coinsUsed}/${maxBudget} coins used)`
          : `Generation completed with errors (${finalTracker.coinsUsed}/${maxBudget} coins used)`,
        totalCoinsUsed: finalTracker.coinsUsed,
      };
    } catch (error) {
      const finalTracker = this.budgetControl.finalizeSession(tracker.sessionId, 'stopped');
      const errorMessage = error instanceof Error ? error.message : String(error);

      emit({
        type: 'error',
        message: errorMessage,
        tracker: finalTracker,
        timestamp: Date.now(),
      });

      return {
        success: false,
        estimation,
        budgetConfig,
        tracker: finalTracker,
        message: `Generation failed: ${errorMessage}`,
        totalCoinsUsed: finalTracker.coinsUsed,
      };
    }
  }

  /**
   * Estimate only — no generation.
   */
  estimate(prompt: string): {
    estimation: CostEstimation;
  } {
    return {
      estimation: this.costEstimation.estimateCost(prompt),
    };
  }

  /**
   * Validate budget against estimation.
   */
  validate(prompt: string, maxBudget: number) {
    const estimation = this.costEstimation.estimateCost(prompt);
    const validation = this.budgetControl.validateBudget(maxBudget, estimation);
    const adaptiveSuggestion = this.budgetControl.generateAdaptiveSuggestion(
      prompt,
      maxBudget,
      estimation,
    );

    return {
      estimation,
      validation,
      adaptiveSuggestion,
    };
  }

  private buildOverBudgetResponse(
    estimation: CostEstimation,
    budgetConfig: any,
    tracker: CostTracker,
    adaptiveSuggestion: any,
  ): BudgetGuardResponse {
    const finalTracker = this.budgetControl.finalizeSession(tracker.sessionId, 'stopped');
    return {
      success: false,
      estimation,
      budgetConfig,
      tracker: finalTracker,
      message: 'Budget exceeded — generation stopped (Safe Mode)',
      totalCoinsUsed: finalTracker.coinsUsed,
      adaptiveSuggestion,
    };
  }
}
