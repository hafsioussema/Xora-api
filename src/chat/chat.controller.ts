import { Controller, Post, Get, Delete, Patch, Body, Param, Query, HttpException, HttpStatus, UseGuards, Req, Logger } from '@nestjs/common';
import { randomUUID } from 'crypto';
import { ChatService } from './chat.service';
import { ChatPersistenceService } from './chat-persistence.service';
import { ChatSessionService } from './services/chat-session.service';
import { UsersService } from '../users/users.service';
import { JwtAuthGuard } from '../auth/guards/jwt-auth.guard';
import { ApiBearerAuth } from '@nestjs/swagger';

import { IsString, IsNotEmpty, IsOptional, IsArray, IsBoolean, ValidateIf } from 'class-validator';

class ChatRequestDto {
  @ValidateIf((o: ChatRequestDto) => !o.pendingConfirmationId)
  @IsString()
  @IsNotEmpty()
  message?: string;

  @IsOptional()
  @IsArray()
  history?: any[];

  @IsOptional()
  @IsString()
  contextCode?: string;

  @IsOptional()
  @IsString()
  pendingConfirmationId?: string;

  @IsOptional()
  @IsString()
  sessionId?: string;
}

class CreateSessionDto {
  @IsOptional()
  @IsString()
  title?: string;
}

class RenameSessionDto {
  @IsString()
  @IsNotEmpty()
  title: string;
}

class PinSessionDto {
  @IsBoolean()
  pinned: boolean;
}

@Controller('chat')
@UseGuards(JwtAuthGuard)
@ApiBearerAuth('JWT')
export class ChatController {
  private readonly logger = new Logger(ChatController.name);

  constructor(
    private readonly chatService: ChatService,
    private readonly usersService: UsersService,
    private readonly chatPersistence: ChatPersistenceService,
    private readonly chatSessionService: ChatSessionService,
  ) {}

  /* ═══════════════════════════════════════════════════════════════
   * SESSION MANAGEMENT (ChatGPT-style multiple conversations)
   * ═══════════════════════════════════════════════════════════════ */

  @Get('sessions')
  async listSessions(@Req() req: any, @Query('limit') limit?: string, @Query('skip') skip?: string) {
    const userId = req.user.sub || req.user.userId;
    const result = await this.chatSessionService.listSessions(userId, {
      limit: limit ? parseInt(limit, 10) : undefined,
      skip: skip ? parseInt(skip, 10) : undefined,
    });
    return result;
  }

  @Post('sessions')
  async createSession(@Req() req: any, @Body() dto: CreateSessionDto) {
    const userId = req.user.sub || req.user.userId;
    const result = await this.chatSessionService.createSession(userId, dto.title);
    return result;
  }

  @Get('sessions/:sessionId')
  async getSession(@Req() req: any, @Param('sessionId') sessionId: string) {
    const userId = req.user.sub || req.user.userId;
    const session = await this.chatSessionService.getSession(sessionId, userId);
    return {
      session_id: session._id.toString(),
      title: session.title,
      pinned: session.pinned,
      message_count: session.messageCount,
      messages: session.messages,
      preview: session.preview,
      created_at: session.createdAt,
      updated_at: session.updatedAt,
    };
  }

  @Patch('sessions/:sessionId')
  async renameSession(@Req() req: any, @Param('sessionId') sessionId: string, @Body() dto: RenameSessionDto) {
    const userId = req.user.sub || req.user.userId;
    await this.chatSessionService.renameSession(sessionId, userId, dto.title);
    return { ok: true };
  }

  @Patch('sessions/:sessionId/pin')
  async pinSession(@Req() req: any, @Param('sessionId') sessionId: string, @Body() dto: PinSessionDto) {
    const userId = req.user.sub || req.user.userId;
    await this.chatSessionService.setPinned(sessionId, userId, dto.pinned);
    return { ok: true, pinned: dto.pinned };
  }

  @Delete('sessions/:sessionId')
  async deleteSession(@Req() req: any, @Param('sessionId') sessionId: string) {
    const userId = req.user.sub || req.user.userId;
    await this.chatSessionService.deleteSession(sessionId, userId);
    return { ok: true };
  }

  @Delete('sessions')
  async deleteAllSessions(@Req() req: any) {
    const userId = req.user.sub || req.user.userId;
    await this.chatSessionService.deleteAllSessions(userId);
    return { ok: true };
  }

  /* ═══════════════════════════════════════════════════════════════
   * LEGACY SINGLE-SESSION ENDPOINTS (Backward compatibility)
   * ═══════════════════════════════════════════════════════════════ */

  @Get('history')
  async getHistory(@Req() req: any) {
    const userId = req.user.sub || req.user.userId;
    const messages = await this.chatPersistence.getHistory(userId);
    return { messages };
  }

