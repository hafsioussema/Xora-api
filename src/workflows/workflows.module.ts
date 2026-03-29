import { Module, forwardRef } from '@nestjs/common';
import { MongooseModule } from '@nestjs/mongoose';
import { WorkflowsService } from './workflows.service';
import { WorkflowsController } from './workflows.controller';
import { Workflow, WorkflowSchema } from './schemas/workflow.schema';
import { User, UserSchema } from '../users/schemas/user.schema';
import { EditorSession, EditorSessionSchema } from './schemas/editor-session.schema';

import { ConfigModule } from '@nestjs/config';
import { GroqProvider } from './adapters/ai/groq.provider';

import { TelegramAdapter } from './adapters/platforms/telegram.adapter';
import { N8nService } from './services/n8n.service';
import { SpeechToTextService } from './services/speech-to-text.service';
import { WorkflowAnalyzerService } from './services/workflow-analyzer.service';
import { RecommendationApplierService } from './services/recommendation-applier.service';
import { TwilioService } from './services/twilio.service';
import { DiscordService } from './services/discord.service';
import { GoogleOAuthService } from './services/google-oauth.service';
import { GoogleAuthController } from './controllers/google-auth.controller';
import { EditorSessionService } from './services/editor-session.service';
import { EditorController } from './controllers/editor.controller';
import { AIModule } from '../ai/ai.module';
import { CommonModule } from '../common/common.module';
import { UsersModule } from '../users/users.module';
import { PctBillingService } from '../billing/pct-billing.service';

@Module({
    imports: [
        MongooseModule.forFeature([
            { name: Workflow.name, schema: WorkflowSchema },
            { name: User.name, schema: UserSchema },
            { name: EditorSession.name, schema: EditorSessionSchema },
        ]),
        ConfigModule,
        CommonModule,
        UsersModule,
        forwardRef(() => AIModule),
    ],
    controllers: [WorkflowsController, GoogleAuthController, EditorController],
    providers: [
        WorkflowsService,
        GroqProvider,
        TelegramAdapter,
        N8nService,
        SpeechToTextService,
        WorkflowAnalyzerService,
        RecommendationApplierService,
        TwilioService,
        DiscordService,
        GoogleOAuthService,
        EditorSessionService,
        PctBillingService,
    ],
    exports: [WorkflowsService, GroqProvider, TelegramAdapter, N8nService, TwilioService, DiscordService, GoogleOAuthService],
})

export class WorkflowsModule { }
