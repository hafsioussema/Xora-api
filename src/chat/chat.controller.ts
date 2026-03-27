import { Controller, Post, Body, HttpException, HttpStatus, UseGuards, Req } from '@nestjs/common';
import { ChatService } from './chat.service';
import { UsersService } from '../users/users.service';
import { JwtAuthGuard } from '../auth/guards/jwt-auth.guard';
import { ApiBearerAuth } from '@nestjs/swagger';

import { IsString, IsNotEmpty, IsOptional, IsArray } from 'class-validator';

class ChatRequestDto {
  @IsString()
  @IsNotEmpty()
  message: string;

  @IsOptional()
  @IsArray()
  history?: any[];

  @IsOptional()
  @IsString()
  contextCode?: string;
}

@Controller('chat')
@UseGuards(JwtAuthGuard)
@ApiBearerAuth('JWT')
export class ChatController {
  constructor(
    private readonly chatService: ChatService,
    private readonly usersService: UsersService
  ) {}

  @Post()
  async handleChat(@Req() req: any, @Body() dto: ChatRequestDto) {
    if (!dto.message) {
      throw new HttpException('Message is required', HttpStatus.BAD_REQUEST);
    }
    
    try {
      const userId = req.user.sub || req.user.userId;
      const user = await this.usersService.findById(userId);
      const cost = 2; // Flat fee for ChatAssistant
      
      if (!user || user.pctBalance < cost) {
        throw new HttpException({
          message: 'Insufficient PCT balance to chat with AI',
          required: cost,
          balance: user?.pctBalance || 0
        }, HttpStatus.PAYMENT_REQUIRED);
      }

      const result = await this.chatService.processMessage(dto.message, dto.history || [], dto.contextCode);
      
      const deduction = await this.usersService.deductPctBalanceById(userId, cost);

      return {
        ...result,
        pctCost: cost,
        pctNewBalance: deduction.newBalance
      };
    } catch (error) {
      if (error instanceof HttpException) throw error;
      throw new HttpException(
        { message: 'Failed to process chat message', error: error.message },
        HttpStatus.INTERNAL_SERVER_ERROR
      );
    }
  }
}
