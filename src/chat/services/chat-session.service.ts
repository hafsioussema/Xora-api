import { Injectable, Logger, NotFoundException } from '@nestjs/common';
import { InjectModel } from '@nestjs/mongoose';
import { Model, Types } from 'mongoose';
import { randomUUID } from 'crypto';
import { ChatSession, ChatMessage } from '../schemas/chat-session.schema';

/** Max messages kept per session (FIFO via $slice) */
const MAX_MESSAGES = 200;

@Injectable()
export class ChatSessionService {
  private readonly logger = new Logger(ChatSessionService.name);

  constructor(
    @InjectModel(ChatSession.name) private readonly sessionModel: Model<ChatSession>,
  ) {}

  /**
   * List all chat sessions for a user
   */
  async listSessions(userId: string, options?: { limit?: number; skip?: number }) {
    const limit = options?.limit ?? 50;
    const skip = options?.skip ?? 0;

    const sessions = await this.sessionModel
      .find({ userId })
      .sort({ pinned: -1, updatedAt: -1 })
      .skip(skip)
      .limit(limit)
      .select('title pinned messageCount preview updatedAt createdAt')
      .lean();

    const total = await this.sessionModel.countDocuments({ userId });

    return {
      items: sessions.map(s => ({
        session_id: s._id.toString(),
        title: s.title,
        pinned: s.pinned,
        message_count: s.messageCount,
        preview: s.preview,
        updated_at: s.updatedAt,
        created_at: s.createdAt,
      })),
      total,
      limit,
      skip,
    };
  }

  /**
   * Create a new chat session
   */
  async createSession(userId: string, title?: string): Promise<{ session_id: string; title: string }> {
    const sessionTitle = title?.trim() || `New Chat ${new Date().toLocaleDateString()}`;
    
    const session = await this.sessionModel.create({
      userId,
      title: sessionTitle,
      messages: [],
      pinned: false,
      messageCount: 0,
      preview: '',
    });

    return {
      session_id: session._id.toString(),
      title: session.title,
    };
  }

  /**
   * Get a single session with its messages
   */
  async getSession(sessionId: string, userId: string): Promise<ChatSession> {
    if (!Types.ObjectId.isValid(sessionId)) {
      throw new NotFoundException('Invalid session ID');
    }

    const session = await this.sessionModel.findOne({
      _id: new Types.ObjectId(sessionId),
      userId,
    });

    if (!session) {
      throw new NotFoundException('Chat session not found');
    }

    return session;
  }

  /**
   * Rename a session
   */
  async renameSession(sessionId: string, userId: string, title: string): Promise<void> {
    if (!Types.ObjectId.isValid(sessionId)) {
      throw new NotFoundException('Invalid session ID');
    }

    const result = await this.sessionModel.updateOne(
      { _id: new Types.ObjectId(sessionId), userId },
      { title: title.trim() },
    );

    if (result.matchedCount === 0) {
      throw new NotFoundException('Chat session not found');
    }
  }

  /**
   * Pin/unpin a session
   */
  async setPinned(sessionId: string, userId: string, pinned: boolean): Promise<void> {
    if (!Types.ObjectId.isValid(sessionId)) {
      throw new NotFoundException('Invalid session ID');
    }

    const result = await this.sessionModel.updateOne(
      { _id: new Types.ObjectId(sessionId), userId },
      { pinned },
    );

    if (result.matchedCount === 0) {
      throw new NotFoundException('Chat session not found');
    }
  }

  /**
   * Delete a session
   */
  async deleteSession(sessionId: string, userId: string): Promise<void> {
    if (!Types.ObjectId.isValid(sessionId)) {
      throw new NotFoundException('Invalid session ID');
    }

    const result = await this.sessionModel.deleteOne({
      _id: new Types.ObjectId(sessionId),
      userId,
    });

    if (result.deletedCount === 0) {
      throw new NotFoundException('Chat session not found');
    }
  }

  /**
   * Add messages to a session
   */
  async appendMessages(
    sessionId: string,
    userId: string,
    userMsg: Pick<ChatMessage, 'id' | 'role' | 'content' | 'type'>,
    assistantPayload: Record<string, unknown>,
  ): Promise<void> {
    if (!Types.ObjectId.isValid(sessionId)) {
      throw new NotFoundException('Invalid session ID');
    }

    const assistantMsg: ChatMessage = {
      id: randomUUID(),
      role: 'model',
      content: String(assistantPayload.content ?? ''),
      type: (assistantPayload.type as ChatMessage['type']) || 'text',
      tool: assistantPayload.tool as string | undefined,
      data: this.cloneSafe(assistantPayload.data),
      pendingConfirmationId: assistantPayload.pendingConfirmationId as string | undefined,
      costs: this.cloneSafe(assistantPayload.costs),
      buyPctPath: assistantPayload.buyPctPath as string | undefined,
      createdAt: new Date(),
    };

    // Update preview with first 100 chars of user message
    const preview = userMsg.content.slice(0, 100) + (userMsg.content.length > 100 ? '...' : '');

    try {
      await this.sessionModel.updateOne(
        { _id: new Types.ObjectId(sessionId), userId },
        {
          $push: {
            messages: {
              $each: [userMsg as ChatMessage, assistantMsg],
              $slice: -MAX_MESSAGES,
            },
          },
          $inc: { messageCount: 2 },
          $set: { preview, lastMessageAt: new Date() },
        },
      );
    } catch (e: any) {
      this.logger.warn(`Failed to append messages: ${e?.message}`);
      throw e;
    }
  }

  /**
   * Delete all sessions for a user
   */
  async deleteAllSessions(userId: string): Promise<void> {
    await this.sessionModel.deleteMany({ userId });
  }

  /**
   * Get most recent session for user (or create one if none exists)
   */
  async getOrCreateRecentSession(userId: string): Promise<{ session_id: string; title: string }> {
    const recent = await this.sessionModel
      .findOne({ userId })
      .sort({ updatedAt: -1 })
      .select('_id title')
      .lean();

    if (recent) {
      return { session_id: recent._id.toString(), title: recent.title };
    }

    // Create first session
    return this.createSession(userId);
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
