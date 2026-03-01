import { Injectable, Logger } from '@nestjs/common';
import { ConfigService } from '@nestjs/config';
import { InjectModel } from '@nestjs/mongoose';
import { Model } from 'mongoose';
import { GoogleGenerativeAI } from '@google/generative-ai';
import { Pinecone } from '@pinecone-database/pinecone';
import OpenAI from 'openai';
import { N8nDoc } from '../schemas/n8n-doc.schema';

const DOC_NAMESPACE = 'documentation';

/**
 * Service for embedding n8n documentation pages into Pinecone
 * Uses a dedicated 'documentation' namespace, separate from 'workflows'
 */
@Injectable()
export class DocEmbedderService {
    private readonly logger = new Logger(DocEmbedderService.name);
    private pinecone: Pinecone;
    private index: any;
    private gemini: GoogleGenerativeAI;
    private openai: OpenAI;
    private mixedbreadKey: string;

    constructor(
        private configService: ConfigService,
        @InjectModel(N8nDoc.name) private docModel: Model<N8nDoc>,
    ) {
        const geminiKey = configService.get('GEMINI_API_KEY');
        const openaiKey = configService.get('OPENAI_API_KEY');
        this.mixedbreadKey = configService.get('MIXEDBREAD_API_KEY');
        const pineconeKey = configService.get('PINECONE_API_KEY');

        if (openaiKey) {
            this.openai = new OpenAI({ apiKey: openaiKey });
            this.logger.log('✨ DocEmbedder: OpenAI provider loaded');
        }
        if (geminiKey) {
            this.gemini = new GoogleGenerativeAI(geminiKey);
            this.logger.log('✨ DocEmbedder: Gemini provider loaded');
        }
        if (this.mixedbreadKey) {
            this.logger.log('✨ DocEmbedder: Mixedbread provider configuration detected');
        }

        if (pineconeKey) {
            this.pinecone = new Pinecone({ apiKey: pineconeKey });
            this.logger.log(`📌 DocEmbedder: Pinecone initialized (namespace="${DOC_NAMESPACE}")`);
        }
    }

    private getIndex() {
        if (!this.pinecone) return null;
        const indexName = this.configService.get('PINECONE_INDEX_NAME') || 'promptchain-workflows';
        return this.pinecone.index(indexName).namespace(DOC_NAMESPACE);
    }

    /**
     * Embed all unembedded documentation pages in Pinecone
     */
    async embedPendingDocs(batchSize = 20): Promise<void> {
        const pending = await this.docModel.find({
            isEmbedded: false,
            content: { $exists: true, $ne: '' }
        }).limit(500);
        this.logger.log(`📚 Embedding ${pending.length} documentation pages...`);

        for (let i = 0; i < pending.length; i += batchSize) {
            const batch = pending.slice(i, i + batchSize);
            this.logger.log(`Batch ${Math.floor(i / batchSize) + 1}/${Math.ceil(pending.length / batchSize)}`);

            await Promise.all(
                batch.map(doc => this.embedDoc(doc).catch(err =>
                    this.logger.error(`Failed to embed ${doc.url}: ${err.message}`)
                ))
            );

            if (i + batchSize < pending.length) {
                await this.delay(500);
            }
        }

        this.logger.log('✅ Documentation embedding complete');
    }

