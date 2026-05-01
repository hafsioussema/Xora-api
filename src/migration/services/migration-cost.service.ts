// ═══════════════════════════════════════════════════════════════════════════════
// PromptChain — Migration Cost Service
// Estimates PCTT coin cost for cross-chain migration based on code size & type
// ═══════════════════════════════════════════════════════════════════════════════

import { Injectable, Logger } from '@nestjs/common';
import {
  BlockchainEcosystem,
  CHAIN_REGISTRY,
  isEVMCompatible,
} from '../interfaces/migration.interface';

export type MigrationDifficulty =
  | 'evm_to_evm_same'
  | 'evm_to_evm_adapted'
  | 'evm_to_non_evm'
  | 'non_evm_to_evm'
  | 'non_evm_to_non_evm';

export interface MigrationCostEstimation {
  estimatedCost: number;
  linesOfCode: number;
  costPerLine: number;
  difficulty: MigrationDifficulty;
  difficultyLabel: string;
  minimumCost: number;
  baseCost: number;
  optionsSurcharge: number;
  breakdown: {
    base: string;
    options: string[];
  };
}

/** Per-line cost & minimum for each migration difficulty */
const PRICING: Record<MigrationDifficulty, { costPerLine: number; minimum: number; label: string }> = {
  evm_to_evm_same:      { costPerLine: 0.15, minimum: 5,  label: 'EVM → EVM (same language)' },
  evm_to_evm_adapted:   { costPerLine: 0.20, minimum: 8,  label: 'EVM → EVM (with adaptation)' },
  evm_to_non_evm:       { costPerLine: 0.35, minimum: 15, label: 'EVM → Non-EVM' },
  non_evm_to_evm:       { costPerLine: 0.30, minimum: 12, label: 'Non-EVM → EVM' },
  non_evm_to_non_evm:   { costPerLine: 0.45, minimum: 20, label: 'Non-EVM → Non-EVM' },
};

@Injectable()
export class MigrationCostService {
  private readonly logger = new Logger(MigrationCostService.name);

  /**
   * Estimate the PCTT cost for a migration.
   * @param sourceCode      The source contract code
   * @param sourceChain     Source blockchain ecosystem
   * @param targetChain     Target blockchain ecosystem
   * @param options         Migration options that affect cost
   */
  estimateCost(
    sourceCode: string,
    sourceChain: BlockchainEcosystem,
    targetChain: BlockchainEcosystem,
    options?: {
      optimizeForTarget?: boolean;
      includeTests?: boolean;
      customInstructions?: string;
    },
  ): MigrationCostEstimation {
    const linesOfCode = this.countLines(sourceCode);
    const difficulty = this.classifyDifficulty(sourceChain, targetChain);
    const pricing = PRICING[difficulty];

    // Base cost = lines × rate, at least the minimum
    const rawBase = Math.round(linesOfCode * pricing.costPerLine);
    const baseCost = Math.max(pricing.minimum, rawBase);

    // Options surcharges (percentage of base cost)
    let optionsSurcharge = 0;
    const optionBreakdown: string[] = [];

    if (options?.optimizeForTarget) {
      const surcharge = Math.round(baseCost * 0.20);
      optionsSurcharge += surcharge;
      optionBreakdown.push(`Optimize for target: +${surcharge} PCTT (20%)`);
    }
    if (options?.includeTests) {
      const surcharge = Math.round(baseCost * 0.30);
      optionsSurcharge += surcharge;
      optionBreakdown.push(`Generate tests: +${surcharge} PCTT (30%)`);
    }
    if (options?.customInstructions && options.customInstructions.trim()) {
      const surcharge = Math.round(baseCost * 0.10);
      optionsSurcharge += surcharge;
      optionBreakdown.push(`Custom instructions: +${surcharge} PCTT (10%)`);
    }

    const estimatedCost = baseCost + optionsSurcharge;

    this.logger.log(
      `📊 Migration cost: ${linesOfCode} lines × ${pricing.costPerLine} PCTT/line ` +
      `(${pricing.label}) = ${baseCost} + ${optionsSurcharge} options = ${estimatedCost} PCTT`,
    );

    return {
      estimatedCost,
      linesOfCode,
      costPerLine: pricing.costPerLine,
      difficulty,
      difficultyLabel: pricing.label,
      minimumCost: pricing.minimum,
      baseCost,
      optionsSurcharge,
      breakdown: {
        base: `${linesOfCode} lines × ${pricing.costPerLine} PCTT/line = ${rawBase} PCTT (min ${pricing.minimum})`,
        options: optionBreakdown,
      },
    };
  }

  /**
   * Count non-empty lines in source code.
   */
  private countLines(sourceCode: string): number {
    return sourceCode
      .split('\n')
      .filter((line) => line.trim().length > 0)
      .length;
  }

  /**
   * Classify the migration difficulty based on source/target VM types.
   */
  classifyDifficulty(
    sourceChain: BlockchainEcosystem,
    targetChain: BlockchainEcosystem,
  ): MigrationDifficulty {
    const sourceEVM = isEVMCompatible(sourceChain);
    const targetEVM = isEVMCompatible(targetChain);
    const sourceInfo = CHAIN_REGISTRY[sourceChain];
    const targetInfo = CHAIN_REGISTRY[targetChain];

    if (sourceEVM && targetEVM) {
      // Same language (both Solidity) → easiest
      if (sourceInfo.language === targetInfo.language) {
        return 'evm_to_evm_same';
      }
      // EVM but different language or special adaptations (Hedera HTS, etc.)
      return 'evm_to_evm_adapted';
    }

    if (sourceEVM && !targetEVM) {
      return 'evm_to_non_evm';
    }

    if (!sourceEVM && targetEVM) {
      return 'non_evm_to_evm';
    }

    // Non-EVM → Non-EVM
    return 'non_evm_to_non_evm';
  }

  /**
   * Get the pricing table for display purposes (frontend).
   */
  getPricingTable() {
    return Object.entries(PRICING).map(([key, value]) => ({
      difficulty: key,
      label: value.label,
      costPerLine: value.costPerLine,
      minimum: value.minimum,
    }));
  }
}
