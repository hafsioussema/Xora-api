import { Injectable, Logger } from '@nestjs/common';
import { InjectModel } from '@nestjs/mongoose';
import { Model } from 'mongoose';
import { randomUUID } from 'crypto';
import { OmniChatSession, StoredChatMessage } from './schemas/omni-chat-session.schema';

/** Max messages kept per user (FIFO via $slice) */
const MAX_MESSAGES = 150;

@Injectable()
export class ChatPersistenceService {
  private readonly logger = new Logger(ChatPersistenceService.name);

  constructor(
    @InjectModel(OmniChatSession.name) private readonly sessionModel: Model<OmniChatSession>,
  ) {}

  async getHistory(userId: string): Promise<StoredChatMessage[]> {
    const doc = await this.sessionModel.findOne({ userId }).lean();
    return (doc?.messages as StoredChatMessage[]) || [];
  }

  async clearHistory(userId: string): Promise<void> {
    await this.sessionModel.updateOne({ userId }, { $set: { messages: [] } }, { upsert: false });
  }

  /**
   * Appends user + assistant messages after one chat turn.
   */
  async appendExchange(
    userId: string,
    userMsg: Pick<StoredChatMessage, 'id' | 'role' | 'content' | 'type'>,
    assistantPayload: Record<string, unknown>,
  ): Promise<void> {
    const assistantMsg: StoredChatMessage = {
      id: randomUUID(),
      role: 'model',
      content: String(assistantPayload.content ?? ''),
      type: String(assistantPayload.type ?? 'text'),
      tool: assistantPayload.tool as string | undefined,
      data: this.cloneSafe(assistantPayload.data),
      pendingConfirmationId: assistantPayload.pendingConfirmationId as string | undefined,
      costs: this.cloneSafe(assistantPayload.costs),
      buyPctPath: assistantPayload.buyPctPath as string | undefined,
    };

    try {
      await this.sessionModel.updateOne(
        { userId },
        {
          $setOnInsert: { userId },
          $push: {
            messages: {
              $each: [userMsg as StoredChatMessage, assistantMsg],
              $slice: -MAX_MESSAGES,
            },
          },
        },
        { upsert: true },
      );
    } catch (e: any) {
      this.logger.warn(`Failed to persist chat: ${e?.message}`);
    }
  }

  private cloneSafe(v: unknown): unknown {
    if (v === undefined) return undefined;
    try {
      return JSON.parse(JSON.stringify(v));
    } catch {
      return undefined;
    }
  }
}
