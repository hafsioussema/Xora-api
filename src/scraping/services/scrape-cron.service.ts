import { Injectable, Logger } from '@nestjs/common';
import { Cron, CronExpression } from '@nestjs/schedule';
import { ScrapeWorkflowsCommand } from '../commands/scrape-workflows.command';
import { ScrapeDocsCommand } from '../commands/scrape-docs.command';

/**
 * Service to handle automated scraping and embedding tasks
 */
@Injectable()
export class ScrapeCronService {
    private readonly logger = new Logger(ScrapeCronService.name);

    constructor(
        private scrapeWorkflowsCommand: ScrapeWorkflowsCommand,
        private scrapeDocsCommand: ScrapeDocsCommand
    ) { }

    /**
     * Periodic documentation update (Daily at 3 AM)
     * Uses sitemap to discovery and crawl new documentation pages
     */
    @Cron(CronExpression.EVERY_DAY_AT_3AM)
    async handleDailyDocScrape() {
        this.logger.log('⏰ Starting scheduled documentation scrape...');
        try {
            await this.scrapeDocsCommand.execute({
                limit: 100,
                sitemap: true
            });
            this.logger.log('✅ Scheduled documentation scrape complete');
        } catch (error) {
            this.logger.error(`❌ Scheduled documentation scrape failed: ${error.message}`);
        }
    }

    /**
     * Periodic workflow template refresh (Weekly on Sunday at 4 AM)
     * Performs a deep scrape of n8n.io and n8nworkflows.xyz
     */
    @Cron(CronExpression.EVERY_WEEKEND)
    async handleWeeklyWorkflowScrape() {
        this.logger.log('⏰ Starting scheduled workflow scrape...');
        try {
            await this.scrapeWorkflowsCommand.execute({
                n8nPages: 50,
                xyzPages: 50,
                skipEmbedding: false
            });
            this.logger.log('✅ Scheduled workflow scrape complete');
        } catch (error) {
            this.logger.error(`❌ Scheduled workflow scrape failed: ${error.message}`);
        }
    }

    /**
     * Health check method to verify cron initialized
     */
    onModuleInit() {
        this.logger.log('🕒 ScrapeCronService initialized (Daily 3AM Docs, Weekly Workflows)');
    }
}
