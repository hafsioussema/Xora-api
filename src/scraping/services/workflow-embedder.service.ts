import { Injectable, Logger } from '@nestjs/common';
import { ConfigService } from '@nestjs/config';
import OpenAI from 'openai';
import { Pinecone } from '@pinecone-database/pinecone';
import { GoogleGenerativeAI } from '@google/generative-ai';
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

const WORKFLOW_NAMESPACE = 'workflows';

@Injectable()
export class WorkflowEmbedderService {
    private readonly logger = new Logger(WorkflowEmbedderService.name);
    private openai: OpenAI;
    private pinecone: Pinecone;
    private mixedbreadKey: string;
    private gemini: GoogleGenerativeAI;

    constructor(private configService: ConfigService) {
        const openAiKey = configService.get('OPENAI_API_KEY');
        this.mixedbreadKey = configService.get('MIXEDBREAD_API_KEY');
        const geminiKey = configService.get('GEMINI_API_KEY');
        const pineconeKey = configService.get('PINECONE_API_KEY');

        if (geminiKey) {
            this.gemini = new GoogleGenerativeAI(geminiKey);
            this.logger.log('✨ WorkflowEmbedder: Gemini provider loaded');
        }
        if (this.mixedbreadKey) {
            this.logger.log('✨ WorkflowEmbedder: Mixedbread provider loaded');
        }
        if (openAiKey) {
            this.openai = new OpenAI({ apiKey: openAiKey });
            this.logger.log('✨ WorkflowEmbedder: OpenAI provider loaded');
        }

        if (pineconeKey) {
            this.pinecone = new Pinecone({ apiKey: pineconeKey });
            this.logger.log(`📌 WorkflowEmbedder: Pinecone initialized (namespace="${WORKFLOW_NAMESPACE}")`);
        }
    }

    private getIndex() {
        if (!this.pinecone) return null;
        const indexName = this.configService.get('PINECONE_INDEX_NAME') || 'promptchain-workflows';
        return this.pinecone.index(indexName).namespace(WORKFLOW_NAMESPACE);
    }

    /**
     * Generate embedding using configured provider
     */
    private async generateEmbedding(text: string): Promise<number[]> {
        // 1. Try Mixedbread (Native 1024 dims)
        if (this.mixedbreadKey) {
            try {
                const response = await fetch('https://api.mixedbread.ai/v1/embeddings', {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json',
                        'Authorization': `Bearer ${this.mixedbreadKey}`
                    },
                    body: JSON.stringify({
                        model: 'mixedbread-ai/mxbai-embed-large-v1',
                        input: text,
                        normalized: true,
                        encoding_format: 'float'
                    })
                });

                if (response.ok) {
                    const data = await response.json();
                    this.logger.log('🍞 Mixedbread embedding successful');
                    return data.data[0].embedding;
                }
            } catch (error) {
                this.logger.error(`Mixedbread embedding failed: ${error.message}`);
                // Fallback
            }
        }

        // 2. Try OpenAI (Supports explicit 1024 dims)
        if (this.openai) {
            try {
                const response = await this.openai.embeddings.create({
                    model: 'text-embedding-3-small',
                    input: text,
                    dimensions: 1024
                });
                this.logger.log('🤖 OpenAI embedding successful (1024 dims)');
                return response.data[0].embedding;
            } catch (error) {
                this.logger.error(`OpenAI embedding failed: ${error.message}`);
                // Fallback
            }
        }

        // 3. Try Gemini (Fallback, with slice to 1024)
        if (this.gemini) {
            try {
                const model = this.gemini.getGenerativeModel({ model: "gemini-embedding-001" });
                const result = await model.embedContent(text);
                let values = result.embedding.values;
                if (values && values.length > 0) {
                    if (values.length > 1024) {
                        values = values.slice(0, 1024);
                    }
                    this.logger.log(`✨ Gemini embedding successful (${values.length} dims)`);
                    return values;
                }
            } catch (error) {
                this.logger.error(`Gemini embedding failed: ${error.message}`);
            }
        }

        throw new Error('No embedding provider available or all failed');
    }

    /**
     * Embed single workflow and upsert to Pinecone
     */
    async embedWorkflow(workflow: CleanedWorkflow): Promise<void> {
        if (!this.getIndex()) {
            throw new Error('Pinecone index is not configured');
        }

        try {
            // Create embedding
            const vector = await this.generateEmbedding(workflow.richDescription);

            // Prepare metadata
            const metadata = {
                source: workflow.source || '',
                url: workflow.url || '',
                title: (workflow.title || '').substring(0, 200),
                description: (workflow.description || '').substring(0, 500),
                category: workflow.category || '',
                integrations: (workflow.integrations || []).slice(0, 10),
                platforms: workflow.platforms || [],
                features: (workflow.features || []).slice(0, 10),
                nodeCount: workflow.nodeCount || 0,
                scrapedAt: workflow.scrapedAt ? workflow.scrapedAt.toISOString() : new Date().toISOString()
            };

            // Upsert to Pinecone
            await this.getIndex().upsert({
                records: [{
                    id: workflow.id,
                    values: vector,
                    metadata: metadata
                }]
            });

            this.logger.log(`✅ Embedded: ${workflow.title}`);
        } catch (error) {
            this.logger.error(`❌ Failed to embed ${workflow.id}: ${error.message}`);
            throw error;
        }
    }

    /**
     * Batch embed workflows
     */
    async embedWorkflowsBatch(workflows: CleanedWorkflow[], batchSize: number = 20): Promise<void> {
        for (let i = 0; i < workflows.length; i += batchSize) {
            const batch = workflows.slice(i, i + batchSize);
            this.logger.log(`Processing batch ${Math.floor(i / batchSize) + 1}/${Math.ceil(workflows.length / batchSize)}`);

            await Promise.all(
                batch.map(workflow =>
                    this.embedWorkflow(workflow).catch(error => {
                        this.logger.error(`Failed to embed ${workflow.id}: ${error.message}`);
                    })
                )
            );

            if (i + batchSize < workflows.length) {
                await this.delay(500); // Small delay
            }
        }
    }

    /**
     * Search similar workflows
     */
    async searchSimilarWorkflows(
        query: string,
        topK: number = 5,
        filters?: any
    ): Promise<SimilarWorkflow[]> {
        if (!this.getIndex()) {
            throw new Error('Pinecone index is not configured');
        }

        try {
            const vector = await this.generateEmbedding(query);

            const results = await this.getIndex().query({
                vector,
                topK,
                includeMetadata: true,
                filter: filters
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
        if (!this.getIndex()) return;
        try {
            await this.getIndex().deleteOne({ id: workflowId });
            this.logger.log(`Deleted workflow ${workflowId} from vector DB`);
        } catch (error) {
            this.logger.error(`Fail to delete workflow ${workflowId}: ${error.message}`);
        }
    }

    /**
     * Get workflow count in vector DB
     */
    async getWorkflowCount(): Promise<number> {
        if (!this.getIndex()) return 0;
        try {
            const stats = await this.getIndex().describeIndexStats();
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
