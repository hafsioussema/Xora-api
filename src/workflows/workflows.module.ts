import { Module } from '@nestjs/common';
import { MongooseModule } from '@nestjs/mongoose';
import { WorkflowsService } from './workflows.service';
import { WorkflowsController } from './workflows.controller';
import { Workflow, WorkflowSchema } from './schemas/workflow.schema';

import { ConfigModule } from '@nestjs/config';
import { GroqProvider } from './adapters/ai/groq.provider';

import { TelegramAdapter } from './adapters/platforms/telegram.adapter';
import { N8nService } from './services/n8n.service';

@Module({
    imports: [
        MongooseModule.forFeature([{ name: Workflow.name, schema: WorkflowSchema }]),
        ConfigModule,
    ],
    controllers: [WorkflowsController],
    providers: [WorkflowsService, GroqProvider, TelegramAdapter, N8nService],
    exports: [GroqProvider, TelegramAdapter, N8nService],
})

export class WorkflowsModule { }
