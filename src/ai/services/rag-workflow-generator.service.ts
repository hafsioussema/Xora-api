import { Injectable, Logger } from '@nestjs/common';
import {
    AIProviderGenerationConfig,
    AIWorkflowOrchestratorService,
} from './ai-workflow-orchestrator.service';

/**
 * Result of a RAG-based workflow generation
 * Delegates to AIWorkflowOrchestratorService for unified AI handling
 */
export interface RAGGenerationResult {
    workflow: Record<string, any>;
    references: any[];
    explanation: string;
    suggestedName: string;
}

/**
 * RAG Workflow Generator Service (LEGACY - USE AIWorkflowOrchestratorService)
 *
 * Delegates to AIWorkflowOrchestratorService for unified workflow generation.
 * Kept for backward compatibility with existing endpoints.
 */
@Injectable()
export class RAGWorkflowGeneratorService {
    private readonly logger = new Logger(RAGWorkflowGeneratorService.name);

    constructor(
        private orchestratorService: AIWorkflowOrchestratorService,
    ) {
        this.logger.log('RAGWorkflowGeneratorService initialized (using AIWorkflowOrchestratorService)');
    }

    /**
     * Generate a workflow using RAG (delegates to shared orchestrator)
     * @param prompt - User's natural language description
     * @param options - Optional filters (platform, integrations, category, topK)
     */
    async generateWorkflow(
        prompt: string,
        options: {
            platform?: string;
            integrations?: string[];
            category?: string;
            topK?: number;
            providerConfig?: AIProviderGenerationConfig;
        } = {},
    ): Promise<RAGGenerationResult> {
        // Delegate to shared orchestrator with 'create' mode
        const result = await this.orchestratorService.generateWorkflow(
            prompt,
            'create',
            undefined,
            options,
        );

        return {
            workflow: result.workflow,
            references: result.references || [],
            explanation: result.explanation,
            suggestedName: result.suggestedName || 'AI Generated Workflow',
        };
    }
}
