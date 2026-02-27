import { Injectable, Logger } from '@nestjs/common';
import { InjectModel } from '@nestjs/mongoose';
import { Model } from 'mongoose';
import * as cheerio from 'cheerio';
import { N8nDoc } from '../schemas/n8n-doc.schema';

const BASE_URL = 'https://docs.n8n.io';

/** Pages to start scraping from, organized by category */
const SEED_PAGES: Array<{ url: string; category: string }> = [
    { url: '/integrations/', category: 'integration' },
    { url: '/workflows/', category: 'workflow' },
    { url: '/code/', category: 'concept' },
    { url: '/credentials/', category: 'concept' },
    { url: '/data/', category: 'concept' },
    { url: '/flow-logic/', category: 'workflow' },
];

/** Map inferred category from the URL path */
function inferCategory(url: string): string {
    if (url.includes('/integrations/') || url.includes('/nodes/')) return 'node';
    if (url.includes('/workflows/')) return 'workflow';
    if (url.includes('/api/')) return 'api';
    if (url.includes('/code/')) return 'concept';
    return 'concept';
}

/** Infer the n8n node type from the URL (e.g., /integrations/builtin/core-nodes/n8n-nodes-base.telegram/) */
function inferNodeType(url: string): string | null {
    const match = url.match(/n8n-nodes-[a-zA-Z]+\.[a-zA-Z]+/);
    return match ? match[0] : null;
}

/**
 * Service for scraping n8n documentation pages
 */
@Injectable()
export class N8nDocScraperService {
    private readonly logger = new Logger(N8nDocScraperService.name);
    private visited = new Set<string>();

    constructor(
        @InjectModel(N8nDoc.name) private docModel: Model<N8nDoc>,
    ) { }

    /**
     * Scrape n8n docs starting from seed pages or sitemap
     * @param maxPages - Maximum pages to scrape (default 200)
     * @param useSitemap - If true, import all URLs from sitemap first
     */
    async scrapeDocumentation(maxPages = 200, useSitemap = false): Promise<void> {
        if (useSitemap) {
            await this.importUrlsFromSitemap();
        }

        this.logger.log(`🕷️ Starting n8n documentation scraping (max: ${maxPages} pages)`);
        this.visited.clear();

        // Get unembedded or newly imported pages from DB
        const queue: Array<{ url: string; category: string }> = [...SEED_PAGES];

        // If we used sitemap, the DB already contains stubs.
        // We'll prioritize pages that have no content yet.
        const pendingDocs = await this.docModel.find({ content: { $exists: false } }).limit(maxPages);
        for (const doc of pendingDocs) {
            queue.push({ url: doc.url.replace(BASE_URL, ''), category: doc.category });
        }

        let scraped = 0;
        while (queue.length > 0 && scraped < maxPages) {
            const { url, category } = queue.shift()!;
            const fullUrl = url.startsWith('http') ? url : `${BASE_URL}${url}`;

            if (this.visited.has(fullUrl)) continue;
            this.visited.add(fullUrl);

            try {
                const page = await this.scrapePage(fullUrl, category);
                if (!page) continue;

                // Upsert to MongoDB
                await this.docModel.findOneAndUpdate(
                    { url: page.url },
                    page,
                    { upsert: true, new: true },
                );

                scraped++;
                this.logger.log(`✅ [${scraped}/${maxPages}] ${page.title}`);

                // Add discovered links to queue if not using sitemap (discovery mode)
                if (!useSitemap) {
                    for (const link of page.relatedLinks) {
                        if (!this.visited.has(link)) {
                            queue.push({ url: link.replace(BASE_URL, ''), category: inferCategory(link) });
                        }
                    }
                }

                // Rate limit
                await this.delay(200);
            } catch (error) {
                this.logger.error(`❌ Failed to scrape ${fullUrl}: ${error.message}`);
            }
        }

        this.logger.log(`✅ Scraping complete. Total: ${scraped} pages stored in MongoDB.`);
    }

