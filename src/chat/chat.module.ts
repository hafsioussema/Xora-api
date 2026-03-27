import { Module } from '@nestjs/common';
import { ChatController } from './chat.controller';
import { ChatService } from './chat.service';
import { SecurityAuditModule } from '../security-audit/security-audit.module';
import { IntegrationModule } from '../integration/integration.module';

@Module({
  imports: [SecurityAuditModule, IntegrationModule],
  controllers: [ChatController],
  providers: [ChatService],
  exports: [ChatService],
})
export class ChatModule {}
