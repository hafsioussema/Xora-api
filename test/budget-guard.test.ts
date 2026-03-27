import { CostEstimationService } from '../src/budget-guard/services/cost-estimation.service';
import { BudgetControlService } from '../src/budget-guard/services/budget-control.service';
import { BudgetGuardOrchestratorService } from '../src/budget-guard/services/budget-guard-orchestrator.service';
import { CostEstimation } from '../src/budget-guard/interfaces/budget-guard.interface';

// ════════════════════════════════════════════════════════════
// Smart Budget Guard — Test Scenarios
// Standalone unit tests — no NestJS DI required
// ════════════════════════════════════════════════════════════

describe('Smart Budget Guard', () => {

  // ──────────────────────────────────────────
  // 1. Cost Estimation Engine
  // ──────────────────────────────────────────
  describe('CostEstimationService', () => {
    let service: CostEstimationService;

    beforeEach(() => {
      service = new CostEstimationService();
    });

    it('should estimate a simple ERC-20 token as "simple" complexity', () => {
      const result = service.estimateCost('Create a basic ERC-20 token');

      expect(result.complexity).toBe('simple');
      expect(result.estimatedMin).toBeLessThanOrEqual(30);
      expect(result.estimatedMax).toBeGreaterThanOrEqual(15);
      expect(result.featureScores.some(f => f.feature === 'erc20' && f.detected)).toBe(true);
      expect(result.featureScores.some(f => f.feature === 'base_contract' && f.detected)).toBe(true);
    });

    it('should estimate a staking contract with rewards as "medium" complexity', () => {
      const result = service.estimateCost(
        'Create a staking contract with reward distribution and lock periods',
      );

      expect(result.complexity).toBe('medium');
      expect(result.featureScores.some(f => f.feature === 'staking' && f.detected)).toBe(true);
      expect(result.featureScores.some(f => f.feature === 'rewards' && f.detected)).toBe(true);
      expect(result.estimatedMin).toBeGreaterThan(20);
    });

    it('should estimate a DAO with oracle + security as "complex"', () => {
      const result = service.estimateCost(
        'Build a DAO governance contract with Chainlink oracle integration, voting, proposal execution, reentrancy guard, and multi-sig admin',
      );

      expect(result.complexity).toBe('complex');
      expect(result.featureScores.filter(f => f.detected).length).toBeGreaterThanOrEqual(5);
      expect(result.estimatedMax).toBeGreaterThan(60);
    });

    it('should always detect base_contract regardless of prompt', () => {
      const result = service.estimateCost('hello world');

      expect(result.featureScores.find(f => f.feature === 'base_contract')?.detected).toBe(true);
      expect(result.totalFeatureScore).toBeGreaterThanOrEqual(10);
    });

    it('should return higher confidence for longer, descriptive prompts', () => {
      const short = service.estimateCost('token');
      const long = service.estimateCost(
        'Create an ERC-20 token named MyToken with 1 million initial supply, ' +
        'an owner-only mint function, pausable transfers, and a burn mechanism. ' +
        'Include role-based access control with admin and minter roles.',
      );

      expect(long.confidencePercent).toBeGreaterThan(short.confidencePercent);
    });

    it('should return an ISO date in estimatedAt', () => {
      const result = service.estimateCost('Create a token');
      expect(() => new Date(result.estimatedAt)).not.toThrow();
    });
  });

  // ──────────────────────────────────────────
  // 2. Budget Control Service
  // ──────────────────────────────────────────
  describe('BudgetControlService', () => {
    let budgetControl: BudgetControlService;
    let costEstimation: CostEstimationService;

    beforeEach(() => {
      costEstimation = new CostEstimationService();
      budgetControl = new BudgetControlService(costEstimation);
    });

    // ── Interval computation ──

    it('should compute allowed interval with padding around estimation', () => {
      const estimation: CostEstimation = {
        estimatedMin: 40,
        estimatedMax: 55,
        complexity: 'medium',
        featureScores: [],
        totalFeatureScore: 45,
        confidencePercent: 75,
        suggestedBudget: 48,
        estimatedAt: new Date().toISOString(),
      };

      const interval = budgetControl.computeInterval(estimation);

      expect(interval.allowedMin).toBeLessThan(estimation.estimatedMin);
      expect(interval.allowedMax).toBeGreaterThan(estimation.estimatedMax);
      expect(interval.allowedMin).toBeGreaterThanOrEqual(5);
    });

    // ── Risk assessment ──

    it('should return "low" risk when budget is well above estimation', () => {
      const estimation = costEstimation.estimateCost('Create a basic ERC-20 token');
      const risk = budgetControl.assessRisk(estimation.estimatedMax * 2, estimation);
      expect(risk).toBe('low');
    });

    it('should return "high" risk when budget is below estimation minimum', () => {
      const estimation = costEstimation.estimateCost(
        'Create a DAO with oracle, staking, and multi-sig',
      );
      const risk = budgetControl.assessRisk(10, estimation);
      expect(risk).toBe('high');
    });

    // ── Budget validation ──

    it('should validate a sufficient budget as valid', () => {
      const estimation = costEstimation.estimateCost('Create a basic token');
      const validation = budgetControl.validateBudget(estimation.suggestedBudget, estimation);

      expect(validation.valid).toBe(true);
      expect(validation.warnings.length).toBe(0);
      expect(validation.estimatedSuccessRate).toBeGreaterThanOrEqual(60);
    });

    it('should reject a budget below allowed minimum with warnings', () => {
      const estimation = costEstimation.estimateCost(
        'Create a staking contract with rewards and governance',
      );
      const validation = budgetControl.validateBudget(5, estimation);

      expect(validation.valid).toBe(false);
      expect(validation.warnings.length).toBeGreaterThan(0);
      expect(validation.suggestion).toBeDefined();
    });

    // ── Session tracking ──

    it('should create a session and track coin usage step by step', () => {
      const tracker = budgetControl.createSession(100, [
        'analysis',
        'generation',
        'compilation',
      ]);

      expect(tracker.sessionId).toBeDefined();
      expect(tracker.totalBudget).toBe(100);
      expect(tracker.coinsUsed).toBe(0);
      expect(tracker.status).toBe('running');

      // Record some cost
      const { tracker: t1, overBudget: ob1 } = budgetControl.recordCost(
        tracker.sessionId, 'analysis', 10, 'safe',
      );
      expect(ob1).toBe(false);
      expect(t1.coinsUsed).toBe(10);
      expect(t1.coinsRemaining).toBe(90);

      // Record more cost
      const { tracker: t2 } = budgetControl.recordCost(
        tracker.sessionId, 'generation', 25, 'safe',
      );
      expect(t2.coinsUsed).toBe(35);
      expect(t2.percentBudgetUsed).toBe(35);

      // Complete a step
      const t3 = budgetControl.completeStep(tracker.sessionId, 'analysis');
      expect(t3.percentComplete).toBeGreaterThan(0);
    });

    it('should enforce HARD STOP in safe mode when budget is exceeded', () => {
      const tracker = budgetControl.createSession(20, ['step1', 'step2']);

      budgetControl.recordCost(tracker.sessionId, 'step1', 15, 'safe');

      const { overBudget } = budgetControl.recordCost(
        tracker.sessionId, 'step2', 10, 'safe',
      );

      expect(overBudget).toBe(true);
    });

    it('should allow overspending in unlimited mode', () => {
      const tracker = budgetControl.createSession(20, ['step1', 'step2']);

      budgetControl.recordCost(tracker.sessionId, 'step1', 15, 'unlimited');
      const { overBudget, tracker: t } = budgetControl.recordCost(
        tracker.sessionId, 'step2', 10, 'unlimited',
      );

      expect(overBudget).toBe(false);
      expect(t.coinsUsed).toBe(25);
    });

    it('should finalize session and skip remaining steps on "stopped"', () => {
      const tracker = budgetControl.createSession(100, ['s1', 's2', 's3']);

      budgetControl.recordCost(tracker.sessionId, 's1', 10, 'safe');
      budgetControl.completeStep(tracker.sessionId, 's1');

      const final = budgetControl.finalizeSession(tracker.sessionId, 'stopped');

      expect(final.status).toBe('stopped');
      expect(final.steps.filter(s => s.status === 'skipped').length).toBe(2);
    });

    // ── Adaptive suggestions ──

    it('should suggest a simplified contract when budget is too low', () => {
      const estimation = costEstimation.estimateCost(
        'Create a DAO governance contract with Chainlink oracle, staking, rewards, and multi-sig admin',
      );
      const suggestion = budgetControl.generateAdaptiveSuggestion(
        'Create a DAO governance contract with Chainlink oracle, staking, rewards, and multi-sig admin',
        15,
        estimation,
      );

      expect(suggestion).not.toBeNull();
      expect(suggestion!.removedFeatures.length).toBeGreaterThan(0);
      expect(suggestion!.simplifiedPrompt).toBeDefined();
      expect(suggestion!.simplifiedPrompt.length).toBeGreaterThan(0);
    });

    it('should return null suggestion when budget is sufficient', () => {
      const estimation = costEstimation.estimateCost('Create a basic token');
      const suggestion = budgetControl.generateAdaptiveSuggestion(
        'Create a basic token',
        estimation.estimatedMax * 2,
        estimation,
      );

      expect(suggestion).toBeNull();
    });
  });

  // ──────────────────────────────────────────
  // 3. Budget Guard Orchestrator (unit with mock)
  // ──────────────────────────────────────────
  describe('BudgetGuardOrchestratorService', () => {
    let orchestrator: BudgetGuardOrchestratorService;
    let mockGenerateSmartContract: jest.Mock;

    beforeEach(() => {
      mockGenerateSmartContract = jest.fn().mockResolvedValue({
        success: true,
        blueprint: { contractName: 'TestToken' },
        code: '// SPDX-License-Identifier: MIT\npragma solidity ^0.8.20;\ncontract TestToken {}',
        compilation: { success: true, errors: [], abi: '[]', bytecode: '0x' },
        iterations: [{ iteration: 1, code: '', compilation: { success: true, errors: [] }, errors: [] }],
        totalIterations: 1,
        generationTime: 1500,
      });

      const costEstimation = new CostEstimationService();
      const budgetControl = new BudgetControlService(costEstimation);
      const mockCodegen = { generateSmartContract: mockGenerateSmartContract } as any;

      orchestrator = new BudgetGuardOrchestratorService(
        costEstimation,
        budgetControl,
        mockCodegen,
      );
    });

    it('should estimate without generating', () => {
      const result = orchestrator.estimate('Create a basic ERC-20 token');

      expect(result.estimation).toBeDefined();
      expect(result.estimation.complexity).toBeDefined();
      expect(result.estimation.estimatedMin).toBeGreaterThan(0);
      expect(mockGenerateSmartContract).not.toHaveBeenCalled();
    });

    it('should validate a budget against a prompt', () => {
      const result = orchestrator.validate('Create a staking contract', 80);

      expect(result.estimation).toBeDefined();
      expect(result.validation).toBeDefined();
      expect(result.validation.riskLevel).toBeDefined();
      expect(result.validation.estimatedSuccessRate).toBeGreaterThan(0);
    });

    it('should run full generation with sufficient budget (safe mode)', async () => {
      const response = await orchestrator.generate({
        prompt: 'Create a basic ERC-20 token',
        maxBudget: 100,
        executionMode: 'safe',
        maxIterations: 2,
      });

      expect(response.success).toBe(true);
      expect(response.estimation).toBeDefined();
      expect(response.budgetConfig.executionMode).toBe('safe');
      expect(response.tracker.status).toBe('completed');
      expect(response.totalCoinsUsed).toBeGreaterThan(0);
      expect(response.totalCoinsUsed).toBeLessThanOrEqual(100);
      expect(response.generation).toBeDefined();
      expect(response.generation!.contractName).toBe('TestToken');
      expect(response.generation!.code).toContain('TestToken');
      expect(mockGenerateSmartContract).toHaveBeenCalledTimes(1);
    });

    it('should run full generation in unlimited mode', async () => {
      const response = await orchestrator.generate({
        prompt: 'Create a DAO with oracle',
        maxBudget: 10,
        executionMode: 'unlimited',
        maxIterations: 1,
      });

      expect(response.success).toBe(true);
      expect(response.budgetConfig.executionMode).toBe('unlimited');
      expect(response.tracker.status).toBe('completed');
    });

    it('should emit events during streaming generation', async () => {
      const events: any[] = [];

      await orchestrator.generateWithEvents(
        {
          prompt: 'Create a token',
          maxBudget: 100,
          executionMode: 'safe',
          maxIterations: 2,
        },
        (event) => events.push(event),
      );

      expect(events.length).toBeGreaterThan(0);
      expect(events.some(e => e.type === 'estimation')).toBe(true);
      expect(events.some(e => e.type === 'budget-check')).toBe(true);
      expect(events.some(e => e.type === 'cost-update' || e.type === 'generation-progress')).toBe(true);
      expect(events.some(e => e.type === 'complete')).toBe(true);
      expect(events.every(e => typeof e.timestamp === 'number')).toBe(true);
    });

    it('should include adaptive suggestion when budget is very low', async () => {
      const response = await orchestrator.generate({
        prompt: 'Create a DAO governance contract with Chainlink oracle, staking, rewards, NFT marketplace, and multi-sig admin',
        maxBudget: 15,
        executionMode: 'safe',
        maxIterations: 1,
      });

      expect(response.estimation).toBeDefined();
      expect(response.estimation.complexity).toBe('complex');
      if (response.estimation.estimatedMin > 15) {
        expect(response.adaptiveSuggestion).toBeDefined();
        expect(response.adaptiveSuggestion!.removedFeatures.length).toBeGreaterThan(0);
      }
    });
  });

  // ──────────────────────────────────────────
  // 4. Full E2E Scenario: estimate → validate → generate → track
  // ──────────────────────────────────────────
  describe('End-to-End Scenario: User generates a staking contract within budget', () => {
    let orchestrator: BudgetGuardOrchestratorService;

    beforeEach(() => {
      const mockCodegen = {
        generateSmartContract: jest.fn().mockImplementation(async (_req: any, onProgress: any) => {
          if (onProgress) {
            onProgress({ step: 'iteration', status: 'start', message: 'Starting iter 1', iteration: 1, totalIterations: 2, timestamp: Date.now() });
            onProgress({ step: 'compilation', status: 'complete', message: 'Compiled OK', iteration: 1, success: true, timestamp: Date.now() });
          }
          return {
            success: true,
            blueprint: { contractName: 'StakingVault' },
            code: [
              '// SPDX-License-Identifier: MIT',
              'pragma solidity ^0.8.20;',
              'import "@openzeppelin/contracts/security/ReentrancyGuard.sol";',
              'contract StakingVault is ReentrancyGuard {',
              '    mapping(address => uint256) public stakes;',
              '    uint256 public rewardRate;',
              '    function stake() external payable { stakes[msg.sender] += msg.value; }',
              '    function withdraw(uint256 amount) external nonReentrant { /* ... */ }',
              '}',
            ].join('\n'),
            compilation: { success: true, errors: [], abi: '[...]', bytecode: '0x6080...' },
            iterations: [{ iteration: 1, code: '', compilation: { success: true, errors: [] }, errors: [] }],
            totalIterations: 1,
            generationTime: 2800,
          };
        }),
      };

      const costEstimation = new CostEstimationService();
      const budgetControl = new BudgetControlService(costEstimation);

      orchestrator = new BudgetGuardOrchestratorService(
        costEstimation,
        budgetControl,
        mockCodegen as any,
      );
    });

    it('full narrative: estimate → validate → generate → track → complete', async () => {
      const prompt = 'Create a staking contract with reward distribution and lock periods';

      // ──── STEP 1: User requests cost estimation ────
      const { estimation } = orchestrator.estimate(prompt);

      expect(estimation.complexity).toBe('medium');
      expect(estimation.featureScores.some(f => f.feature === 'staking' && f.detected)).toBe(true);
      expect(estimation.featureScores.some(f => f.feature === 'rewards' && f.detected)).toBe(true);
      console.log(`📊 Estimation: ${estimation.estimatedMin}–${estimation.estimatedMax} coins | Suggested: ${estimation.suggestedBudget}`);

      // ──── STEP 2: User validates budget at suggested + 10 ────
      const userBudget = estimation.suggestedBudget + 10;
      const { validation } = orchestrator.validate(prompt, userBudget);

      expect(validation.valid).toBe(true);
      expect(validation.riskLevel).not.toBe('high');
      expect(validation.estimatedSuccessRate).toBeGreaterThanOrEqual(60);
      console.log(`🛡️ Validation: valid=${validation.valid}, risk=${validation.riskLevel}, success=${validation.estimatedSuccessRate}%`);

      // ──── STEP 3: User triggers generation ────
      const events: any[] = [];
      const response = await orchestrator.generateWithEvents(
        {
          prompt,
          maxBudget: userBudget,
          executionMode: 'safe',
          maxIterations: 2,
        },
        (event) => {
          events.push(event);
          console.log(`  [${event.type}] ${event.message}`);
        },
      );

      // ──── STEP 4: Verify result ────
      expect(response.success).toBe(true);
      expect(response.generation).toBeDefined();
      expect(response.generation!.contractName).toBe('StakingVault');
      expect(response.generation!.compilation.success).toBe(true);
      expect(response.tracker.status).toBe('completed');
      expect(response.tracker.percentComplete).toBe(100);
      expect(response.totalCoinsUsed).toBeGreaterThan(0);
      expect(response.totalCoinsUsed).toBeLessThanOrEqual(userBudget);

      console.log(`\n✅ Contract: ${response.generation!.contractName}`);
      console.log(`💰 Cost: ${response.totalCoinsUsed}/${userBudget} coins used`);
      console.log(`📈 Progress: ${response.tracker.percentComplete}%`);
      console.log(`⏱️ Time: ${response.generation!.generationTime}ms`);
      console.log(`🔄 Iterations: ${response.generation!.iterations}`);
      console.log(`📡 Events emitted: ${events.length}`);
    });
  });
});
