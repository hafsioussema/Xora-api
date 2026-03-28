import { Controller, Post, Body, UseGuards, Logger, UploadedFile, UseInterceptors, BadRequestException, Request, HttpException, HttpStatus, Get } from '@nestjs/common';
import { FileInterceptor } from '@nestjs/platform-express';
import { JwtAuthGuard } from '../../auth/guards/jwt-auth.guard';
import { RAGWorkflowGeneratorService } from '../services/rag-workflow-generator.service';
import { GenerateWorkflowDto, GenerateWorkflowResponseDto } from '../dto/generate-workflow.dto';
import { AIScreenshotOrchestratorService } from '../services/ai-screenshot-orchestrator.service';
import { VisionAnalysisOrchestratorService } from '../services/vision-analysis-orchestrator.service';
import {
  ScreenshotUploadDto,
  WorkflowStructureAnalysis,
  WorkflowCorrectionDto,
  WorkflowPreviewDto,
  ApplyScreenshotWorkflowDto,
  ApplyScreenshotResponseDto,
  QualityReport,
} from '../dto/screenshot-analysis.dto';
import { ApiTags, ApiOperation, ApiResponse, ApiBearerAuth } from '@nestjs/swagger';
import { WorkflowsService } from '../../workflows/workflows.service';

/**
 * Controller for AI-powered workflow generation
 * Features 3-tier vision analysis fallback:
 * Tier 1: Gemini 2.5 Flash (premium quality)
 * Tier 2: Moondream 2B Docker (free, unlimited)
 * Tier 3: Basic degraded mode
 */
@ApiTags('AI Workflows')
@ApiBearerAuth()
@Controller('ai')
export class AIWorkflowController {
    private readonly logger = new Logger(AIWorkflowController.name);

    constructor(
        private ragService: RAGWorkflowGeneratorService,
        private screenshotService: AIScreenshotOrchestratorService,
        private visionOrchestrator: VisionAnalysisOrchestratorService,
        private workflowsService: WorkflowsService,
    ) { }

    
    /**
     * Handle API errors with proper HTTP status codes
     */
    private handleApiError(error: any): never {
        const errorMessage = error?.message || error?.toString() || 'Unknown error';
        
        // Check for Gemini API quota error
        if (error?.status === 429 || errorMessage.includes('Too Many Requests') || errorMessage.includes('quota')) {
            this.logger.error(`❌ API Quota Exceeded: ${errorMessage}`);
            throw new HttpException(
                {
                    statusCode: HttpStatus.TOO_MANY_REQUESTS,
                    message: 'API quota exceeded. Using Moondream fallback...',
                    detail: 'The Gemini API has reached its daily limit. Falling back to Moondream.',
                    retryAfter: '24h',
                },
                HttpStatus.TOO_MANY_REQUESTS,
            );
        }
        
        // Check for authentication errors
        if (error?.status === 401 || errorMessage.includes('Invalid API key') || errorMessage.includes('unauthorized')) {
            this.logger.error(`❌ Authentication Error: ${errorMessage}`);
            throw new HttpException(
                {
                    statusCode: HttpStatus.UNAUTHORIZED,
                    message: 'API authentication failed.',
                    detail: 'The AI service credentials are invalid or expired.',
                },
                HttpStatus.UNAUTHORIZED,
            );
        }
        
        // Check for rate limiting
        if (error?.status === 403 || errorMessage.includes('rate limit') || errorMessage.includes('Rate limit')) {
            this.logger.error(`❌ Rate Limited: ${errorMessage}`);
            throw new HttpException(
                {
                    statusCode: HttpStatus.FORBIDDEN,
                    message: 'Rate limit exceeded.',
                    detail: 'Too many requests in a short time. Please wait before trying again.',
                    retryAfter: '60s',
                },
                HttpStatus.FORBIDDEN,
            );
        }
        
        // Generic API error
        this.logger.error(`❌ API Error: ${errorMessage}`);
        throw new HttpException(
            {
                statusCode: HttpStatus.INTERNAL_SERVER_ERROR,
                message: 'AI analysis failed.',
                detail: errorMessage,
            },
            HttpStatus.INTERNAL_SERVER_ERROR,
        );
    }

