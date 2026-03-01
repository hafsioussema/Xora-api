import { Injectable, Logger } from '@nestjs/common';
import puppeteer, { Browser, Page } from 'puppeteer';
import * as cheerio from 'cheerio';
import { WorkflowData } from './workflow-cleaner.service';

@Injectable()
export class N8nScraperService {
    private readonly logger = new Logger(N8nScraperService.name);

    /**
     * Scrape n8n.io/workflows
     * @param maxPages Number of pages to scrape (default: 50)
     */
    async scrapeN8nWorkflows(maxPages: number = 50): Promise<WorkflowData[]> {
        this.logger.log(`Starting to scrape n8n.io workflows for up to ${maxPages} pages...`);
        const browser = await puppeteer.launch({ headless: true });
        const workflows: WorkflowData[] = [];

        try {
            const page = await browser.newPage();

            for (let i = 1; i <= maxPages; i++) {
                this.logger.log(`Scraping n8n.io page ${i}/${maxPages}`);
                const url = `https://n8n.io/workflows/?page=${i}`;
                await page.goto(url, { waitUntil: 'networkidle2', timeout: 60000 }).catch(e => {
                    this.logger.warn(`Timeout or error on n8n.io page ${i}: ${e.message}`);
                });

                const links = await page.evaluate(() => {
                    const cards = Array.from(document.querySelectorAll('a[href^="/workflows/"]'));
                    return cards.map(c => c.getAttribute('href')).filter(href => href && href.length > 15 && !href.includes('/categories/'));
                });

                if (!links || links.length === 0) {
                    this.logger.warn(`No workflow links found on n8n.io page ${i}, stopping pagination.`);
                    break; // Stop if no more workflows
                }

                // Ensure unique URLs
                const uniqueLinks = Array.from(new Set(links));

                for (const [index, link] of uniqueLinks.entries()) {
                    const fullUrl = `https://n8n.io${link}`;
                    this.logger.debug(`Scraping workflow ${index + 1}/${uniqueLinks.length} on page ${i}: ${fullUrl}`);

                    const data = await this.scrapeWorkflowDetails(browser, fullUrl, 'n8n.io');
                    if (data) {
                        workflows.push(data);
                    }
                    await this.delay(1000); // 1s delay
                }

                if (workflows.length > 0 && workflows.length % 10 === 0) {
                    this.logger.log(`Progress: Scraped ${workflows.length} workflows so far.`);
                }

                await this.delay(2000); // 2s delay between pages
            }
        } catch (error) {
            this.logger.error(`Error scraping n8n.io: ${error.message}`);
        } finally {
            await browser.close();
        }

        return workflows;
    }

    /**
     * Scrape n8nworkflows.xyz/workflows
     * @param maxPages Number of pages to scrape (default: 50)
     */
    async scrapeN8nWorkflowsXYZ(maxPages: number = 50): Promise<WorkflowData[]> {
        this.logger.log(`Starting to scrape n8nworkflows.xyz for up to ${maxPages} pages...`);
        const browser = await puppeteer.launch({ headless: true });
        const workflows: WorkflowData[] = [];

        try {
            const page = await browser.newPage();

            for (let i = 1; i <= maxPages; i++) {
                this.logger.log(`Scraping n8nworkflows.xyz page ${i}/${maxPages}`);
                const url = i === 1 ? `https://n8nworkflows.xyz/workflows` : `https://n8nworkflows.xyz/workflows?page=${i}`;
                await page.goto(url, { waitUntil: 'networkidle2', timeout: 60000 }).catch(e => {
                    this.logger.warn(`Timeout or error on xyz page ${i}: ${e.message}`);
                });

                const links = await page.evaluate(() => {
                    const cards = Array.from(document.querySelectorAll('a[href^="/workflows/"]'));
                    return cards.map(c => c.getAttribute('href')).filter(href => href && href.length > 15 && !href.includes('/categories/'));
                });

                if (!links || links.length === 0) {
                    this.logger.warn(`No workflow links found on xyz page ${i}, stopping pagination.`);
                    break;
                }

                const uniqueLinks = Array.from(new Set(links));

                for (const [index, link] of uniqueLinks.entries()) {
                    const fullUrl = `https://n8nworkflows.xyz${link}`;
                    this.logger.debug(`Scraping workflow ${index + 1}/${uniqueLinks.length} on page ${i}: ${fullUrl}`);

                    const data = await this.scrapeWorkflowDetails(browser, fullUrl, 'n8nworkflows.xyz');
                    if (data) {
                        workflows.push(data);
                    }
                    await this.delay(1000); // 1s delay
                }

                await this.delay(2000); // 2s delay between pages
            }
        } catch (error) {
            this.logger.error(`Error scraping n8nworkflows.xyz: ${error.message}`);
        } finally {
            await browser.close();
        }

        return workflows;
    }

