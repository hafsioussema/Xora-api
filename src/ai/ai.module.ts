import { Module, forwardRef } from '@nestjs/common';
import { ConfigModule } from '@nestjs/config';
import { MongooseModule } from '@nestjs/mongoose';
import { ScrapingModule } from '../scraping/scraping.module';
import { RAGWorkflowGeneratorService } from './services/rag-workflow-generator.service';
import { AIWorkflowOrchestratorService } from './services/ai-workflow-orchestrator.service';
import { AIScreenshotOrchestratorService } from './services/ai-screenshot-orchestrator.service';
import { VisionAnalysisOrchestratorService } from './services/vision-analysis-orchestrator.service';
import { AIWorkflowController } from './controllers/ai-workflow.controller';
import { ScrapedWorkflow, ScrapedWorkflowSchema } from '../scraping/schemas/scraped-workflow.schema';
import { WorkflowsModule } from '../workflows/workflows.module';

@Module({
    imports: [
        ConfigModule,
        ScrapingModule,
        forwardRef(() => WorkflowsModule),
        MongooseModule.forFeature([
            { name: ScrapedWorkflow.name, schema: ScrapedWorkflowSchema },
        ]),
    ],
    controllers: [AIWorkflowController],
    providers: [AIWorkflowOrchestratorService, RAGWorkflowGeneratorService, AIScreenshotOrchestratorService, VisionAnalysisOrchestratorService],
    exports: [AIWorkflowOrchestratorService, RAGWorkflowGeneratorService, AIScreenshotOrchestratorService, VisionAnalysisOrchestratorService],
})
export class AIModule { }
