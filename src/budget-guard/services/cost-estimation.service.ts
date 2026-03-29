import { Injectable, Logger } from '@nestjs/common';
import {
  CostEstimation,
  ComplexityLevel,
  FeatureScore,
} from '../interfaces/budget-guard.interface';

/**
 * CostEstimationService
 *
 * Analyzes a user prompt to estimate the coin cost of generating the smart contract.
 * Uses a feature-scoring system to determine complexity and price range.
 */
@Injectable()
export class CostEstimationService {
  private readonly logger = new Logger(CostEstimationService.name);

  // ── Feature Definitions with Coin Costs ──
  private readonly featureDefinitions: Array<{
    key: string;
    label: string;
    patterns: RegExp[];
    baseCost: number;
  }> = [
    {
      key: 'base_contract',
      label: 'Base Contract Structure',
      patterns: [/.*/], // Always present
      baseCost: 10,
    },
    {
      key: 'erc20',
      label: 'ERC-20 Token Standard',
      patterns: [/\berc-?20\b/i, /\btoken\b/i, /\bfungible\b/i],
      baseCost: 8,
    },
    {
      key: 'erc721',
      label: 'ERC-721 NFT Standard',
      patterns: [/\berc-?721\b/i, /\bnft\b/i, /\bnon-?fungible\b/i],
      baseCost: 12,
    },
    {
      key: 'erc1155',
      label: 'ERC-1155 Multi-Token',
      patterns: [/\berc-?1155\b/i, /\bmulti-?token\b/i],
      baseCost: 15,
    },
    {
      key: 'staking',
      label: 'Staking Logic',
      patterns: [/\bstak(e|ing)\b/i, /\block(ed|ing)?\b/i, /\bdelegate\b/i],
      baseCost: 12,
    },
    {
      key: 'rewards',
      label: 'Reward / Yield System',
      patterns: [/\breward/i, /\byield\b/i, /\bclaim\b/i, /\bdistribut/i],
      baseCost: 10,
    },
    {
      key: 'governance',
      label: 'Governance / DAO',
      patterns: [/\bgovernance\b/i, /\bdao\b/i, /\bvot(e|ing)\b/i, /\bproposal\b/i],
      baseCost: 18,
    },
    {
      key: 'access_control',
      label: 'Access Control / Roles',
      patterns: [/\brole/i, /\baccess.?control/i, /\bownable\b/i, /\badmin\b/i, /\bwhitelist\b/i],
      baseCost: 6,
    },
    {
      key: 'pausable',
      label: 'Pausable Mechanism',
      patterns: [/\bpausable\b/i, /\bpause\b/i, /\bemergency\b/i],
      baseCost: 4,
    },
    {
      key: 'upgradeable',
      label: 'Upgradeable Proxy',
      patterns: [/\bupgradea?ble\b/i, /\bproxy\b/i, /\buups\b/i, /\btransparent\b/i],
      baseCost: 15,
    },
    {
      key: 'security',
      label: 'Security Features (ReentrancyGuard, etc.)',
      patterns: [/\breentrancy\b/i, /\bguard\b/i, /\bsecurity\b/i, /\bnonreentrant\b/i, /\bsafe\b/i],
      baseCost: 8,
    },
    {
      key: 'oracle',
      label: 'Oracle Integration (Chainlink, etc.)',
      patterns: [/\boracle\b/i, /\bchainlink\b/i, /\bprice.?feed\b/i, /\bvrf\b/i],
      baseCost: 14,
    },
    {
      key: 'marketplace',
      label: 'Marketplace / Trading',
      patterns: [/\bmarketplace\b/i, /\bauction\b/i, /\bexchange\b/i, /\bswap\b/i, /\btrading\b/i],
      baseCost: 16,
    },
    {
      key: 'vesting',
      label: 'Vesting / Timelock',
      patterns: [/\bvesting\b/i, /\btimelock\b/i, /\blinear\b/i, /\bcliff\b/i],
      baseCost: 10,
    },
    {
      key: 'multi_sig',
      label: 'Multi-Signature',
      patterns: [/\bmulti-?sig/i, /\bmultisig\b/i, /\bsigners?\b/i],
      baseCost: 14,
    },
    {
      key: 'flash_loan',
      label: 'Flash Loan',
      patterns: [/\bflash.?loan\b/i, /\bflash\b/i],
      baseCost: 16,
    },
    {
      key: 'custom_logic',
      label: 'Custom / Advanced Logic',
      patterns: [/\bcustom\b/i, /\bcomplex\b/i, /\badvanced\b/i, /\blottery\b/i, /\bgambl/i],
      baseCost: 12,
    },
  ];

  /**
   * Analyze a prompt and return a cost estimation
   */
  estimateCost(prompt: string): CostEstimation {
    this.logger.log(`📊 Estimating cost for prompt: "${prompt.substring(0, 60)}..."`);

    const featureScores = this.scoreFeatures(prompt);
    const detectedFeatures = featureScores.filter(f => f.detected);
    const totalFeatureScore = detectedFeatures.reduce((sum, f) => sum + f.score, 0);

    const complexity = this.determineComplexity(detectedFeatures.length, totalFeatureScore);
    const { min, max } = this.calculateRange(totalFeatureScore, complexity);
    const confidence = this.calculateConfidence(prompt, detectedFeatures.length);

    const estimation: CostEstimation = {
      estimatedMin: min,
      estimatedMax: max,
      complexity,
      featureScores,
      totalFeatureScore,
      confidencePercent: confidence,
      suggestedBudget: Math.round((min + max) / 2),
      estimatedAt: new Date().toISOString(),
    };

    this.logger.log(
      `📊 Estimation: ${min}–${max} coins | Complexity: ${complexity} | Features: ${detectedFeatures.length}`,
    );

    return estimation;
  }

  /**
   * Score each feature against the prompt
   */
  private scoreFeatures(prompt: string): FeatureScore[] {
    return this.featureDefinitions.map(def => {
      const detected =
        def.key === 'base_contract'
          ? true
          : def.patterns.some(p => p.test(prompt));

      return {
        feature: def.key,
        label: def.label,
        score: def.baseCost,
        detected,
      };
    });
  }

  /**
   * Determine complexity level based on detected feature count and total score
   */
  private determineComplexity(featureCount: number, totalScore: number): ComplexityLevel {
    if (featureCount <= 3 && totalScore <= 25) return 'simple';
    if (featureCount <= 6 && totalScore <= 55) return 'medium';
    return 'complex';
  }

  /**
   * Calculate the coin range from total score + complexity multiplier
   */
  private calculateRange(
    totalScore: number,
    complexity: ComplexityLevel,
  ): { min: number; max: number } {
    const multipliers: Record<ComplexityLevel, { min: number; max: number }> = {
      simple:  { min: 0.8, max: 1.2 },
      medium:  { min: 0.85, max: 1.4 },
      complex: { min: 0.9, max: 1.6 },
    };

    const m = multipliers[complexity];
    return {
      min: Math.max(10, Math.round(totalScore * m.min)),
      max: Math.round(totalScore * m.max),
    };
  }

  /**
   * Confidence is higher when the prompt is descriptive and features are clear
   */
  private calculateConfidence(prompt: string, featureCount: number): number {
    let confidence = 50;
    // Longer, more descriptive prompts → higher confidence
    if (prompt.length > 100) confidence += 15;
    if (prompt.length > 250) confidence += 10;
    // More detected features → clearer intent
    if (featureCount >= 3) confidence += 10;
    if (featureCount >= 5) confidence += 10;
    // Cap at 95
    return Math.min(95, confidence);
  }
}
