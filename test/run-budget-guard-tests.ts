/**
 * Smart Budget Guard — Standalone Test Runner
 * Run with: npx ts-node test/run-budget-guard-tests.ts
 */

import { CostEstimationService } from '../src/budget-guard/services/cost-estimation.service';
import { BudgetControlService } from '../src/budget-guard/services/budget-control.service';

let passed = 0;
let failed = 0;

function assert(condition: boolean, msg: string): void {
  if (condition) {
    passed++;
    console.log(`  ✅ ${msg}`);
  } else {
    failed++;
    console.log(`  ❌ FAIL: ${msg}`);
  }
}

// ────────────────────────────────────────────────
// Instantiate services (no NestJS DI needed)
// ────────────────────────────────────────────────
const costEst = new CostEstimationService();
const budgetCtrl = new BudgetControlService(costEst);

console.log('');
console.log('══════════════════════════════════════════════');
console.log(' Smart Budget Guard — Test Scenarios');
console.log('══════════════════════════════════════════════');

// ═══════════════════════════════════════════
// TEST 1: Cost Estimation — Simple ERC-20
// ═══════════════════════════════════════════
console.log('');
console.log('📊 1. CostEstimationService — Simple ERC-20');

const e1 = costEst.estimateCost('Create a basic ERC-20 token');
assert(e1.complexity === 'simple', `ERC-20 → simple complexity (got: ${e1.complexity})`);
assert(e1.estimatedMin <= 30, `estimatedMin (${e1.estimatedMin}) <= 30`);
assert(
  e1.featureScores.some(f => f.feature === 'erc20' && f.detected),
  'Detects ERC-20 feature',
);
assert(
  e1.featureScores.some(f => f.feature === 'base_contract' && f.detected),
  'Always detects base_contract',
);
console.log(`    Range: ${e1.estimatedMin}–${e1.estimatedMax} coins`);

// ═══════════════════════════════════════════
// TEST 2: Cost Estimation — Medium (Staking)
// ═══════════════════════════════════════════
console.log('');
console.log('📊 2. CostEstimationService — Medium (Staking + Rewards)');

const e2 = costEst.estimateCost(
  'Create a staking contract with reward distribution and lock periods',
);
assert(e2.complexity === 'medium', `Staking+rewards → medium (got: ${e2.complexity})`);
assert(
  e2.featureScores.some(f => f.feature === 'staking' && f.detected),
  'Detects staking feature',
);
assert(
  e2.featureScores.some(f => f.feature === 'rewards' && f.detected),
  'Detects rewards feature',
);
console.log(`    Range: ${e2.estimatedMin}–${e2.estimatedMax} coins`);

// ═══════════════════════════════════════════
// TEST 3: Cost Estimation — Complex (DAO)
// ═══════════════════════════════════════════
console.log('');
console.log('📊 3. CostEstimationService — Complex (DAO + Oracle + MultiSig)');

const e3 = costEst.estimateCost(
  'Build a DAO governance contract with Chainlink oracle integration, voting, proposal execution, reentrancy guard, and multi-sig admin',
);
assert(e3.complexity === 'complex', `DAO+oracle+multisig → complex (got: ${e3.complexity})`);
assert(
  e3.featureScores.filter(f => f.detected).length >= 5,
  `5+ features detected (got: ${e3.featureScores.filter(f => f.detected).length})`,
);
assert(e3.estimatedMax > 60, `estimatedMax (${e3.estimatedMax}) > 60`);
console.log(`    Range: ${e3.estimatedMin}–${e3.estimatedMax} coins`);

// ═══════════════════════════════════════════
// TEST 4: Confidence — Longer prompt = higher confidence
// ═══════════════════════════════════════════
console.log('');
console.log('📊 4. Confidence: Longer prompt → Higher confidence');

const eShort = costEst.estimateCost('token');
const eLong = costEst.estimateCost(
  'Create an ERC-20 token named MyToken with 1 million initial supply, an owner-only mint function, pausable transfers, and a burn mechanism. Include role-based access control with admin and minter roles.',
);
assert(
  eLong.confidencePercent > eShort.confidencePercent,
  `Longer prompt confidence (${eLong.confidencePercent}%) > shorter (${eShort.confidencePercent}%)`,
);

// ═══════════════════════════════════════════
// TEST 5: Budget Control — Interval Computation
// ═══════════════════════════════════════════
console.log('');
console.log('🛡️ 5. BudgetControlService — Interval Computation');

const interval = budgetCtrl.computeInterval({
  estimatedMin: 40,
  estimatedMax: 55,
  complexity: 'medium',
  featureScores: [],
  totalFeatureScore: 45,
  confidencePercent: 75,
  suggestedBudget: 48,
  estimatedAt: new Date().toISOString(),
});
assert(interval.allowedMin < 40, `Interval: allowedMin (${interval.allowedMin}) < 40`);
assert(interval.allowedMax > 55, `Interval: allowedMax (${interval.allowedMax}) > 55`);
console.log(`    40–55 → interval ${interval.allowedMin}–${interval.allowedMax}`);

