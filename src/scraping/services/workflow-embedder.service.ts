import { Injectable, Logger } from '@nestjs/common';
import { ConfigService } from '@nestjs/config';
import OpenAI from 'openai';
import { Pinecone } from '@pinecone-database/pinecone';
import { CleanedWorkflow } from './workflow-cleaner.service';

export interface SimilarWorkflow {
    id: string;
    score: number;
    title: string;
    description: string;
    category: string;
    integrations: string[];
    platforms: string[];
    url: string;
}

@Injectable()
export class WorkflowEmbedderService {
    private readonly logger = new Logger(WorkflowEmbedderService.name);
    private openai: OpenAI;
    private pinecone: Pinecone;
    private index: any;

    constructor(private configService: ConfigService) {
        const openAiKey = configService.get('OPENAI_API_KEY');
        const pineconeKey = configService.get('PINECONE_API_KEY');

        if (openAiKey) {
            this.openai = new OpenAI({ apiKey: openAiKey });
        } else {
            this.logger.warn('OPENAI_API_KEY is not configured. Embeddings will not work.');
        }

        if (pineconeKey) {
            this.pinecone = new Pinecone({ apiKey: pineconeKey });
            const indexName = configService.get('PINECONE_INDEX_NAME') || 'n8n-workflows';
            this.index = this.pinecone.index(indexName);
        } else {
            this.logger.warn('PINECONE_API_KEY is not configured. Vector search will not work.');
        }
    }

    /**
     * Embed single workflow and upsert to Pinecone
     */
    async embedWorkflow(workflow: CleanedWorkflow): Promise<void> {
        if (!this.openai || !this.index) {
            throw new Error('Embedder is not configured properly');
        }

        try {
            // Create embedding
            const embedding = await this.openai.embeddings.create({
                model: 'text-embedding-3-small',
                input: workflow.richDescription,
                dimensions: 1536
            });

            // Prepare metadata (Pinecone has size limits)
            const metadata = {
                source: workflow.source || '',
                url: workflow.url || '',
                title: (workflow.title || '').substring(0, 200), // Limit length
                description: (workflow.description || '').substring(0, 500),
                category: workflow.category || '',
                integrations: (workflow.integrations || []).slice(0, 10), // Max 10
                platforms: workflow.platforms || [],
                features: (workflow.features || []).slice(0, 10),
                nodeCount: workflow.nodeCount || 0,
                scrapedAt: workflow.scrapedAt ? workflow.scrapedAt.toISOString() : new Date().toISOString()
            };

            // Upsert to Pinecone
            await this.index.upsert([{
                id: workflow.id,
                values: embedding.data[0].embedding,
                metadata: metadata
            }]);

            this.logger.log(`✅ Embedded: ${workflow.title}`);
        } catch (error) {
            this.logger.error(`❌ Failed to embed ${workflow.id}: ${error.message}`);
            throw error;
        }
    }

    /**
     * Batch embed workflows (handles rate limiting)
     */
    async embedWorkflowsBatch(workflows: CleanedWorkflow[], batchSize: number = 100): Promise<void> {
        for (let i = 0; i < workflows.length; i += batchSize) {
            const batch = workflows.slice(i, i + batchSize);

            this.logger.log(`Processing batch ${Math.floor(i / batchSize) + 1}/${Math.ceil(workflows.length / batchSize)}`);

            // Process batch in parallel
            await Promise.all(
                batch.map(workflow =>
                    this.embedWorkflow(workflow).catch(error => {
                        this.logger.error(`Failed to embed ${workflow.id}: ${error.message}`);
                    })
                )
            );

            // Rate limit delay (OpenAI: 3000 RPM, Pinecone: no strict limit)
            if (i + batchSize < workflows.length) {
                await this.delay(1000);
            }
        }
    }

    /**
     * Search similar workflows by semantic similarity
     */
    async searchSimilarWorkflows(
        query: string,
        topK: number = 5,
        filters?: any
    ): Promise<SimilarWorkflow[]> {
        if (!this.openai || !this.index) {
            throw new Error('Embedder is not configured properly');
        }

        try {
            // Embed query
            const queryEmbedding = await this.openai.embeddings.create({
                model: 'text-embedding-3-small',
                input: query,
                dimensions: 1536
            });

            // Search Pinecone
            const results = await this.index.query({
                vector: queryEmbedding.data[0].embedding,
                topK,
                includeMetadata: true,
                filter: filters // e.g., { category: 'AI Assistant' }
            });

            return results.matches.map(match => {
                const meta = match.metadata || {};
                return {
                    id: match.id,
                    score: match.score || 0,
                    title: String(meta.title || ''),
                    description: String(meta.description || ''),
                    category: String(meta.category || ''),
                    integrations: Array.isArray(meta.integrations) ? meta.integrations.map(String) : [],
                    platforms: Array.isArray(meta.platforms) ? meta.platforms.map(String) : [],
                    url: String(meta.url || '')
                };
            });
        } catch (error) {
            this.logger.error(`Search failed: ${error.message}`);
            return [];
        }
    }

    /**
     * Delete workflow from vector DB
     */
    async deleteWorkflow(workflowId: string): Promise<void> {
        if (!this.index) return;
        try {
            await this.index.deleteOne(workflowId);
            this.logger.log(`Deleted workflow ${workflowId} from vector DB`);
        } catch (error) {
            this.logger.error(`Fail to delete workflow ${workflowId}: ${error.message}`);
        }
    }

    /**
     * Get workflow count in vector DB
     */
    async getWorkflowCount(): Promise<number> {
        if (!this.index) return 0;
        try {
            const stats = await this.index.describeIndexStats();
            return stats.totalRecordCount || 0;
        } catch (error) {
            this.logger.error(`Fail to get workflow count: ${error.message}`);
            return 0;
        }
    }

    private delay(ms: number): Promise<void> {
        return new Promise(resolve => setTimeout(resolve, ms));
    }
}