    /**
     * Embed a single documentation page
     */
    private async embedDoc(doc: N8nDoc): Promise<void> {
        if (!this.pinecone) throw new Error('Pinecone not configured');

        this.logger.debug(`Embedding doc: ${doc.url}`);
        const vector = await this.generateEmbedding(doc.richText || doc.content);

        if (!vector || vector.length === 0) {
            throw new Error('Generated vector is empty or undefined');
        }

        const recordId = Buffer.from(doc.url).toString('base64').substring(0, 512)
            .replace(/\+/g, '-')
            .replace(/\//g, '_')
            .replace(/=/g, ''); // Compact base64 safely

        this.logger.debug(`Upserting to Pinecone: id=${recordId}, vectorDim=${vector.length}`);

        const record = {
            id: recordId,
            values: vector,
            metadata: {
                url: String(doc.url || ''),
                title: String(doc.title || '').substring(0, 200),
                category: String(doc.category || 'concept'),
                nodeType: String(doc.nodeType || ''),
                content: String(doc.content || '').substring(0, 500),
            },
        };

        this.logger.debug(`Record payload (no values): ${JSON.stringify({ ...record, values: undefined })}`);

        try {
            await this.getIndex().upsert({ records: [record] });
            this.logger.log(`✅ Successfully embedded doc: ${doc.url}`);
        } catch (error) {
            this.logger.error(`Pinecone upsert failed for ${doc.url}: ${error.message}`);
            if (error.message.includes('dimension')) {
                this.logger.error(`Vector dimension mismatch! Gemini returned ${vector.length}. Check index settings.`);
            }
            throw error;
        }

        await this.docModel.findOneAndUpdate(
            { url: doc.url },
            { isEmbedded: true, embeddedAt: new Date() },
        );
    }

    /**
     * Search for relevant documentation pages
     * @param query - The search query
     * @param topK - Number of results to return
     * @param nodeTypes - Optional filter by node types
     */
    async searchDocs(
        query: string,
        topK = 3,
        nodeTypes?: string[],
    ): Promise<Array<{ title: string; url: string; category: string; nodeType: string; content: string; score: number }>> {
        if (!this.pinecone) return [];

        const index = this.getIndex();
        if (!index) return [];

        try {
            const vector = await this.generateEmbedding(query);
            const filter = nodeTypes?.length
                ? { nodeType: { $in: nodeTypes } }
                : undefined;

            const results = await index.query({ vector, topK, includeMetadata: true, filter });

            return results.matches.map((m: any) => ({
                title: String(m.metadata?.title || ''),
                url: String(m.metadata?.url || ''),
                category: String(m.metadata?.category || ''),
                nodeType: String(m.metadata?.nodeType || ''),
                content: String(m.metadata?.content || ''),
                score: m.score || 0,
            }));
        } catch (error) {
            this.logger.error(`Doc search failed: ${error.message}`);
            return [];
        }
    }

    /**
     * MongoDB text-search fallback for documentation
     */
    async searchDocsFallback(query: string, topK = 3): Promise<Array<{ title: string; url: string; content: string; nodeType: string }>> {
        try {
            const docs = await this.docModel.find(
                { $text: { $search: query } },
                { score: { $meta: 'textScore' } }
            ).sort({ score: { $meta: 'textScore' } }).limit(topK);

            return docs.map(d => ({
                title: d.title,
                url: d.url,
                content: (d.content || '').substring(0, 500),
                nodeType: d.nodeType || '',
            }));
        } catch (error) {
            this.logger.error(`Doc fallback search failed: ${error.message}`);
            return [];
        }
    }

    /**
     * Generate embedding using configured provider
     */
    private async generateEmbedding(text: string): Promise<number[]> {
        // Try OpenAI first (supports explicit 1024 dims)
        if (this.openai) {
            try {
                const response = await this.openai.embeddings.create({
                    model: 'text-embedding-3-small',
                    input: text,
                    dimensions: 1024,
                });
                this.logger.log('🤖 OpenAI embedding successful (1024 dims)');
                return response.data[0].embedding;
            } catch (error) {
                this.logger.error(`OpenAI embedding failed: ${error.message}`);
                // Fallback to others if OpenAI fails
            }
        }

        if (this.gemini) {
            try {
                // gemini-embedding-001 returns 3072 dims on this account
                const model = this.gemini.getGenerativeModel({ model: 'gemini-embedding-001' });
                const result = await model.embedContent(text);
                let values = result.embedding.values;
                if (values && values.length > 0) {
                    // Safety slice to match Pinecone 1024 index
                    if (values.length > 1024) {
                        values = values.slice(0, 1024);
                    }
                    this.logger.log(`✨ Gemini embedding successful (${values.length} dims)`);
                    return values;
                }
                throw new Error('Gemini returned empty embedding');
            } catch (error) {
                this.logger.error(`Gemini embedding failed: ${error.message}`);
            }
        }

        if (this.mixedbreadKey) {
            try {
                const response = await fetch('https://api.mixedbread.ai/v1/embeddings', {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json',
                        'Authorization': `Bearer ${this.mixedbreadKey}`,
                    },
                    body: JSON.stringify({
                        model: 'mixedbread-ai/mxbai-embed-large-v1',
                        input: text,
                        normalized: true,
                        encoding_format: 'float',
                    }),
                });
                if (!response.ok) throw new Error(`Mixedbread ${response.status}`);
                const data = await response.json();
                this.logger.log('🍞 Mixedbread embedding successful');
                return data.data[0].embedding;
            } catch (error) {
                this.logger.error(`Mixedbread embedding failed: ${error.message}`);
                throw error;
            }
        }

        throw new Error('No embedding provider available');
    }

    private delay(ms: number): Promise<void> {
        return new Promise(resolve => setTimeout(resolve, ms));
    }
}