// ═══════════════════════════════════════════
// TEST 6: Budget Control — Risk Assessment
// ═══════════════════════════════════════════
console.log('');
console.log('🛡️ 6. Risk Assessment');

const risk1 = budgetCtrl.assessRisk(e1.estimatedMax * 2, e1);
assert(risk1 === 'low', `Budget 2× max → low risk (got: ${risk1})`);

const risk2 = budgetCtrl.assessRisk(10, e3);
assert(risk2 === 'high', `Budget 10 on complex → high risk (got: ${risk2})`);

// ═══════════════════════════════════════════
// TEST 7: Budget Control — Validation
// ═══════════════════════════════════════════
console.log('');
console.log('🛡️ 7. Budget Validation');

const v1 = budgetCtrl.validateBudget(e1.suggestedBudget, e1);
assert(v1.valid === true, 'Suggested budget → valid');
assert(v1.warnings.length === 0, 'No warnings with suggested budget');

const v2 = budgetCtrl.validateBudget(5, e2);
assert(v2.valid === false, `Budget 5 on medium → invalid (valid=${v2.valid})`);
assert(v2.warnings.length > 0, `Warnings present (${v2.warnings.length})`);
assert(v2.suggestion !== undefined, 'Suggestion provided for insufficient budget');

// ═══════════════════════════════════════════
// TEST 8: Session Tracking
// ═══════════════════════════════════════════
console.log('');
console.log('📍 8. Session Tracking');

const tracker = budgetCtrl.createSession(100, ['analysis', 'generation', 'compilation']);
assert(tracker.sessionId.length > 0, 'Session ID created');
assert(tracker.totalBudget === 100, 'Total budget = 100');
assert(tracker.coinsUsed === 0, 'Initial coins = 0');
assert(tracker.status === 'running', `Status = running (got: ${tracker.status})`);

const { tracker: t1, overBudget: ob1 } = budgetCtrl.recordCost(
  tracker.sessionId, 'analysis', 10, 'safe',
);
assert(ob1 === false, 'Not over budget at 10/100');
assert(t1.coinsUsed === 10, `Coins used = 10 (got: ${t1.coinsUsed})`);
assert(t1.coinsRemaining === 90, `Remaining = 90 (got: ${t1.coinsRemaining})`);

const { tracker: t2 } = budgetCtrl.recordCost(
  tracker.sessionId, 'generation', 25, 'safe',
);
assert(t2.coinsUsed === 35, `Coins used = 35 (got: ${t2.coinsUsed})`);
assert(t2.percentBudgetUsed === 35, `Budget used = 35% (got: ${t2.percentBudgetUsed}%)`);

const t3 = budgetCtrl.completeStep(tracker.sessionId, 'analysis');
assert(t3.percentComplete > 0, `Percent complete > 0 (got: ${t3.percentComplete}%)`);

// ═══════════════════════════════════════════
// TEST 9: Hard Stop (Safe Mode)
// ═══════════════════════════════════════════
console.log('');
console.log('🛑 9. Hard Stop (Safe Mode)');

const t4 = budgetCtrl.createSession(20, ['step1', 'step2']);
budgetCtrl.recordCost(t4.sessionId, 'step1', 15, 'safe');
const { overBudget: ob4 } = budgetCtrl.recordCost(t4.sessionId, 'step2', 10, 'safe');
assert(ob4 === true, 'HARD STOP triggered: 15+10 > 20');

// ═══════════════════════════════════════════
// TEST 10: Unlimited Mode (allows overspend)
// ═══════════════════════════════════════════
console.log('');
console.log('♾️  10. Unlimited Mode');

const t5 = budgetCtrl.createSession(20, ['step1', 'step2']);
budgetCtrl.recordCost(t5.sessionId, 'step1', 15, 'unlimited');
const { overBudget: ob5, tracker: ut5 } = budgetCtrl.recordCost(
  t5.sessionId, 'step2', 10, 'unlimited',
);
assert(ob5 === false, 'Unlimited mode allows overspend');
assert(ut5.coinsUsed === 25, `Coins used = 25 (over budget) (got: ${ut5.coinsUsed})`);

// ═══════════════════════════════════════════
// TEST 11: Session Finalization
// ═══════════════════════════════════════════
console.log('');
console.log('🏁 11. Session Finalization');

const t6 = budgetCtrl.createSession(100, ['s1', 's2', 's3']);
budgetCtrl.recordCost(t6.sessionId, 's1', 10, 'safe');
budgetCtrl.completeStep(t6.sessionId, 's1');
const finalized = budgetCtrl.finalizeSession(t6.sessionId, 'stopped');
assert(finalized.status === 'stopped', `Status = stopped (got: ${finalized.status})`);
assert(
  finalized.steps.filter(s => s.status === 'skipped').length === 2,
  `2 steps skipped (got: ${finalized.steps.filter(s => s.status === 'skipped').length})`,
);

