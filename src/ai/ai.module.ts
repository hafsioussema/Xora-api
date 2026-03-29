import { Module, forwardRef } from '@nestjs/common';
import { ConfigModule } from '@nestjs/config';
import { MongooseModule } from '@nestjs/mongoose';
import { ScrapingModule } from '../scraping/scraping.module';
import { RAGWorkflowGeneratorService } from './services/rag-workflow-generator.service';
import { AIWorkflowOrchestratorService } from './services/ai-workflow-orchestrator.service';
import { AIScreenshotOrchestratorService } from './services/ai-screenshot-orchestrator.service';
import { AIWorkflowController } from './controllers/ai-workflow.controller';
import { ScrapedWorkflow, ScrapedWorkflowSchema } from '../scraping/schemas/scraped-workflow.schema';
import { WorkflowsModule } from '../workflows/workflows.module';
import { UsersModule } from '../users/users.module';
import { PctBillingService } from '../billing/pct-billing.service';

@Module({
    imports: [
        ConfigModule,
        UsersModule,
        ScrapingModule,
        forwardRef(() => WorkflowsModule),
        MongooseModule.forFeature([
            { name: ScrapedWorkflow.name, schema: ScrapedWorkflowSchema },
        ]),
    ],
    controllers: [AIWorkflowController],
    providers: [AIWorkflowOrchestratorService, RAGWorkflowGeneratorService, AIScreenshotOrchestratorService, PctBillingService],
    exports: [AIWorkflowOrchestratorService, RAGWorkflowGeneratorService, AIScreenshotOrchestratorService],
})
export class AIModule { }