    /**
     * Scrape individual workflow page
     */
    private async scrapeWorkflowDetails(browser: Browser, url: string, source: string): Promise<WorkflowData | null> {
        const page = await browser.newPage();
        try {
            await page.goto(url, { waitUntil: 'networkidle2', timeout: 30000 });

            const title = await page.$eval('h1', el => el.textContent?.trim()).catch(() => 'Untitled Workflow');
            const description = await page.$eval('meta[name="description"]', el => el.getAttribute('content')).catch(() => '');

            // Extract workflow JSON using different methods
            const workflowJson = await this.extractWorkflowJSON(page, url);

            if (!workflowJson || !workflowJson.nodes) {
                this.logger.debug(`Could not extract valid JSON from ${url}`);
                return null;
            }

            return {
                source,
                url,
                title,
                description,
                tags: [], // Could try to extract tags if available on the UI
                useCase: '', // Could be extracted if structured data exists
                workflowJson,
                scrapedAt: new Date(),
            };
        } catch (error) {
            this.logger.error(`Failed to scrape details for ${url}: ${error.message}`);
            return null;
        } finally {
            await page.close();
        }
    }

    /**
     * Extract workflow JSON from page
     */
    private async extractWorkflowJSON(page: Page, url: string): Promise<any | null> {
        try {
            // Method 1: Script tags
            const workflowData = await page.evaluate(() => {
                const scripts = Array.from(document.querySelectorAll('script'));
                for (const script of scripts) {
                    const text = script.textContent || '';
                    if (text.includes('"nodes"') && text.includes('"connections"')) {
                        const match = text.match(/\{[\s\S]*"nodes"[\s\S]*"connections"[\s\S]*\}/);
                        if (match) return match[0];
                    }
                }
                return null;
            });

            if (workflowData) return JSON.parse(workflowData);

            // Method 2: API endpoint for n8n.io
            if (url.includes('n8n.io')) {
                const workflowIdMatch = url.match(/\/workflows\/(\d+)/);
                if (workflowIdMatch && workflowIdMatch[1]) {
                    const workflowId = workflowIdMatch[1];
                    const apiUrl = `https://api.n8n.io/api/workflows/${workflowId}`;

                    let apiPage;
                    try {
                        apiPage = await page.browser().newPage();
                        const response = await apiPage.goto(apiUrl, { waitUntil: 'networkidle0', timeout: 5000 });
                        if (response && response.ok()) {
                            const jsonText = await apiPage.evaluate(() => {
                                // If wrapped in <pre>, get the inner text. Otherwise, whole body.
                                const pre = document.querySelector('pre');
                                if (pre) return pre.innerText;
                                return document.body.innerText;
                            });

                            if (jsonText && typeof jsonText === 'string' && jsonText.trim().startsWith('{')) {
                                const parsed = JSON.parse(jsonText.trim());
                                // Support new n8n api structure
                                if (parsed && parsed.data && parsed.data.attributes && parsed.data.attributes.workflow) {
                                    return parsed.data.attributes.workflow;
                                }
                                // Support old structure
                                if (parsed && (parsed.nodes || parsed.workflow?.nodes)) {
                                    return parsed.workflow || parsed;
                                }
                            }
                        }
                    } catch (e) {
                        this.logger.debug(`API page error: ${e.message}`);
                    } finally {
                        if (apiPage) await apiPage.close().catch(() => { });
                    }
                }
            }

            // Method 3: Download button + Clipboard (experimental, might not always work headlessly)
            const downloadBtn = await page.$('button[aria-label*="download"], button[title*="Copy"]');
            if (downloadBtn) {
                await downloadBtn.click();
                const clipboard = await page.evaluate(async () => {
                    try {
                        return await navigator.clipboard.readText();
                    } catch {
                        return null;
                    }
                });
                if (clipboard && clipboard.trim().startsWith('{')) {
                    return JSON.parse(clipboard);
                }
            }

            return null;
        } catch (error) {
            this.logger.debug(`Error extracting JSON from ${url}: ${error.message}`);
            return null;
        }
    }

    /**
     * Delay helper to avoid rate limiting
     */
    private delay(ms: number): Promise<void> {
        return new Promise(resolve => setTimeout(resolve, ms));
    }
}