  @Delete('history')
  async clearHistory(@Req() req: any) {
    const userId = req.user.sub || req.user.userId;
    await this.chatPersistence.clearHistory(userId);
    return { ok: true };
  }

  /* ═══════════════════════════════════════════════════════════════
   * CHAT ENDPOINT (supports both legacy and session-based)
   * ═══════════════════════════════════════════════════════════════ */

  @Post()
  async handleChat(@Req() req: any, @Body() dto: ChatRequestDto) {
    if (!dto.pendingConfirmationId && !dto.message) {
      throw new HttpException('Message or pendingConfirmationId is required', HttpStatus.BAD_REQUEST);
    }

    try {
      const userId = req.user.sub || req.user.userId;
      const user = await this.usersService.findById(userId);
      if (!user) {
        throw new HttpException('User not found', HttpStatus.UNAUTHORIZED);
      }

      const cost = 2;

      // Handle session-based chat (ChatGPT-style)
      if (dto.sessionId) {
        return this.handleSessionChat(userId, dto, cost);
      }

      // Legacy single-session chat
      if (dto.pendingConfirmationId) {
        const confirmUserText = this.lastUserContentFromHistory(dto.history);
        const result = await this.chatService.processMessage(
          '',
          dto.history || [],
          dto.contextCode,
          userId,
          { pendingConfirmationId: dto.pendingConfirmationId },
        );

        if ((result as any).skipFlatChatFee) {
          await this.persistExchange(userId, confirmUserText, result as Record<string, unknown>);
          return result;
        }

        const deduction = await this.usersService.deductPcttBalanceById(userId, cost);
        if (!deduction.success) {
          throw new HttpException(
            {
              message: deduction.error || 'PCTT payment failed',
              required: cost,
              pcttBalance: deduction.newBalance,
              walletAddress: user.walletAddress,
            },
            HttpStatus.PAYMENT_REQUIRED,
          );
        }
        const finalBalance = deduction.newBalance;
        const payload: any = {
          ...result,
          pcttCost: cost,
          pcttNewBalance: finalBalance,
        };
        const r = result as Record<string, unknown>;
        if (r.data && typeof r.data === 'object') {
          payload.data = { ...(r.data as object), pcttNewBalance: finalBalance, chatFeePctt: cost };
        }
        await this.persistExchange(userId, confirmUserText, payload as Record<string, unknown>);
        return payload;
      }

      // Check live on-chain PCTT balance from Hedera testnet mirror node
      this.logger.debug(`📊 Checking PCTT balance for user ${userId}`);
      const pcttBalance = await this.usersService.getPcttBalanceById(userId);
      this.logger.debug(`💰 PCTT balance retrieved: ${pcttBalance} PCTT (wallet: ${user.walletAddress})`);

      if (pcttBalance < cost) {
        this.logger.warn(`❌ Insufficient balance: ${pcttBalance} PCTT available, ${cost} PCTT required`);
        throw new HttpException(
          {
            message: 'Insufficient PCTT balance to chat with AI',
            required: cost,
            pcttBalance,
            walletAddress: user.walletAddress,
          },
          HttpStatus.PAYMENT_REQUIRED,
        );
      }

      this.logger.debug(`✅ Balance check passed: ${pcttBalance} PCTT >= ${cost} PCTT`);

      const upfront = await this.usersService.deductPcttBalanceById(userId, cost);
      if (!upfront.success) {
        throw new HttpException(
          {
            message: upfront.error || 'PCTT payment failed',
            required: cost,
            pcttBalance: upfront.newBalance,
            walletAddress: user.walletAddress,
          },
          HttpStatus.PAYMENT_REQUIRED,
        );
      }

      try {
        const result = await this.chatService.processMessage(
          dto.message!,
          dto.history || [],
          dto.contextCode,
          userId,
        );

        if ((result as any).skipFlatChatFee) {
          await this.usersService.refundPcttBalanceById(userId, cost);
          const finalBalance = await this.usersService.getPcttBalanceById(userId);
          await this.persistExchange(userId, dto.message!, { ...result, pcttCost: 0, pcttNewBalance: finalBalance } as Record<string, unknown>);
          return { ...result, pcttCost: 0, pcttNewBalance: finalBalance };
        }

        const finalBalance = await this.usersService.getPcttBalanceById(userId);
        const payload: any = {
          ...result,
          pcttCost: cost,
          pcttNewBalance: finalBalance,
        };
        const r = result as Record<string, unknown>;
        if (r.data && typeof r.data === 'object') {
          payload.data = { ...(r.data as object), pcttNewBalance: finalBalance, chatFeePctt: cost };
        }
        await this.persistExchange(userId, dto.message!, payload as Record<string, unknown>);
        return payload;
      } catch (err) {
        await this.usersService.refundPcttBalanceById(userId, cost);
        throw err;
      }
    } catch (error) {
      if (error instanceof HttpException) throw error;
      throw new HttpException(
        { message: 'Failed to process chat message', error: error.message },
        HttpStatus.INTERNAL_SERVER_ERROR,
      );
    }
  }