// ═══════════════════════════════════════════
// TEST 12: Adaptive Suggestion
// ═══════════════════════════════════════════
console.log('');
console.log('💡 12. Adaptive Suggestion');

const sug = budgetCtrl.generateAdaptiveSuggestion(
  'Create a DAO governance with Chainlink oracle, staking, rewards, multi-sig',
  15,
  e3,
);
assert(sug !== null, 'Suggestion generated for low budget');
assert(sug!.removedFeatures.length > 0, `Features removed: ${sug!.removedFeatures.join(', ')}`);
assert(sug!.simplifiedPrompt.length > 0, 'Simplified prompt provided');
console.log(`    Removed: ${sug!.removedFeatures.join(', ')}`);
console.log(`    Kept: ${sug!.keptFeatures.join(', ')}`);

const sug2 = budgetCtrl.generateAdaptiveSuggestion('Create a basic token', e1.estimatedMax * 2, e1);
assert(sug2 === null, 'No suggestion when budget is sufficient');

// ═══════════════════════════════════════════
// TEST 13: Full E2E Scenario — "Le Scénario Complet"
// ═══════════════════════════════════════════
console.log('');
console.log('🎬 13. Full E2E Scenario — Le Scénario Complet');
console.log('');
console.log('    ╔══════════════════════════════════════════════════════════════════╗');
console.log('    ║  SCENARIO: A user wants a staking contract with rewards.        ║');
console.log('    ║  They have a budget of 50 coins. The system must:               ║');
console.log('    ║   1. Estimate cost                                              ║');
console.log('    ║   2. Validate budget                                            ║');
console.log('    ║   3. Track coin usage in real-time                              ║');
console.log('    ║   4. Complete within budget                                     ║');
console.log('    ╚══════════════════════════════════════════════════════════════════╝');
console.log('');

// Step 1: User submits prompt
const userPrompt = 'Create a staking contract with reward distribution and lock periods';
const userBudget = 50;
console.log(`    👤 User: "${userPrompt}"`);
console.log(`    💰 Budget: ${userBudget} coins`);
console.log('');

// Step 2: System estimates cost
const estimation = costEst.estimateCost(userPrompt);
console.log(`    📊 Estimation: ${estimation.estimatedMin}–${estimation.estimatedMax} coins`);
console.log(`    📊 Complexity: ${estimation.complexity}`);
console.log(`    📊 Suggested budget: ${estimation.suggestedBudget} coins`);
console.log(`    📊 Confidence: ${estimation.confidencePercent}%`);

assert(estimation.complexity === 'medium', 'E2E: complexity is medium');
assert(estimation.estimatedMin <= userBudget, 'E2E: user budget >= estimatedMin');

// Step 3: System validates budget
const validation = budgetCtrl.validateBudget(userBudget, estimation);
console.log(`    ✓ Valid: ${validation.valid} | Risk: ${validation.riskLevel} | Success: ${validation.estimatedSuccessRate}%`);

assert(validation.valid, 'E2E: budget is valid');

// Step 4: System creates session and tracks cost
const steps = ['prompt_analysis', 'code_generation', 'compilation', 'finalization'];
const session = budgetCtrl.createSession(userBudget, steps);
console.log(`    📍 Session: ${session.sessionId.substring(0, 8)}...`);

// Simulate step execution
const stepCosts = [
  { step: 'prompt_analysis', cost: 5 },
  { step: 'code_generation', cost: 15 },
  { step: 'compilation', cost: 8 },
  { step: 'finalization', cost: 3 },
];

let totalSpent = 0;
for (const { step, cost } of stepCosts) {
  const { tracker: stepTracker, overBudget } = budgetCtrl.recordCost(
    session.sessionId, step, cost, 'safe',
  );
  budgetCtrl.completeStep(session.sessionId, step);
  totalSpent += cost;
  console.log(`    → ${step}: ${cost} coins | Total: ${stepTracker.coinsUsed}/${userBudget} (${stepTracker.percentBudgetUsed}%) | Over: ${overBudget}`);
  assert(!overBudget, `E2E: ${step} within budget`);
}

// Step 5: Finalize
const finalSession = budgetCtrl.finalizeSession(session.sessionId, 'completed');
console.log(`    🏁 Final: ${finalSession.coinsUsed} coins used | Status: ${finalSession.status}`);

assert(finalSession.status === 'completed', 'E2E: session completed');
assert(finalSession.coinsUsed === 31, `E2E: total cost = 31 (got: ${finalSession.coinsUsed})`);
assert(finalSession.coinsUsed <= userBudget, 'E2E: stayed within budget');
assert(
  finalSession.steps.every(s => s.status === 'completed'),
  'E2E: all steps completed',
);

// ═══════════════════════════════════════════
// FINAL SUMMARY
// ═══════════════════════════════════════════
console.log('');
console.log('══════════════════════════════════════════════');
console.log(` Results: ${passed} passed, ${failed} failed`);
console.log('══════════════════════════════════════════════');
console.log('');

process.exit(failed > 0 ? 1 : 0);
