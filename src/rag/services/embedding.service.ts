import { Injectable, Logger } from '@nestjs/common';
import { ConfigService } from '@nestjs/config';
import { GoogleGenerativeAI } from '@google/generative-ai';
import { Pinecone } from '@pinecone-database/pinecone';

/**
 * Service for generating embeddings using Google Gemini
 * and storing/searching vectors in Pinecone.
 */
@Injectable()
export class EmbeddingService {
    private readonly logger = new Logger(EmbeddingService.name);
    private gemini: GoogleGenerativeAI;
    private pinecone: Pinecone;
    private index: any;

    constructor(private configService: ConfigService) {
        const geminiKey = configService.get<string>('GEMINI_API_KEY');
        if (!geminiKey) {
            this.logger.warn('GEMINI_API_KEY not set — embedding service will not function');
        } else {
            this.gemini = new GoogleGenerativeAI(geminiKey);
            this.logger.log('✨ Gemini embedding provider loaded');
        }

        const pineconeKey = configService.get<string>('PINECONE_API_KEY');
        if (!pineconeKey) {
            this.logger.warn('PINECONE_API_KEY not set — Pinecone will not function');
        } else {
            this.pinecone = new Pinecone({ apiKey: pineconeKey });
            const indexName = configService.get<string>('PINECONE_INDEX') ||
                configService.get<string>('PINECONE_INDEX_NAME') ||
                'knowledge-bases';
            this.index = this.pinecone.index(indexName);
            this.logger.log(`📌 Pinecone initialized (index="${indexName}")`);
        }
    }

    /**
     * Generate embedding for a single text using Gemini
     * @param text - The text to embed
     * @returns The embedding vector
     */
    private async generateEmbedding(text: string): Promise<number[]> {
        if (!this.gemini) {
            throw new Error('Gemini not configured — GEMINI_API_KEY missing');
        }

        try {
            const model = this.gemini.getGenerativeModel({ model: 'gemini-embedding-001' });
            const result = await model.embedContent(text);
            const values = result.embedding.values;

            if (!values || values.length === 0) {
                throw new Error('Gemini returned empty embedding');
            }

            return values;
        } catch (error) {
            this.logger.error(`Gemini embedding failed: ${error.message}`);
            throw error;
        }
    }

    /**
     * Embed chunks and store in Pinecone
     * @param chunks - Array of text chunks with metadata
     * @param namespace - Pinecone namespace to store vectors in
     */
    async embedAndStore(
        chunks: Array<{ text: string; metadata: any }>,
        namespace: string
    ): Promise<void> {
        if (!this.index) {
            throw new Error('Pinecone not configured');
        }

        const batchSize = 50; // Gemini may have different rate limits

        for (let i = 0; i < chunks.length; i += batchSize) {
            const batch = chunks.slice(i, i + batchSize);

            // Embed each chunk individually (Gemini embedContent is single-input)
            const vectors = await Promise.all(
                batch.map(async (chunk, idx) => {
                    const embedding = await this.generateEmbedding(chunk.text);
                    return {
                        id: `${namespace}_chunk_${i + idx}`,
                        values: embedding,
                        metadata: {
                            text: chunk.text,
                            ...chunk.metadata
                        }
                    };
                })
            );

            // Upsert to Pinecone with namespace
            try {
                this.logger.log(`Attempting to upsert ${vectors.length} vectors to namespace ${namespace}. Checking first vector dimensions: ${vectors[0]?.values?.length}`);

                // Ensure vectors array has items and is formatted correctly for Pinecone
                const validVectors = vectors.filter(v => v && v.id && v.values && v.values.length > 0);

                if (validVectors.length === 0) {
                    this.logger.warn(`No valid vectors to upsert in batch ${Math.floor(i / batchSize) + 1}. Skipping upsert.`);
                    continue;
                }

                await this.index.namespace(namespace).upsert({ records: validVectors });
                this.logger.log(
                    `✅ Embedded batch ${Math.floor(i / batchSize) + 1}/${Math.ceil(chunks.length / batchSize)} (${vectors.length} chunks) in namespace ${namespace}`
                );
            } catch (err) {
                this.logger.error(`❌ Pinecone upsert failed for namespace ${namespace}: ${err.message}`);
                if (err.response) {
                    this.logger.error(`Pinecone response: ${JSON.stringify(err.response.data)}`);
                }
                throw err;
            }

            // Small delay between batches to avoid rate limits
            if (i + batchSize < chunks.length) {
                await new Promise(resolve => setTimeout(resolve, 300));
            }
        }
    }

    /**
     * Search similar chunks in Pinecone
     * @param query - The search query text
     * @param namespace - Pinecone namespace to search in
     * @param topK - Number of results to return
     */
    async search(
        query: string,
        namespace: string,
        topK: number = 5
    ): Promise<Array<{ text: string; score: number; metadata: any }>> {
        if (!this.index) {
            throw new Error('Pinecone not configured');
        }

        // Embed query with Gemini
        const queryVector = await this.generateEmbedding(query);

        // Search in namespace
        const results = await this.index.namespace(namespace).query({
            vector: queryVector,
            topK: topK,
            includeMetadata: true
        });

        return results.matches.map((match: any) => ({
            text: match.metadata?.text || '',
            score: match.score,
            metadata: match.metadata
        }));
    }

    /**
     * Delete vectors by filter
     * @param namespace - Pinecone namespace to delete from
     * @param filter - Metadata filter object
     */
    async deleteByFilter(namespace: string, filter: any): Promise<void> {
        if (!this.index) {
            this.logger.warn('Pinecone not configured — cannot delete by filter');
            return;
        }

        try {
            await this.index.namespace(namespace).deleteMany({ filter });
            this.logger.log(`🗑️ Deleted vectors from namespace "${namespace}" matching filter: ${JSON.stringify(filter)}`);
        } catch (error) {
            this.logger.error(`❌ Failed to delete vectors by filter: ${error.message}`);
            throw error;
        }
    }

    /**
     * Delete namespace (when deleting knowledge base)
     * @param namespace - The Pinecone namespace to delete
     */
    async deleteNamespace(namespace: string): Promise<void> {
        if (!this.index) {
            this.logger.warn('Pinecone not configured — cannot delete namespace');
            return;
        }
        await this.index.namespace(namespace).deleteAll();
        this.logger.log(`🗑️ Deleted Pinecone namespace: ${namespace}`);
    }
}
