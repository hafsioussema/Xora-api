import { Injectable, BadRequestException } from '@nestjs/common';
import { InjectModel } from '@nestjs/mongoose';
import { Model } from 'mongoose';
import { KnowledgeBase } from '../schemas/knowledge-base.schema';
import { FileProcessorService } from './file-processor.service';
import { EmbeddingService } from './embedding.service';
import { Workflow } from '../../workflows/schemas/workflow.schema';
import { Logger } from '@nestjs/common';
import * as crypto from 'crypto';

@Injectable()
export class KnowledgeBaseService {
    private readonly logger = new Logger(KnowledgeBaseService.name);

    constructor(
        @InjectModel(KnowledgeBase.name) private kbModel: Model<KnowledgeBase>,
        @InjectModel(Workflow.name) private workflowModel: Model<Workflow>,
        private fileProcessor: FileProcessorService,
        private embedder: EmbeddingService
    ) { }

    /**
     * Create new knowledge base
     */
    async createKnowledgeBase(
        userId: string,
        workflowId: string,
        name: string,
        description?: string
    ): Promise<KnowledgeBase> {
        const namespace = await this.generateNamespace(workflowId);

        const kb = await this.kbModel.create({
            userId,
            workflowId,
            name,
            description,
            pineconeNamespace: namespace,
            files: [],
            totalChunks: 0,
            totalTokens: 0,
            status: 'active'
        });

        return kb;
    }

    /**
     * Upload and process file
     */
    async uploadFile(
        kbId: string,
        file: Express.Multer.File
    ): Promise<void> {
        this.logger.log(`📥 Incoming file upload request for KB: ${kbId}`);
        if (!file) {
            this.logger.error('❌ No file received in the request');
            throw new BadRequestException('No file provided');
        }

        const kb = await this.kbModel.findById(kbId);
        if (!kb) {
            this.logger.error(`❌ Knowledge base not found: ${kbId}`);
            throw new BadRequestException('Knowledge base not found');
        }

        // Update status
        kb.status = 'processing';
        await kb.save();

        try {
            // Process file
            this.logger.log(`📄 Processing file: ${file.originalname} (${file.mimetype})`);
            const processed = await this.fileProcessor.processFile(
                file.path,
                file.filename,
                file.mimetype
            );

            // Embed and store chunks
            this.logger.log(`🧠 Embedding ${processed.chunks.length} chunks into namespace: ${kb.pineconeNamespace}...`);
            await this.embedder.embedAndStore(
                processed.chunks,
                kb.pineconeNamespace
            );

            // Update knowledge base
            kb.files.push({
                id: crypto.randomUUID(),
                filename: file.filename,
                originalName: file.originalname,
                mimeType: file.mimetype,
                size: file.size,
                uploadedAt: new Date(),
                processed: true,
                chunkCount: processed.chunks.length,
                path: file.path
            });

            kb.totalChunks += processed.chunks.length;
            kb.totalTokens += processed.tokenCount;
            kb.status = 'active';

            await kb.save();

            this.logger.log(`✅ File successfully processed and stored: ${file.originalname}`);

        } catch (error) {
            this.logger.error(`❌ File processing failed for ${file.originalname}: ${error.message}`, error.stack);
            kb.status = 'error';
            await kb.save();
            throw error;
        }
    }

    /**
     * Get knowledge base by workflow ID
     */
    async getByWorkflowId(workflowId: string): Promise<KnowledgeBase | null> {
        return this.kbModel.findOne({ workflowId });
    }

    /**
     * Delete file from knowledge base
     */
    async deleteFile(kbId: string, fileId: string): Promise<void> {
        const kb = await this.kbModel.findById(kbId);
        if (!kb) {
            throw new BadRequestException('Knowledge base not found');
        }

        // Find file metadata
        const fileIndex = kb.files.findIndex(f => f.id === fileId);
        if (fileIndex === -1) {
            this.logger.warn(`⚠️ File ${fileId} not found in KB ${kbId}`);
            return;
        }

        const file = kb.files[fileIndex];

        try {
            // Delete vectors from Pinecone for this specific file
            this.logger.log(`🗑️ Deleting vectors for file: ${file.originalName} (${file.filename}) from namespace: ${kb.pineconeNamespace}...`);
            await this.embedder.deleteByFilter(kb.pineconeNamespace, {
                filename: file.filename
            });

            // Update stats
            kb.totalChunks = Math.max(0, kb.totalChunks - (file.chunkCount || 0));
            // Note: totalTokens is an estimate, we don't store per-file tokens accurately in the array yet
            // but we can subtract based on a rough 1:1 ratio if we had it. 
            // For now, let's at least maintain consistency if chunkCount is present.

            // Remove file from array
            kb.files.splice(fileIndex, 1);

            // If no files left, clear namespace and reset all stats just in case
            if (kb.files.length === 0) {
                await this.embedder.deleteNamespace(kb.pineconeNamespace);
                kb.totalChunks = 0;
                kb.totalTokens = 0;
            }

            await kb.save();
            this.logger.log(`✅ File and vectors successfully deleted: ${file.originalName}`);

        } catch (error) {
            this.logger.error(`❌ Failed to delete file ${fileId}: ${error.message}`);
            throw error;
        }
    }

    /**
     * Delete entire knowledge base
     */
    async deleteKnowledgeBase(kbId: string): Promise<void> {
        const kb = await this.kbModel.findById(kbId);
        if (!kb) {
            throw new BadRequestException('Knowledge base not found');
        }

        // Delete from Pinecone
        await this.embedder.deleteNamespace(kb.pineconeNamespace);

        // Delete from MongoDB
        await this.kbModel.findByIdAndDelete(kbId);
    }

    /**
     * Generate unique namespace for Pinecone
     */
    private async generateNamespace(workflowId: string): Promise<string> {
        const workflow = await this.workflowModel.findById(workflowId);
        if (workflow && workflow.metadata && workflow.metadata.WEBHOOK_ID) {
            return `kb_${workflow.metadata.WEBHOOK_ID}`;
        }
        return `kb_${workflowId}`;
    }
}
