import { Module } from '@nestjs/common';
import { HttpModule } from '@nestjs/axios';
import { MongooseModule } from '@nestjs/mongoose';
import { ScheduleModule } from '@nestjs/schedule';
import { N8nScraperService } from './services/n8n-scraper.service';
import { WorkflowCleanerService } from './services/workflow-cleaner.service';
import { WorkflowEmbedderService } from './services/workflow-embedder.service';
import { N8nDocScraperService } from './services/n8n-doc-scraper.service';
import { DocEmbedderService } from './services/doc-embedder.service';
import { ScrapeCronService } from './services/scrape-cron.service';
import { ScrapedWorkflow, ScrapedWorkflowSchema } from './schemas/scraped-workflow.schema';
import { N8nDoc, N8nDocSchema } from './schemas/n8n-doc.schema';
import { ScrapeWorkflowsCommand } from './commands/scrape-workflows.command';
import { ScrapeDocsCommand } from './commands/scrape-docs.command';

@Module({
    imports: [
        HttpModule,
        ScheduleModule.forRoot(),
        MongooseModule.forFeature([
            { name: ScrapedWorkflow.name, schema: ScrapedWorkflowSchema },
            { name: N8nDoc.name, schema: N8nDocSchema }
        ])
    ],
    providers: [
        N8nScraperService,
        WorkflowCleanerService,
        WorkflowEmbedderService,
        N8nDocScraperService,
        DocEmbedderService,
        ScrapeCronService,
        ScrapeWorkflowsCommand,
        ScrapeDocsCommand
    ],
    exports: [
        N8nScraperService,
        WorkflowCleanerService,
        WorkflowEmbedderService,
        N8nDocScraperService,
        DocEmbedderService,
        ScrapeCronService,
        ScrapeWorkflowsCommand,
        ScrapeDocsCommand
    ]
})
export class ScrapingModule { }