    /**
     * Fetch sitemap and populate MongoDB with URL stubs
     */
    async importUrlsFromSitemap(): Promise<number> {
        this.logger.log('🗺️ Importing URLs from sitemap...');
        try {
            const response = await fetch(`${BASE_URL}/sitemap.xml`);
            if (!response.ok) throw new Error(`Sitemap fetch failed: ${response.status}`);

            const xml = await response.text();
            const locs = xml.match(/<loc>(https:\/\/docs\.n8n\.io\/[^<]+)<\/loc>/g) || [];

            let count = 0;
            for (const loc of locs) {
                const url = loc.replace('<loc>', '').replace('</loc>', '');

                // Skip non-doc pages
                if (url.includes('/release-notes/') || url.endsWith('.png') || url.endsWith('.jpg')) continue;

                await this.docModel.findOneAndUpdate(
                    { url },
                    {
                        url,
                        category: inferCategory(url),
                        scrapedAt: new Date(0), // Old date to prioritize
                    },
                    { upsert: true }
                );
                count++;
            }

            this.logger.log(`✅ Imported ${count} URLs from sitemap`);
            return count;
        } catch (error) {
            this.logger.error(`❌ Sitemap import failed: ${error.message}`);
            return 0;
        }
    }

    /**
     * Scrape a single documentation page
     */
    private async scrapePage(url: string, categoryHint?: string): Promise<Partial<N8nDoc> | null> {
        const response = await fetch(url, {
            headers: {
                'User-Agent': 'PromptChain-Bot/1.0 (documentation crawler)',
                'Accept': 'text/html',
            },
        });

        if (!response.ok) {
            throw new Error(`HTTP ${response.status}`);
        }

        const html = await response.text();
        const $ = cheerio.load(html);

        // Target the main content area (docs.n8n.io uses article/main tags)
        const mainContent = $('article, main, [role="main"], .md-content').first();

        if (!mainContent.length) {
            this.logger.warn(`No main content found at ${url}`);
            return null;
        }

        const title = $('h1').first().text().trim() || $('title').text().trim();
        if (!title) return null;

        // Extract markdown-like content
        const content = this.extractContent($, mainContent);

        // Extract code examples
        const codeExamples: string[] = [];
        mainContent.find('code, pre').each((_, el) => {
            const code = $(el).text().trim();
            if (code.length > 20 && codeExamples.length < 5) {
                codeExamples.push(code.substring(0, 500));
            }
        });

        // Collect internal links to crawl
        const relatedLinks: string[] = [];
        mainContent.find('a[href]').each((_, el) => {
            const href = $(el).attr('href') || '';
            if (href.startsWith('/') && !href.startsWith('//')) {
                const fullLink = `${BASE_URL}${href.split('#')[0]}`;
                if (!this.visited.has(fullLink) && fullLink.includes('n8n.io')) {
                    relatedLinks.push(fullLink);
                }
            }
        });

        const category = categoryHint || inferCategory(url);
        const nodeType = inferNodeType(url);

        const richText = [
            `Title: ${title}`,
            `URL: ${url}`,
            `Category: ${category}`,
            nodeType ? `Node Type: ${nodeType}` : '',
            content.substring(0, 2000),
        ].filter(Boolean).join('\n');

        return {
            url,
            title,
            category,
            content: content.substring(0, 10000),
            richText,
            nodeType: nodeType || undefined,
            codeExamples,
            relatedLinks: [...new Set(relatedLinks)].slice(0, 20),
            scrapedAt: new Date(),
            isEmbedded: false,
        };
    }

    /**
     * Extract readable text content from DOM element
     */
    private extractContent($: any, el: any): string {
        // Remove nav, scripts, footers
        el.find('nav, script, style, footer, .nav, .sidebar, button').remove();

        const lines: string[] = [];
        el.find('h1, h2, h3, h4, p, li, pre, code').each((_, node) => {
            const tag = (node as any).tagName;
            const text = $(node).text().trim();
            if (!text) return;
            if (tag === 'h1') lines.push(`# ${text}`);
            else if (tag === 'h2') lines.push(`## ${text}`);
            else if (tag === 'h3') lines.push(`### ${text}`);
            else if (tag === 'h4') lines.push(`#### ${text}`);
            else if (tag === 'pre' || tag === 'code') lines.push(`\`\`\`\n${text.substring(0, 400)}\n\`\`\``);
            else lines.push(text);
        });

        return lines.join('\n').replace(/\n{3,}/g, '\n\n').trim();
    }

    private delay(ms: number): Promise<void> {
        return new Promise(resolve => setTimeout(resolve, ms));
    }

    /**
     * Get scraping stats
     */
    async getStats(): Promise<{ total: number; embedded: number; byCategory: Record<string, number> }> {
        const total = await this.docModel.countDocuments();
        const embedded = await this.docModel.countDocuments({ isEmbedded: true });
        const byCategory = await this.docModel.aggregate([
            { $group: { _id: '$category', count: { $sum: 1 } } },
        ]);
        return {
            total,
            embedded,
            byCategory: Object.fromEntries(byCategory.map(c => [c._id, c.count])),
        };
    }
}
