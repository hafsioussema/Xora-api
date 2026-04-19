import { Injectable } from '@nestjs/common';
import { randomUUID } from 'crypto';
import { UsersService } from '../users/users.service';
import {
  BillableFeature,
  BillingComplexity,
  COMPLEXITY_MULTIPLIERS,
  FEATURE_PRICING,
} from './pct-pricing.constants';

export interface BillingEstimate {
  feature: BillableFeature;
  complexity: BillingComplexity;
  estimatedPct: number;
  minimumPct: number;
  maximumPct: number;
}

export interface BillingSettlement {
  chargeId: string;
  chargedPct: number;
  balanceBefore: number;
  balanceAfter: number;
  feature: BillableFeature;
  complexity: BillingComplexity;
}

@Injectable()
export class PctBillingService {
  constructor(private readonly usersService: UsersService) {}

  estimate(feature: BillableFeature, signal: string): BillingEstimate {
    const complexity = this.inferComplexity(signal);
    const pricing = FEATURE_PRICING[feature];
    const multiplier = COMPLEXITY_MULTIPLIERS[complexity];

    const raw = Math.round(pricing.basePct * multiplier);
    const estimatedPct = this.clamp(raw, pricing.minPct, pricing.maxPct);

    return {
      feature,
      complexity,
      estimatedPct,
      minimumPct: pricing.minPct,
      maximumPct: pricing.maxPct,
    };
  }

  async ensureCanAfford(userId: string, minimumPct: number): Promise<{ canAfford: boolean; balance: number }> {
    const balance = await this.usersService.getPcttBalanceById(userId);
    return { canAfford: balance >= minimumPct, balance };
  }

  async settleCharge(userId: string, estimate: BillingEstimate): Promise<BillingSettlement | null> {
    const balanceBefore = await this.usersService.getPcttBalanceById(userId);
    const deduction = await this.usersService.deductPcttBalanceById(userId, estimate.estimatedPct);

    if (!deduction.success) {
      return null;
    }

    return {
      chargeId: randomUUID(),
      chargedPct: estimate.estimatedPct,
      balanceBefore,
      balanceAfter: deduction.newBalance,
      feature: estimate.feature,
      complexity: estimate.complexity,
    };
  }

  private inferComplexity(signal: string): BillingComplexity {
    const normalized = (signal || '').trim();
    const len = normalized.length;

    if (len > 1400) {
      return 'complex';
    }

    if (len > 450) {
      return 'medium';
    }

    return 'simple';
  }

  private clamp(value: number, min: number, max: number): number {
    return Math.max(min, Math.min(max, value));
  }
}