  private async handleSessionChat(userId: string, dto: ChatRequestDto, cost: number) {
    // Get or verify session exists
    const session = await this.chatSessionService.getSession(dto.sessionId!, userId);

    if (dto.pendingConfirmationId) {
      const confirmUserText = this.lastUserContentFromHistory(dto.history);
      const result = await this.chatService.processMessage(
        '',
        dto.history || [],
        dto.contextCode,
        userId,
        { pendingConfirmationId: dto.pendingConfirmationId },
      );

      if ((result as any).skipFlatChatFee) {
        await this.persistSessionExchange(dto.sessionId!, userId, confirmUserText, result as Record<string, unknown>);
        return result;
      }

      const deduction = await this.usersService.deductPcttBalanceById(userId, cost);
      if (!deduction.success) {
        throw new HttpException(
          {
            message: deduction.error || 'PCTT payment failed',
            required: cost,
            pcttBalance: deduction.newBalance,
          },
          HttpStatus.PAYMENT_REQUIRED,
        );
      }
      const finalBalance = deduction.newBalance;
      const payload: any = {
        ...result,
        pcttCost: cost,
        pcttNewBalance: finalBalance,
      };
      const r = result as Record<string, unknown>;
      if (r.data && typeof r.data === 'object') {
        payload.data = { ...(r.data as object), pcttNewBalance: finalBalance, chatFeePctt: cost };
      }
      await this.persistSessionExchange(dto.sessionId!, userId, confirmUserText, payload as Record<string, unknown>);
      return payload;
    }

    // Check live on-chain PCTT balance from Hedera testnet mirror node
    const pcttBalance = await this.usersService.getPcttBalanceById(userId);
    if (pcttBalance < cost) {
      throw new HttpException(
        {
          message: 'Insufficient PCTT balance to chat with AI',
          required: cost,
          pcttBalance,
        },
        HttpStatus.PAYMENT_REQUIRED,
      );
    }

    const upfront = await this.usersService.deductPcttBalanceById(userId, cost);
    if (!upfront.success) {
      throw new HttpException(
        {
          message: upfront.error || 'PCTT payment failed',
          required: cost,
          pcttBalance: upfront.newBalance,
        },
        HttpStatus.PAYMENT_REQUIRED,
      );
    }

    try {
      const result = await this.chatService.processMessage(
        dto.message!,
        dto.history || session.messages.map(m => ({ role: m.role, content: m.content })),
        dto.contextCode,
        userId,
      );

      if ((result as any).skipFlatChatFee) {
        await this.usersService.refundPcttBalanceById(userId, cost);
        const finalBalance = await this.usersService.getPcttBalanceById(userId);
        await this.persistSessionExchange(dto.sessionId!, userId, dto.message!, { ...result, pcttCost: 0, pcttNewBalance: finalBalance } as Record<string, unknown>);
        return { ...result, pcttCost: 0, pcttNewBalance: finalBalance };
      }

      const finalBalance = await this.usersService.getPcttBalanceById(userId);
      const payload: any = {
        ...result,
        pcttCost: cost,
        pcttNewBalance: finalBalance,
      };
      const r = result as Record<string, unknown>;
      if (r.data && typeof r.data === 'object') {
        payload.data = { ...(r.data as object), pcttNewBalance: finalBalance, chatFeePctt: cost };
      }
      await this.persistSessionExchange(dto.sessionId!, userId, dto.message!, payload as Record<string, unknown>);
      return payload;
    } catch (err) {
      await this.usersService.refundPcttBalanceById(userId, cost);
      throw err;
    }
  }

  private lastUserContentFromHistory(history: unknown[] | undefined): string {
    if (!Array.isArray(history) || history.length === 0) return '[Confirmation]';
    const last = history[history.length - 1] as { role?: string; content?: string };
    if (last?.role === 'user' && typeof last.content === 'string') return last.content;
    return '[Confirmation]';
  }

  private async persistExchange(
    userId: string,
    userContent: string,
    assistant: Record<string, unknown>,
  ): Promise<void> {
    const userMsg = {
      id: randomUUID(),
      role: 'user',
      content: userContent,
      type: 'text',
    };
    await this.chatPersistence.appendExchange(userId, userMsg, assistant);
  }

  private async persistSessionExchange(
    sessionId: string,
    userId: string,
    userContent: string,
    assistant: Record<string, unknown>,
  ): Promise<void> {
    const userMsg = {
      id: randomUUID(),
      role: 'user' as const,
      content: userContent,
      type: 'text' as const,
    };
    await this.chatSessionService.appendMessages(sessionId, userId, userMsg, assistant);
  }
}
