import { Command, CommandRunner, Option } from 'nest-commander';
import { Injectable, Logger } from '@nestjs/common';
import { N8nDocScraperService } from '../services/n8n-doc-scraper.service';
import { DocEmbedderService } from '../services/doc-embedder.service';

interface ScrapeDocsOptions {
    sitemap: boolean;
}

/**
 * CLI command for scraping and embedding n8n documentation
 * Usage: npm run scrape:docs
 */
@Command({
    name: 'scrape-docs',
    description: 'Scrape n8n documentation and embed into Pinecone (documentation namespace)',
})
@Injectable()
export class ScrapeDocsCommand extends CommandRunner {
    private readonly logger = new Logger(ScrapeDocsCommand.name);

    constructor(
        private scraper: N8nDocScraperService,
        private embedder: DocEmbedderService,
    ) {
        super();
    }

    /**
     * Programmatic execution of documentation scraping
     */
    async execute(options: { limit?: number; sitemap?: boolean }): Promise<void> {
        const useSitemap = options.sitemap ?? false;
        const maxPages = options.limit ?? 200;

        this.logger.log('📖 Phase 1B: n8n Documentation RAG Pipeline');
        this.logger.log(`→ Max pages: ${maxPages}`);
        this.logger.log(`→ Use Sitemap: ${useSitemap}`);

        // Step 1: Scrape docs
        this.logger.log('\n[1/2] Scraping documentation...');
        await this.scraper.scrapeDocumentation(maxPages, useSitemap);

        const stats = await this.scraper.getStats();
        this.logger.log(`📊 Stats: ${stats.total} total URLs in DB, ${stats.embedded} embedded`);
        this.logger.log(`   By category: ${JSON.stringify(stats.byCategory)}`);

        // Step 2: Embed into Pinecone
        this.logger.log('\n[2/2] Embedding docs into Pinecone (namespace: documentation)...');
        await this.embedder.embedPendingDocs(20);

        const finalStats = await this.scraper.getStats();
        this.logger.log(`\n✅ Done! ${finalStats.embedded}/${finalStats.total} pages embedded`);
    }

    async run(passedParams: string[], options: ScrapeDocsOptions): Promise<void> {
        const limit = passedParams[0] ? parseInt(passedParams[0], 10) : 200;
        await this.execute({
            limit,
            sitemap: options.sitemap
        });
    }

    @Option({
        flags: '-s, --sitemap',
        description: 'Use n8n documentation sitemap for URL discovery',
        defaultValue: false,
    })
    parseSitemap(val: string): boolean {
        return true;
    }
}