    /**
     * Health check: Verify vision analysis services status
     */
    @Get('vision/health')
    @ApiOperation({
        summary: 'Check vision analysis services health',
        description: 'Checks status of Gemini and Moondream vision services',
    })
    async checkVisionHealth() {
        this.logger.debug('🔍 Checking vision services health...');

        const moondreamStatus = await this.visionOrchestrator.checkMoondreamHealth();

        return {
            status: 'ok',
            moondream: moondreamStatus,
            timestamp: new Date().toISOString(),
        };
    }

/**
     * Generate a new n8n workflow using RAG (Retrieval-Augmented Generation)
     */
    @Post('generate')
    @UseGuards(JwtAuthGuard)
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
                suggestedName: result.suggestedName,
                references: result.references.map(ref => ({
                    title: ref.title,
                    score: ref.score,
                    url: ref.url,
                    category: ref.category,
                })),
                explanation: result.explanation,
            };
        } catch (error) {
            this.handleApiError(error);
        }
    }

    /**
     * Validate image quality before upload
     */
    @Post('screenshot/validate-quality')
    @UseInterceptors(FileInterceptor('file'))
    @ApiOperation({
        summary: 'Validate screenshot/image quality',
        description: 'Checks image quality and returns warnings if resolution is too low',
    })
    async validateImageQuality(
        @UploadedFile() file: Express.Multer.File,
    ): Promise<QualityReport> {
        if (!file) {
            throw new BadRequestException('No file provided');
        }

        this.logger.debug(`📊 Validating image quality: ${file.filename}`);

        try {
            const buffer = file.buffer;
            const base64 = buffer.toString('base64');
            const report = this.screenshotService.validateImageQuality(base64);
            return report;
        } catch (error) {
            this.logger.error(`Quality validation failed: ${error.message}`);
            throw error;
        }
    }

    /**
     * Analyze screenshot to extract workflow structure
     * Uses 3-tier vision fallback orchestrator
     */
    @Post('screenshot/analyze')
    @UseInterceptors(FileInterceptor('file'))
    @ApiOperation({
        summary: 'Analyze screenshot for workflow structure (with fallback)',
        description: 'Uses 3-tier vision analysis: Gemini → Moondream → Degraded mode',
    })
    async analyzeScreenshot(
        @UploadedFile() file: Express.Multer.File,
        @Body() body?: { notes?: string },
        @Request() req?: any,
    ): Promise<WorkflowPreviewDto & { analysisTier: string }> {
        if (!file) {
            throw new BadRequestException('No file provided');
        }

        this.logger.log(`🔍 Analyzing screenshot: ${file.filename}`);

        try {
            const buffer = file.buffer;
            const base64 = buffer.toString('base64');

            // Step 1: Vision Analysis with fallback orchestrator
            this.logger.log('📸 Step 1: Performing vision analysis with fallback strategy...');
            const { analysis, tier } = await this.visionOrchestrator.analyzeImageWithFallback(
                base64,
                'screenshot',
                body?.notes,
                file.mimetype || 'image/png',
            );
            this.logger.log(`✅ Vision analysis complete (tier: ${tier})`);

            // Step 2: Workflow Generation with fallback
            this.logger.log('🛠️ Step 2: Generating workflow...');
            let workflow;
            try {
                workflow = await this.screenshotService.generateWorkflowFromAnalysis(
                    analysis,
                );
                this.logger.log('✅ Workflow generation complete');
            } catch (workflowGenError) {
                this.logger.warn(`⚠️ Workflow generation failed, using simplified workflow: ${workflowGenError.message}`);
                // Fallback: Create a minimal valid n8n workflow from the analysis
                workflow = this.createSimplifiedWorkflow(analysis);
                this.logger.log('✅ Simplified workflow created');
            }

            // Step 3: Validate workflow is serializable
            this.logger.log('🔍 Step 3: Validating workflow serialization...');
            try {
                JSON.stringify(workflow);
                this.logger.log('✅ Workflow is serializable');
            } catch (serializationError) {
                this.logger.error(`❌ Workflow serialization failed: ${serializationError.message}`);
                throw new HttpException(
                    {
                        statusCode: HttpStatus.INTERNAL_SERVER_ERROR,
                        message: 'Workflow object serialization failed',
                        detail: serializationError.message,
                    },
                    HttpStatus.INTERNAL_SERVER_ERROR,
                );
            }

            // Apply smart defaults for services
            const suggestedIntegrations = this.extractUniqueServices(analysis);

            // Step 4: Build response object
            this.logger.log('📦 Step 4: Building response object...');
            const response = {
                workflow,
                analysis,
                correctionsMade: false,
                suggestedIntegrations,
                analysisTier: tier,
            };

            // Validate response is serializable
            try {
                JSON.stringify(response);
                this.logger.log('✅ Response object is serializable');
            } catch (responseError) {
                this.logger.error(`❌ Response serialization failed: ${responseError.message}`);
                throw new HttpException(
                    {
                        statusCode: HttpStatus.INTERNAL_SERVER_ERROR,
                        message: 'Response object serialization failed',
                        detail: responseError.message,
                    },
                    HttpStatus.INTERNAL_SERVER_ERROR,
                );
            }

            return response;
        } catch (error) {
            this.handleApiError(error);
        }
    }

    /**
     * Analyze sketch to extract workflow structure
     * Uses 3-tier vision fallback orchestrator
     */
    @Post('sketch/analyze')
    @UseInterceptors(FileInterceptor('file'))
    @ApiOperation({
        summary: 'Analyze sketch for workflow structure (with fallback)',
        description: 'Uses 3-tier vision analysis: Gemini → Moondream → Degraded mode',
    })
    async analyzeSketch(
        @UploadedFile() file: Express.Multer.File,
        @Body() body?: { notes?: string },
        @Request() req?: any,
    ): Promise<WorkflowPreviewDto & { analysisTier: string }> {
        this.logger.log('🎨 Analyzing sketch drawing...');

        try {
            if (!file) {
                throw new BadRequestException('No sketch file provided');
            }

            const sketchBase64 = file.buffer.toString('base64');

            // Step 1: Vision Analysis with fallback orchestrator
            this.logger.log('🎨 Step 1: Performing sketch vision analysis with fallback...');
            const { analysis, tier } = await this.visionOrchestrator.analyzeImageWithFallback(
                sketchBase64,
                'sketch',
                body?.notes,
                file.mimetype || 'image/png',
            );
            this.logger.log(`✅ Sketch vision analysis complete (tier: ${tier})`);

            // Step 2: Workflow Generation with fallback
            this.logger.log('🛠️ Step 2: Generating workflow from sketch...');
            let workflow;
            try {
                workflow = await this.screenshotService.generateWorkflowFromAnalysis(
                    analysis,
                );
                this.logger.log('✅ Sketch workflow generation complete');
            } catch (workflowGenError) {
                this.logger.warn(`⚠️ Sketch workflow generation failed, using simplified workflow: ${workflowGenError.message}`);
                workflow = this.createSimplifiedWorkflow(analysis);
                this.logger.log('✅ Simplified sketch workflow created');
            }

            // Step 3: Validate workflow is serializable
            this.logger.log('🔍 Step 3: Validating workflow serialization...');
            try {
                JSON.stringify(workflow);
                this.logger.log('✅ Workflow is serializable');
            } catch (serializationError) {
                this.logger.error(`❌ Workflow serialization failed: ${serializationError.message}`);
                throw new HttpException(
                    {
                        statusCode: HttpStatus.INTERNAL_SERVER_ERROR,
                        message: 'Workflow object serialization failed',
                        detail: serializationError.message,
                    },
                    HttpStatus.INTERNAL_SERVER_ERROR,
                );
            }

            const suggestedIntegrations = this.extractUniqueServices(analysis);

            // Step 4: Build response object
            this.logger.log('📦 Step 4: Building response object...');
            const response = {
                workflow,
                analysis,
                correctionsMade: false,
                suggestedIntegrations,
                analysisTier: tier,
            };

            // Validate response is serializable
            try {
                JSON.stringify(response);
                this.logger.log('✅ Response object is serializable');
            } catch (responseError) {
                this.logger.error(`❌ Response serialization failed: ${responseError.message}`);
                throw new HttpException(
                    {
                        statusCode: HttpStatus.INTERNAL_SERVER_ERROR,
                        message: 'Response object serialization failed',
                        detail: responseError.message,
                    },
                    HttpStatus.INTERNAL_SERVER_ERROR,
                );
            }

            return response;
        } catch (error) {
            this.handleApiError(error);
        }
    }

    /**
     * Apply corrections and re-generate workflow
     */
    @Post('screenshot/apply-corrections')
    @ApiOperation({
        summary: 'Apply user corrections and re-generate workflow',
        description: 'Re-generates workflow with user-provided corrections to analysis',
    })
    async applyCorrections(
        @Body() dto: WorkflowCorrectionDto,
        @Request() req?: any,
    ): Promise<WorkflowPreviewDto> {
        this.logger.log('🔧 Applying corrections and re-generating...');

        try {
            // Re-generate with corrections
            const updatedWorkflow = await this.screenshotService.generateWorkflowFromAnalysis(
                dto.analysis,
                dto.userCorrections,
            );

            const suggestedIntegrations = this.extractUniqueServices(dto.analysis);

            return {
                workflow: updatedWorkflow,
                analysis: dto.analysis,
                correctionsMade: true,
                suggestedIntegrations,
            };
        } catch (error) {
            this.logger.error(`Correction application failed: ${error.message}`);
            throw error;
        }
    }

    /**
     * Apply analyzed workflow and save to database
     */
    @Post('screenshot/apply')
    @UseGuards(JwtAuthGuard)
    @ApiOperation({
        summary: 'Apply analyzed workflow and save',
        description: 'Saves the generated workflow to the database',
    })
    async applyScreenshotWorkflow(
        @Body() dto: ApplyScreenshotWorkflowDto,
        @Request() req?: any,
    ): Promise<ApplyScreenshotResponseDto> {
        this.logger.log(`💾 Applying workflow: ${dto?.name || '[missing name]'}`);

        try {
            const userId = req?.user?.userId;
            if (!userId) {
                throw new BadRequestException('User not authenticated');
            }

            if (!dto?.name || !dto.name.trim()) {
                throw new BadRequestException('Workflow name is required');
            }

            if (!dto?.analysis || !Array.isArray(dto.analysis.detectedSteps)) {
                throw new BadRequestException('Valid analysis payload is required');
            }

            const sourceType = dto?.analysis?.sourceType || 'screenshot';
            let workflowToPersist = dto.workflow;

            // If frontend did not send preview workflow, generate from analysis here.
            if (!workflowToPersist && dto.analysis) {
                this.logger.log('🛠️ No preview workflow provided. Generating before save...');
                try {
                    workflowToPersist = await this.screenshotService.generateWorkflowFromAnalysis(
                        dto.analysis,
                        dto.corrections,
                    );
                    this.logger.log('✅ Workflow generated for persistence');
                } catch (workflowGenError) {
                    this.logger.warn(`⚠️ Workflow generation before persistence failed, using simplified workflow: ${workflowGenError.message}`);
                    workflowToPersist = this.createSimplifiedWorkflow(dto.analysis);
                }
            }

            // Create and persist workflow with manual trigger.
            const saved = await this.workflowsService.create(
                {
                    name: dto.name.trim(),
                    description: `Generated from ${sourceType}`,
                    triggerType: 'manual',
                    templateId: 'manual',
                    isActive: true,
                    metadata: {
                        sourceType,
                        generatedBy: 'screenshot-or-sketch-ai',
                        aiGeneratedWorkflow: workflowToPersist,
                    },
                },
                userId,
            );

            const workflowId = (saved as any)?._id?.toString?.() || saved?.toString?.();
            if (!workflowId) {
                throw new HttpException(
                    {
                        statusCode: HttpStatus.INTERNAL_SERVER_ERROR,
                        message: 'Workflow created but ID could not be resolved',
                    },
                    HttpStatus.INTERNAL_SERVER_ERROR,
                );
            }

            this.logger.log(`✅ Workflow created and persisted: ${workflowId}`);

            return {
                workflow: saved,
                id: workflowId,
                workflowId,
                message: 'Workflow created successfully',
            };
        } catch (error) {
            this.logger.error(`Workflow application failed: ${error.message}`);
            throw error;
        }
    }

    /**
     * Private: Create a simplified n8n workflow when Gemini generation fails
     * Fallback mode for when AI quota is exhausted
     */
    private createSimplifiedWorkflow(analysis: WorkflowStructureAnalysis): any {
        const nodes = analysis.detectedSteps.map((step, idx) => ({
            id: `node_${idx}`,
            name: `Step ${idx + 1}: ${step.description.substring(0, 50)}`,
            type: step.suggestedNodeType || 'n8n-nodes-base.httpRequest',
            position: [idx * 300, 100],
            parameters: {},
        }));

        const connections = {};
        for (let i = 0; i < nodes.length - 1; i++) {
            connections[`node_${i}`] = {
                main: [[{ node: `node_${i + 1}`, type: 'main', index: 0 }]],
            };
        }

        return {
            nodes,
            connections,
            active: true,
            nodeTypes: {},
            settings: {},
            meta: {
                instanceId: 'simplified',
                description: `Simplified workflow (${analysis.detectedSteps.length} steps)`,
                generatedWithFallback: true,
            },
        };
    }

    /**
     * Private: Extract unique services from analysis
     */
    private extractUniqueServices(analysis: WorkflowStructureAnalysis): string[] {
        const services = new Set<string>();

        analysis.detectedSteps.forEach((step) => {
            if (step.detectedServices) {
                step.detectedServices.forEach((service) => services.add(service));
            }
        });

        // Apply smart defaults if no services detected
        if (services.size === 0) {
            services.add('Generic HTTP Request');
        }

        return Array.from(services);
    }

}
