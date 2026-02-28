import { Module } from '@nestjs/common';
import { MongooseModule } from '@nestjs/mongoose';
import { KnowledgeBase, KnowledgeBaseSchema } from './schemas/knowledge-base.schema';
import { FileProcessorService } from './services/file-processor.service';
import { EmbeddingService } from './services/embedding.service';
import { KnowledgeBaseService } from './services/knowledge-base.service';
import { RAGController } from './controllers/rag.controller';
import { Workflow, WorkflowSchema } from '../workflows/schemas/workflow.schema';

@Module({
    imports: [
        MongooseModule.forFeature([
            { name: KnowledgeBase.name, schema: KnowledgeBaseSchema },
            { name: Workflow.name, schema: WorkflowSchema }
        ])
    ],
    controllers: [RAGController],
    providers: [
        FileProcessorService,
        EmbeddingService,
        KnowledgeBaseService
    ],
    exports: [KnowledgeBaseService]
})
export class RagModule { }
