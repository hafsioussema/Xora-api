import { Injectable, ConflictException, BadRequestException } from '@nestjs/common';
import { InjectModel } from '@nestjs/mongoose';
import { Model } from 'mongoose';
import { randomUUID } from 'crypto';
import { UsersService } from '../users/users.service';
import { PctIdempotency, PctIdempotencyDocument } from './schemas/pct-idempotency.schema';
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
  constructor(
    private readonly usersService: UsersService,
    @InjectModel(PctIdempotency.name)
    private readonly idempotencyModel: Model<PctIdempotencyDocument>,
  ) {}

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
    await this.usersService.resolvePcttBillingAccountByUserId(userId, {
      context: 'ensure-can-afford',
      throwOnMissing: true,
    });
    const balance = await this.usersService.getPcttBalanceById(userId);
    return { canAfford: balance >= minimumPct, balance };
  }

  async settleCharge(userId: string, estimate: BillingEstimate, idempotencyKey?: string): Promise<BillingSettlement | null> {
    await this.usersService.resolvePcttBillingAccountByUserId(userId, {
      context: 'settle-charge',
      throwOnMissing: true,
    });

    let lockAcquired = false;

    if (idempotencyKey) {
      const now = new Date();
      const lockedUntil = new Date(now.getTime() + 5 * 60000); // 5 minutes

      // Atomic lock
      const record = await this.idempotencyModel.findOneAndUpdate(
        { idempotencyKey },
        { 
          $setOnInsert: { 
            status: 'PENDING', 
            lockedUntil,
            createdAt: now 
          } 
        },
        { upsert: true, new: false } // new: false returns the document BEFORE update (or null if inserted)
      );

      if (record) {
        // Record existed before our update attempt
        if (record.status === 'SUCCESS') {
          return record.result as BillingSettlement;
        }

        if (record.status === 'PENDING') {
          // Check if orphan lock atomically
          const updatedRecord = await this.idempotencyModel.findOneAndUpdate(
            { _id: record._id, lockedUntil: { $lt: now } },
            { $set: { lockedUntil } },
            { new: true }
          );

          if (updatedRecord) {
            lockAcquired = true;
          } else {
            throw new ConflictException('A request with this idempotency key is already being processed.');
          }
        } else if (record.status === 'FAILED') {
          throw new BadRequestException('Previous request with this idempotency key failed. Please generate a new key to retry.');
        }
      } else {
        // We won the lock
        lockAcquired = true;
      }
    }

    const settled = await this.usersService.settlePcttAllowanceCharge(userId, estimate.estimatedPct);

    if (!settled.success) {
      if (idempotencyKey && lockAcquired) {
        await this.idempotencyModel.updateOne(
          { idempotencyKey },
          { $set: { status: 'FAILED', error: settled.error, lockedUntil: null } }
        );
      }
      return null;
    }

    const settlement: BillingSettlement = {
      chargeId: randomUUID(),
      chargedPct: estimate.estimatedPct,
      balanceBefore: settled.balanceBefore,
      balanceAfter: settled.newBalance,
      feature: estimate.feature,
      complexity: estimate.complexity,
    };

    if (idempotencyKey && lockAcquired) {
      await this.idempotencyModel.updateOne(
        { idempotencyKey },
        { $set: { status: 'SUCCESS', result: settlement, lockedUntil: null } }
      );
    }

    return settlement;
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
