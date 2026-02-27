import { Injectable, Logger } from '@nestjs/common';
import { InjectModel } from '@nestjs/mongoose';
import { Model } from 'mongoose';
import { N8nScraperService } from '../services/n8n-scraper.service';
import { WorkflowCleanerService } from '../services/workflow-cleaner.service';
import { WorkflowEmbedderService } from '../services/workflow-embedder.service';
import { ScrapedWorkflow } from '../schemas/scraped-workflow.schema';

@Injectable()
export class ScrapeWorkflowsCommand {
    private readonly logger = new Logger(ScrapeWorkflowsCommand.name);

    constructor(
        private n8nScraper: N8nScraperService,
        private cleaner: WorkflowCleanerService,
        private embedder: WorkflowEmbedderService,
        @InjectModel(ScrapedWorkflow.name) private workflowModel: Model<ScrapedWorkflow>
    ) { }

    /**
     * Execute complete scraping pipeline
     */
    async execute(options?: {
        n8nPages?: number;
        xyzPages?: number;
        skipEmbedding?: boolean;
    }): Promise<void> {
        const startTime = Date.now();

        this.logger.log('🚀 Starting workflow scraping pipeline...\n');

        // Default options
        const n8nPages = options?.n8nPages || 50;
        const xyzPages = options?.xyzPages || 50;
        const skipEmbedding = options?.skipEmbedding || false;

        let n8nWorkflows = [];
        let xyzWorkflows = [];

        // 1. Scrape n8n.io
        if (n8nPages > 0) {
            this.logger.log(`📥 Scraping n8n.io (${n8nPages} pages)...`);
            n8nWorkflows = await this.n8nScraper.scrapeN8nWorkflows(n8nPages);
            this.logger.log(`✅ Scraped ${n8nWorkflows.length} workflows from n8n.io\n`);
        }

        // 2. Scrape n8nworkflows.xyz
        if (xyzPages > 0) {
            this.logger.log(`📥 Scraping n8nworkflows.xyz (${xyzPages} pages)...`);
            xyzWorkflows = await this.n8nScraper.scrapeN8nWorkflowsXYZ(xyzPages);
            this.logger.log(`✅ Scraped ${xyzWorkflows.length} workflows from n8nworkflows.xyz\n`);
        }

        // 3. Combine
        const allWorkflows = [...n8nWorkflows, ...xyzWorkflows];
        this.logger.log(`📊 Total workflows scraped: ${allWorkflows.length}\n`);

        if (allWorkflows.length === 0) {
            this.logger.warn('No workflows were scraped. Exiting pipeline.');
            return;
        }

        // 4. Clean & normalize
        this.logger.log('🧹 Cleaning and normalizing workflows...');
        const cleanedWorkflows = allWorkflows
            .map(w => this.cleaner.cleanWorkflow(w))
            .filter(w => w !== null);
        this.logger.log(`✅ Cleaned ${cleanedWorkflows.length} workflows\n`);

        // 5. Save to MongoDB
        this.logger.log('💾 Saving to MongoDB...');
        let savedCount = 0;
        for (const workflow of cleanedWorkflows) {
            try {
                await this.workflowModel.findOneAndUpdate(
                    { id: workflow.id },
                    workflow,
                    { upsert: true, new: true }
                );
                savedCount++;
            } catch (error) {
                this.logger.error(`Failed to save ${workflow.id}: ${error.message}`);
            }
        }
        this.logger.log(`✅ Saved ${savedCount} workflows to database\n`);

        // 6. Embed (optional)
        if (!skipEmbedding && cleanedWorkflows.length > 0) {
            this.logger.log('🔮 Embedding workflows...');
            try {
                await this.embedder.embedWorkflowsBatch(cleanedWorkflows);

                // Mark as embedded
                await this.workflowModel.updateMany(
                    { id: { $in: cleanedWorkflows.map(w => w.id) } },
                    { isEmbedded: true, embeddedAt: new Date() }
                );

                this.logger.log(`✅ Embedded ${cleanedWorkflows.length} workflows\n`);
            } catch (error) {
                this.logger.error(`❌ Embedding failed: ${error.message}`);
            }
        } else {
            this.logger.log('⏭️  Skipping embedding (use --embed flag to embed, or skipped due to 0 workflows)\n');
        }

        // Stats
        const duration = ((Date.now() - startTime) / 1000 / 60).toFixed(2);
        this.logger.log('📈 Statistics:');
        this.logger.log(`   Total scraped: ${allWorkflows.length}`);
        this.logger.log(`   Successfully cleaned: ${cleanedWorkflows.length}`);
        this.logger.log(`   Saved to DB: ${savedCount}`);
        this.logger.log(`   Embedded: ${skipEmbedding ? 0 : cleanedWorkflows.length}`);
        this.logger.log(`   Duration: ${duration} minutes\n`);

        this.logger.log('🎉 Scraping pipeline complete!');
    }
}
