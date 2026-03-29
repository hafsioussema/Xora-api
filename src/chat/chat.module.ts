import { Module } from '@nestjs/common';
import { MongooseModule } from '@nestjs/mongoose';
import { ChatController } from './chat.controller';
import { ChatService } from './chat.service';
import { ChatPendingConfirmationService } from './chat-pending-confirmation.service';
import { ChatPersistenceService } from './chat-persistence.service';
import { ChatSessionService } from './services/chat-session.service';
import { OmniChatSession, OmniChatSessionSchema } from './schemas/omni-chat-session.schema';
import { ChatSession, ChatSessionSchema } from './schemas/chat-session.schema';
import { SecurityAuditModule } from '../security-audit/security-audit.module';
import { IntegrationModule } from '../integration/integration.module';
import { UsersModule } from '../users/users.module';
import { MigrationModule } from '../migration/migration.module';

@Module({
  imports: [
    MongooseModule.forFeature([
      { name: OmniChatSession.name, schema: OmniChatSessionSchema },
      { name: ChatSession.name, schema: ChatSessionSchema },
    ]),
    SecurityAuditModule,
    IntegrationModule,
    UsersModule,
    MigrationModule,
  ],
  controllers: [ChatController],
  providers: [ChatService, ChatPendingConfirmationService, ChatPersistenceService, ChatSessionService],
  exports: [ChatService, ChatSessionService],
})
export class ChatModule {}
