import { Module } from '@nestjs/common';
import { MongooseModule } from '@nestjs/mongoose';
import { WorkflowsService } from './workflows.service';
import { WorkflowsController } from './workflows.controller';
import { Workflow, WorkflowSchema } from './schemas/workflow.schema';
import { User, UserSchema } from '../users/schemas/user.schema';

import { ConfigModule } from '@nestjs/config';
import { GroqProvider } from './adapters/ai/groq.provider';

import { TelegramAdapter } from './adapters/platforms/telegram.adapter';
import { N8nService } from './services/n8n.service';
import { TwilioService } from './services/twilio.service';
import { DiscordService } from './services/discord.service';
import { GoogleOAuthService } from './services/google-oauth.service';
import { GoogleAuthController } from './controllers/google-auth.controller';
import { EncryptionService } from '../common/services/encryption.service';

@Module({
    imports: [
        MongooseModule.forFeature([
            { name: Workflow.name, schema: WorkflowSchema },
            { name: User.name, schema: UserSchema },
        ]),
        ConfigModule,
    ],
    controllers: [WorkflowsController, GoogleAuthController],
    providers: [
        WorkflowsService,
        GroqProvider,
        TelegramAdapter,
        N8nService,
        TwilioService,
        DiscordService,
        GoogleOAuthService,
        EncryptionService,
    ],
    exports: [GroqProvider, TelegramAdapter, N8nService, TwilioService, DiscordService, GoogleOAuthService],
})

export class WorkflowsModule { }
