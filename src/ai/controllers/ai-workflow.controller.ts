import { Controller, Post, Body, UseGuards, Logger } from '@nestjs/common';
import { JwtAuthGuard } from '../../auth/guards/jwt-auth.guard';
import { RAGWorkflowGeneratorService } from '../services/rag-workflow-generator.service';
import { GenerateWorkflowDto, GenerateWorkflowResponseDto } from '../dto/generate-workflow.dto';
import { ApiTags, ApiOperation, ApiResponse, ApiBearerAuth } from '@nestjs/swagger';

/**
 * Controller for AI-powered workflow generation
 */
@ApiTags('AI Workflows')
@ApiBearerAuth()
@Controller('ai')
@UseGuards(JwtAuthGuard)
export class AIWorkflowController {
    private readonly logger = new Logger(AIWorkflowController.name);

    constructor(
        private ragService: RAGWorkflowGeneratorService,
    ) { }

    /**
     * Generate a new n8n workflow using RAG (Retrieval-Augmented Generation)
     */
    @Post('generate')
    @ApiOperation({
        summary: 'Generate workflow with AI',
        description: 'Uses RAG to find similar workflows and generates a new one based on your prompt',
    })
    @ApiResponse({
        status: 201,
        description: 'Workflow generated successfully',
        type: GenerateWorkflowResponseDto,
    })
    @ApiResponse({ status: 401, description: 'Unauthorized' })
    @ApiResponse({ status: 500, description: 'Generation failed' })
    async generateWorkflow(
        @Body() dto: GenerateWorkflowDto,
    ): Promise<GenerateWorkflowResponseDto> {
        this.logger.log(`🤖 AI workflow generation request: "${dto.prompt.substring(0, 80)}..."`);

        try {
            const result = await this.ragService.generateWorkflow(dto.prompt, {
                platform: dto.platform,
                integrations: dto.integrations,
                category: dto.category,
                topK: dto.topK,
            });

            return {
                success: true,
                workflow: result.workflow,
                references: result.references.map(ref => ({
                    title: ref.title,
                    score: ref.score,
                    url: ref.url,
                    category: ref.category,
                })),
                explanation: result.explanation,
            };
        } catch (error) {
            this.logger.error(`AI generation failed: ${error.message}`);
            return {
                success: false,
                error: error.message,
            };
        }
    }
}
