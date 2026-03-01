import { Injectable, Logger } from '@nestjs/common';
import * as crypto from 'crypto';

export interface WorkflowData {
    source: string;
    url: string;
    title: string;
    description: string;
    tags: string[];
    useCase: string;
    workflowJson: any;
    scrapedAt: Date;
}

export interface CleanedWorkflow {
    id: string;
    source: string;
    url: string;
    title: string;
    description: string;
    richDescription: string;
    category: string;
    integrations: string[];
    platforms: string[];
    features: string[];
    tags: string[];
    nodeCount: number;
    workflowJson: any;
    scrapedAt: Date;
}

@Injectable()
export class WorkflowCleanerService {
    private readonly logger = new Logger(WorkflowCleanerService.name);

    /**
     * Clean and normalize scraped workflow
     */
    cleanWorkflow(workflow: WorkflowData): CleanedWorkflow | null {
        try {
            if (!workflow.workflowJson || !workflow.workflowJson.nodes) {
                this.logger.warn(`Invalid workflow JSON from ${workflow.url}`);
                return null;
            }

            const nodes = workflow.workflowJson.nodes || [];
            const nodeCount = nodes.length;

            const integrations = this.extractIntegrations(nodes);
            const platforms = this.extractPlatforms(nodes);
            const category = this.categorizeWorkflow(workflow, integrations, platforms);
            const features = this.extractFeatures(nodes);

            const cleanedData: CleanedWorkflow = {
                id: this.generateId(workflow.url),
                source: workflow.source,
                url: workflow.url,
                title: workflow.title || 'Untitled Workflow',
                description: workflow.description || '',
                richDescription: '',
                category,
                integrations,
                platforms,
                features,
                tags: workflow.tags || [],
                nodeCount,
                workflowJson: workflow.workflowJson,
                scrapedAt: workflow.scrapedAt,
            };

            cleanedData.richDescription = this.createRichDescription(cleanedData);

            return cleanedData;
        } catch (error) {
            this.logger.error(`Error cleaning workflow ${workflow.url}: ${error.message}`);
            return null;
        }
    }

    /**
     * Extract integrations from nodes
     */
    private extractIntegrations(nodes: any[]): string[] {
        const integrationMap: Record<string, string> = {
            'google': 'Google Sheets',
            'calendar': 'Google Calendar',
            'gmail': 'Gmail',
            'telegram': 'Telegram',
            'discord': 'Discord',
            'slack': 'Slack',
            'notion': 'Notion',
            'airtable': 'Airtable',
            'hubspot': 'HubSpot',
            'salesforce': 'Salesforce',
            'stripe': 'Stripe',
            'shopify': 'Shopify',
            'wordpress': 'WordPress',
            'mailchimp': 'Mailchimp',
            'sendgrid': 'SendGrid',
            'twilio': 'Twilio'
        };

        const integrations = new Set<string>();
        for (const node of nodes) {
            const type = (node.type || '').toLowerCase();
            for (const [key, value] of Object.entries(integrationMap)) {
                if (type.includes(key)) integrations.add(value);
            }
        }
        return Array.from(integrations);
    }

    /**
     * Extract platforms (telegram, whatsapp, discord, slack)
     */
    private extractPlatforms(nodes: any[]): string[] {
        const platformMap: Record<string, string> = {
            'telegram': 'Telegram',
            'whatsapp': 'WhatsApp',
            'discord': 'Discord',
            'slack': 'Slack',
            'twilio': 'WhatsApp' // Assuming twilio implies whatsapp based on context
        };

        const platforms = new Set<string>();
        for (const node of nodes) {
            const type = (node.type || '').toLowerCase();
            for (const [key, value] of Object.entries(platformMap)) {
                if (type.includes(key)) platforms.add(value);
            }
        }
        return Array.from(platforms);
    }

    /**
     * Categorize workflow based on content
     */
    private categorizeWorkflow(workflow: WorkflowData, integrations: string[], platforms: string[]): string {
        const text = `${workflow.title} ${workflow.description} ${workflow.useCase}`.toLowerCase();

        if (text.match(/lead|form|collect|capture|contact/)) return 'Lead Generation';
        if (text.match(/support|faq|help|ticket|customer service/)) return 'Support';
        if (text.match(/calendar|booking|appointment|schedule|reservation/)) return 'Booking';
        if (text.match(/ai|assistant|chat|gpt|llm|openai|anthropic/)) return 'AI Assistant';
        if (text.match(/notification|alert|reminder|email/)) return 'Notifications';
        if (text.match(/analytics|report|dashboard|metrics/)) return 'Analytics';
        if (text.match(/sync|integration|migrate|import|export/)) return 'Data Sync';

        return 'Other';
    }

    /**
     * Extract features (Conditional Logic, Custom Code, HTTP Requests, Scheduling, Webhooks, AI/LLM)
     */
    private extractFeatures(nodes: any[]): string[] {
        const featureMap: Record<string, string> = {
            'if': 'Conditional Logic',
            'switch': 'Conditional Logic',
            'code': 'Custom Code',
            'httprequest': 'HTTP Requests',
            'schedule': 'Scheduling',
            'cron': 'Scheduling',
            'webhook': 'Webhooks',
            'openai': 'AI/LLM',
            'anthropic': 'AI/LLM',
            'groq': 'AI/LLM',
            'langchain': 'AI/LLM'
        };

        const features = new Set<string>();
        for (const node of nodes) {
            const type = (node.type || '').toLowerCase();
            for (const [key, value] of Object.entries(featureMap)) {
                if (type.includes(key)) features.add(value);
            }
        }
        return Array.from(features);
    }

    /**
     * Create rich description for embedding
     */
    private createRichDescription(data: CleanedWorkflow): string {
        return `
Workflow: ${data.title}

Description: ${data.description}

Category: ${data.category}

Use Case: ${data.tags?.join(', ') || 'automation tasks'}

Integrations: ${data.integrations.join(', ')}

Supported Platforms: ${data.platforms.join(', ')}

Key Features: ${data.features.join(', ')}

Number of nodes: ${data.nodeCount}
    `.trim();
    }

    /**
     * Generate unique ID from URL
     */
    private generateId(url: string): string {
        return crypto.createHash('md5').update(url).digest('hex');
    }
}
