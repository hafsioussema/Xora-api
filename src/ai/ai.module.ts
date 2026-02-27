import { Module } from '@nestjs/common';
import { ConfigModule } from '@nestjs/config';
import { MongooseModule } from '@nestjs/mongoose';
import { ScrapingModule } from '../scraping/scraping.module';
import { RAGWorkflowGeneratorService } from './services/rag-workflow-generator.service';
import { AIWorkflowController } from './controllers/ai-workflow.controller';
import { ScrapedWorkflow, ScrapedWorkflowSchema } from '../scraping/schemas/scraped-workflow.schema';

@Module({
    imports: [
        ConfigModule,
        ScrapingModule,
        MongooseModule.forFeature([
            { name: ScrapedWorkflow.name, schema: ScrapedWorkflowSchema },
        ]),
    ],
    controllers: [AIWorkflowController],
    providers: [RAGWorkflowGeneratorService],
    exports: [RAGWorkflowGeneratorService],
})
export class AIModule { }
