import { Module } from '@nestjs/common';
import { HttpModule } from '@nestjs/axios';
import { MongooseModule } from '@nestjs/mongoose';
import { N8nScraperService } from './services/n8n-scraper.service';
import { WorkflowCleanerService } from './services/workflow-cleaner.service';
import { WorkflowEmbedderService } from './services/workflow-embedder.service';
import { ScrapedWorkflow, ScrapedWorkflowSchema } from './schemas/scraped-workflow.schema';
import { ScrapeWorkflowsCommand } from './commands/scrape-workflows.command';

@Module({
    imports: [
        HttpModule,
        MongooseModule.forFeature([
            { name: ScrapedWorkflow.name, schema: ScrapedWorkflowSchema }
        ])
    ],
    providers: [
        N8nScraperService,
        WorkflowCleanerService,
        WorkflowEmbedderService,
        ScrapeWorkflowsCommand
    ],
    exports: [
        N8nScraperService,
        WorkflowCleanerService,
        WorkflowEmbedderService,
        ScrapeWorkflowsCommand
    ]
})
export class ScrapingModule { }
