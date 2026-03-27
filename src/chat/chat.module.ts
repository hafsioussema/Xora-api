import { Module } from '@nestjs/common';
import { ChatController } from './chat.controller';
import { ChatService } from './chat.service';
import { SecurityAuditModule } from '../security-audit/security-audit.module';
import { IntegrationModule } from '../integration/integration.module';
import { UsersModule } from '../users/users.module';

@Module({
  imports: [SecurityAuditModule, IntegrationModule, UsersModule],
  controllers: [ChatController],
  providers: [ChatService],
  exports: [ChatService],
})
export class ChatModule {}
