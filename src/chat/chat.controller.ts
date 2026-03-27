import { Controller, Post, Body, HttpException, HttpStatus } from '@nestjs/common';
import { ChatService } from './chat.service';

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
export class ChatController {
  constructor(private readonly chatService: ChatService) {}

  @Post()
  async handleChat(@Body() dto: ChatRequestDto) {
    if (!dto.message) {
      throw new HttpException('Message is required', HttpStatus.BAD_REQUEST);
    }
    
    try {
      return await this.chatService.processMessage(dto.message, dto.history || [], dto.contextCode);
    } catch (error) {
      throw new HttpException(
        { message: 'Failed to process chat message', error: error.message },
        HttpStatus.INTERNAL_SERVER_ERROR
      );
    }
  }
}
