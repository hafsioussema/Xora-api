import { Injectable } from '@nestjs/common';
import { randomUUID } from 'crypto';
import { BlockchainEcosystem } from '../migration/interfaces/migration.interface';

export type PendingChatPayload =
  | { tool: 'generateContract'; prompt: string }
  | { tool: 'auditContract'; code: string; contractName: string }
  | {
      tool: 'migrateContract';
      sourceCode: string;
      explicitSource?: BlockchainEcosystem;
      targetChain: BlockchainEcosystem;
      customInstructions?: string;
    };

export interface PendingChatCosts {
  chat: number;
  tool: number;
  total: number;
  breakdownLabels?: string[];
}

interface PendingRecord {
  userId: string;
  expiresAt: number;
  payload: PendingChatPayload;
  costs: PendingChatCosts;
}

@Injectable()
export class ChatPendingConfirmationService {
  private readonly store = new Map<string, PendingRecord>();
  private readonly ttlMs = 15 * 60 * 1000;

  create(userId: string, payload: PendingChatPayload, costs: PendingChatCosts): string {
    this.prune();
    const id = randomUUID();
    this.store.set(id, {
      userId,
      expiresAt: Date.now() + this.ttlMs,
      payload,
      costs,
    });
    return id;
  }

  /** Remove and return pending if valid for this user */
  consume(userId: string, id: string): PendingRecord | null {
    this.prune();
    const rec = this.store.get(id);
    if (!rec || rec.userId !== userId) {
      return null;
    }
    if (Date.now() > rec.expiresAt) {
      this.store.delete(id);
      return null;
    }
    this.store.delete(id);
    return rec;
  }

  private prune() {
    const now = Date.now();
    for (const [k, v] of this.store) {
      if (v.expiresAt < now) {
        this.store.delete(k);
      }
    }
  }
}
