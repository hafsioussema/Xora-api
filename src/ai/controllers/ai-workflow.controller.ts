import { Controller, Post, Body, UseGuards, Logger, UploadedFile, UseInterceptors, BadRequestException, Request, HttpException, HttpStatus, Get } from '@nestjs/common';
import { createHash } from 'crypto';
import { FileInterceptor } from '@nestjs/platform-express';
import { JwtAuthGuard } from '../../auth/guards/jwt-auth.guard';
import { RAGWorkflowGeneratorService } from '../services/rag-workflow-generator.service';
import {
    GenerateWorkflowDto,
    GenerateWorkflowResponseDto,
    AiBillingMode,
    AiProvider,
} from '../dto/generate-workflow.dto';
import { AIScreenshotOrchestratorService } from '../services/ai-screenshot-orchestrator.service';
import { AIWorkflowOrchestratorService } from '../services/ai-workflow-orchestrator.service';
import {
    ScreenshotUploadDto,
    WorkflowStructureAnalysis,
    WorkflowCorrectionDto,
    WorkflowPreviewDto,
    ApplyScreenshotWorkflowDto,
    ApplyScreenshotResponseDto,
    QualityReport,
} from '../dto/screenshot-analysis.dto';
import {
    ProviderModelsRequestDto,
    ProviderModelsResponseDto,
} from '../dto/provider-models.dto';
import { ApiTags, ApiOperation, ApiResponse, ApiBearerAuth } from '@nestjs/swagger';
import { WorkflowsService } from '../../workflows/workflows.service';
import { PctBillingService } from '../../billing/pct-billing.service';
import { GithubOAuthService } from '../services/github-oauth.service';

type WorkflowBillableFeature = 'workflow-generation' | 'screenshot-analysis' | 'sketch-analysis';

/**
 * Controller for AI-powered workflow generation
 * Screenshot/Sketch flow uses single-agent Gemini vision with RAG context.
 */
@ApiTags('AI Workflows')
@ApiBearerAuth('JWT')
@Controller('ai')
export class AIWorkflowController {
    private readonly logger = new Logger(AIWorkflowController.name);

    constructor(
        private ragService: RAGWorkflowGeneratorService,
        private orchestratorService: AIWorkflowOrchestratorService,
        private screenshotService: AIScreenshotOrchestratorService,
        private workflowsService: WorkflowsService,
        private readonly githubOAuthService: GithubOAuthService,
        private readonly pctBillingService: PctBillingService,
    ) { }


    /**
     * Resolve idempotency key from headers or payload hash
     */
    private resolveIdempotencyKey(req: any, userId: string, payload: any): string {
        const key = req?.headers?.['x-idempotency-key'];
        if (key && typeof key === 'string') return key;
        const hash = createHash('sha256').update(userId + JSON.stringify(payload || {})).digest('hex');
        return `auto-${hash}`;
    }

    /**
     * Handle API errors with proper HTTP status codes
     */
    private handleApiError(error: any): void {
        if (error instanceof HttpException) {
            throw error;
        }

        const statusCode = Number(error?.status || error?.response?.status || 0);
        const providerMessage =
            error?.response?.data?.error?.message ||
            error?.response?.data?.message ||
            error?.message ||
            error?.toString() ||
            'Unknown error';
        const normalized = providerMessage.toLowerCase();

        const throwMapped = (
            httpStatus: HttpStatus,
            code: string,
            message: string,
            detail: string,
            retryAfter?: string,
        ): never => {
            throw new HttpException(
                {
                    statusCode: httpStatus,
                    code,
                    message,
                    detail,
                    ...(retryAfter ? { retryAfter } : {}),
                },
                httpStatus,
            );
        };

        if (
            statusCode === 403 ||
            normalized.includes('forbidden') ||
            normalized.includes('resource not accessible') ||
            normalized.includes('insufficient permissions') ||
            normalized.includes('missing models:read') ||
            normalized.includes('models: read') ||
            normalized.includes('models.read')
        ) {
            this.logger.error(`❌ Provider permission error: ${providerMessage}`);
            throwMapped(
                HttpStatus.FORBIDDEN,
                'PROVIDER_PERMISSION_DENIED',
                'Provider permission denied.',
                'The provider token is missing required permissions (for GitHub: models:read).',
            );
        }

        if (
            statusCode === 401 ||
            normalized.includes('invalid api key') ||
            normalized.includes('incorrect api key') ||
            normalized.includes('invalid x-api-key') ||
            normalized.includes('authentication') ||
            normalized.includes('unauthorized')
        ) {
            this.logger.error(`❌ Provider auth error: ${providerMessage}`);
            throwMapped(
                HttpStatus.UNAUTHORIZED,
                'INVALID_API_KEY',
                'Provider authentication failed.',
                'The API key is invalid, expired, or missing required permissions.',
            );
        }

        if (
            normalized.includes('model') &&
            (
                normalized.includes('not found') ||
                normalized.includes('does not exist') ||
                normalized.includes('not available') ||
                normalized.includes('unsupported') ||
                normalized.includes('not allowed')
            )
        ) {
            this.logger.error(`❌ Provider model error: ${providerMessage}`);
            throwMapped(
                HttpStatus.BAD_REQUEST,
                'MODEL_NOT_AVAILABLE',
                'Selected model is unavailable.',
                'The selected model is not available for this API key or provider account.',
            );
        }

        if (statusCode === 429 || normalized.includes('rate limit')) {
            this.logger.error(`❌ Provider rate limit: ${providerMessage}`);
            throwMapped(
                HttpStatus.TOO_MANY_REQUESTS,
                'PROVIDER_RATE_LIMIT',
                'Provider rate limit exceeded.',
                'Too many requests were sent in a short time. Please retry shortly.',
                '60s',
            );
        }

        if (normalized.includes('quota') || normalized.includes('insufficient_quota')) {
            this.logger.error(`❌ Provider quota exceeded: ${providerMessage}`);
            throwMapped(
                HttpStatus.TOO_MANY_REQUESTS,
                'PROVIDER_QUOTA_EXCEEDED',
                'Provider quota exceeded.',
                'The provider account has insufficient quota for this request.',
                '24h',
            );
        }

        if ([500, 502, 503, 504].includes(statusCode) || normalized.includes('temporarily unavailable')) {
            this.logger.error(`❌ Provider unavailable: ${providerMessage}`);
            throwMapped(
                HttpStatus.SERVICE_UNAVAILABLE,
                'PROVIDER_UNAVAILABLE',
                'Provider is temporarily unavailable.',
                'The AI provider is currently unavailable. Please retry shortly.',
                '30s',
            );
        }

        if (statusCode === 400) {
            this.logger.error(`❌ Provider bad request: ${providerMessage}`);
            throwMapped(
                HttpStatus.BAD_REQUEST,
                'PROVIDER_REQUEST_INVALID',
                'Invalid provider request.',
                providerMessage,
            );
        }

        this.logger.error(`❌ API Error: ${providerMessage}`);
        throwMapped(
            HttpStatus.INTERNAL_SERVER_ERROR,
            'PROVIDER_REQUEST_FAILED',
            'AI analysis failed.',
            providerMessage,
        );
    }

    /**
     * Health check: Verify vision analysis services status
     */
    @Get('vision/health')
    @ApiOperation({
        summary: 'Check vision analysis services health',
        description: 'Checks status of Gemini vision generation mode',
    })
    async checkVisionHealth() {
        this.logger.debug('🔍 Checking vision services health...');

        return {
            status: 'ok',
            mode: 'gemini-rag-direct',
            timestamp: new Date().toISOString(),
        };
    }

    @Post('pricing/estimate')
    @UseGuards(JwtAuthGuard)
    @ApiOperation({
        summary: 'Estimate PCTT cost for workflow AI actions',
        description: 'Returns estimated PCTT charge and current balance for workflow-related AI actions.',
    })
    async estimateWorkflowPricing(
        @Body() body: { feature: WorkflowBillableFeature; signal?: string },
        @Request() req?: any,
    ) {
        const userId = req?.user?.userId;
        if (!userId) {
            throw new HttpException('User not authenticated', HttpStatus.UNAUTHORIZED);
        }

        const estimate = this.pctBillingService.estimate(body.feature, body.signal || '');
        const affordability = await this.pctBillingService.ensureCanAfford(userId, estimate.minimumPct);

        return {
            success: true,
            feature: estimate.feature,
            complexity: estimate.complexity,
            estimatedPct: estimate.estimatedPct,
            minimumPct: estimate.minimumPct,
            maximumPct: estimate.maximumPct,
            currentBalance: affordability.balance,
            canAffordMinimum: affordability.canAfford,
        };
    }

    @Post('providers/models')
    @UseGuards(JwtAuthGuard)
    @ApiOperation({
        summary: 'List available AI models for a BYOK provider',
        description: 'Validates provider API key and returns list of available models',
    })
    async listProviderModels(
        @Body() dto: ProviderModelsRequestDto,
        @Request() req?: any,
    ): Promise<ProviderModelsResponseDto> {
        try {
            const userId = req?.user?.userId;
            if (!userId) {
                throw new HttpException('User not authenticated', HttpStatus.UNAUTHORIZED);
            }

            const resolvedApiKey = await this.resolveProviderApiKey(dto.provider, dto.apiKey, userId);
            const listed = await this.orchestratorService.listProviderModels(dto.provider, resolvedApiKey);
            return {
                success: true,
                provider: dto.provider,
                models: listed.models,
                defaultModel: listed.defaultModel,
            };
        } catch (error) {
            this.handleApiError(error);
        }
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
        @Request() req?: any,
    ): Promise<GenerateWorkflowResponseDto & { billing?: any }> {
        this.logger.log(`🤖 AI workflow generation request: "${dto.prompt.substring(0, 80)}..."`);

        try {
            const userId = req?.user?.userId;
            if (!userId) {
                throw new HttpException('User not authenticated', HttpStatus.UNAUTHORIZED);
            }

            const billingMode = dto.billingMode || AiBillingMode.PCTT;

            if (billingMode === AiBillingMode.BYOK) {
                const resolvedApiKey = await this.resolveProviderApiKey(dto.provider, dto.apiKey, userId);
                const result = await this.ragService.generateWorkflow(dto.prompt, {
                    platform: dto.platform,
                    integrations: dto.integrations,
                    category: dto.category,
                    topK: dto.topK,
                    providerConfig: {
                        provider: dto.provider,
                        model: dto.model,
                        apiKey: resolvedApiKey,
                    },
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
                    billing: {
                        charged: false,
                        mode: AiBillingMode.BYOK,
                        provider: dto.provider,
                        model: dto.model,
                    },
                };
            }

            const estimate = this.pctBillingService.estimate('workflow-generation', dto.prompt || '');
            const affordability = await this.pctBillingService.ensureCanAfford(userId, estimate.minimumPct);

            if (!affordability.canAfford) {
                throw new HttpException(
                    {
                        statusCode: HttpStatus.PAYMENT_REQUIRED,
                        message: 'Insufficient PCTT balance',
                        detail: `At least ${estimate.minimumPct} PCTT required. Current balance: ${affordability.balance} PCTT.`,
                        billing: {
                            feature: estimate.feature,
                            complexity: estimate.complexity,
                            estimatedPct: estimate.estimatedPct,
                            minPct: estimate.minimumPct,
                            maxPct: estimate.maximumPct,
                        },
                    },
                    HttpStatus.PAYMENT_REQUIRED,
                );
            }

            const result = await this.ragService.generateWorkflow(dto.prompt, {
                platform: dto.platform,
                integrations: dto.integrations,
                category: dto.category,
                topK: dto.topK,
            });

            const idempotencyKey = this.resolveIdempotencyKey(req, userId, dto);
            const settlement = await this.pctBillingService.settleCharge(userId, estimate, idempotencyKey);
            if (!settlement) {
                throw new HttpException(
                    {
                        statusCode: HttpStatus.CONFLICT,
                        message: 'Workflow generated but payment settlement failed',
                        code: 'PARTIAL_SUCCESS_PAYMENT_FAILED',
                    },
                    HttpStatus.CONFLICT,
                );
            }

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
                billing: {
                    charged: true,
                    chargeId: settlement.chargeId,
                    feature: settlement.feature,
                    complexity: settlement.complexity,
                    chargedPct: settlement.chargedPct,
                    balanceBefore: settlement.balanceBefore,
                    balanceAfter: settlement.balanceAfter,
                },
            };
        } catch (error) {
            this.handleApiError(error);
        }
    }

    private async resolveProviderApiKey(
        provider: AiProvider,
        apiKey: string | undefined,
        userId: string,
    ): Promise<string> {
        if (provider === AiProvider.GITHUB) {
            const oauthToken = await this.githubOAuthService.getAccessTokenForUser(userId);
            if (!oauthToken) {
                throw new HttpException(
                    {
                        statusCode: HttpStatus.UNAUTHORIZED,
                        code: 'GITHUB_OAUTH_REQUIRED',
                        message: 'GitHub account is not connected.',
                        detail: 'Connect GitHub Copilot first to load models and generate workflows.',
                    },
                    HttpStatus.UNAUTHORIZED,
                );
            }

            return oauthToken;
        }

        const trimmed = String(apiKey || '').trim();
        if (!trimmed) {
            throw new HttpException('apiKey is required for selected provider', HttpStatus.BAD_REQUEST);
        }
        return trimmed;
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
    @UseGuards(JwtAuthGuard)
    @UseInterceptors(FileInterceptor('file'))
    @ApiOperation({
        summary: 'Analyze screenshot and generate workflow (direct single-agent)',
        description: 'Single Gemini vision agent generates n8n JSON directly, enriched by RAG syntax context',
    })
    async analyzeScreenshot(
        @UploadedFile() file: Express.Multer.File,
        @Body() body?: { notes?: string },
        @Request() req?: any,
    ): Promise<WorkflowPreviewDto & { analysisTier: string; billing?: any }> {
        if (!file) {
            throw new BadRequestException('No file provided');
        }

        this.logger.log(`🔍 Analyzing screenshot: ${file.filename}`);

        try {
            const userId = req?.user?.userId;
            if (!userId) {
                throw new HttpException('User not authenticated', HttpStatus.UNAUTHORIZED);
            }

            const buffer = file.buffer;
            const base64 = buffer.toString('base64');

            const estimateSignal = `${body?.notes || ''}\n${file.originalname || ''}\n${file.size || 0}`;
            const estimate = this.pctBillingService.estimate('screenshot-analysis', estimateSignal);
            const affordability = await this.pctBillingService.ensureCanAfford(userId, estimate.minimumPct);
            if (!affordability.canAfford) {
                throw new HttpException(
                    {
                        statusCode: HttpStatus.PAYMENT_REQUIRED,
                        message: 'Insufficient PCTT balance',
                        detail: `At least ${estimate.minimumPct} PCTT required. Current balance: ${affordability.balance} PCTT.`,
                    },
                    HttpStatus.PAYMENT_REQUIRED,
                );
            }

            // Single-agent generation: image/sketch -> n8n JSON directly
            this.logger.log('🧠 Step 1: Direct vision-to-workflow generation...');
            const { workflow, analysis } = await this.screenshotService.generateWorkflowDirectFromImage(
                base64,
                body?.notes,
                'screenshot',
                file.mimetype || 'image/png',
            );
            const tier = 'gemini-rag-direct';
            this.logger.log(`✅ Direct generation complete (tier: ${tier})`);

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
                billing: undefined,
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

            const idempotencyKey = this.resolveIdempotencyKey(req, userId, { notes: body?.notes, size: file.size, name: file.originalname });
            const settlement = await this.pctBillingService.settleCharge(userId, estimate, idempotencyKey);
            if (!settlement) {
                throw new HttpException(
                    {
                        statusCode: HttpStatus.CONFLICT,
                        message: 'Analysis succeeded but payment settlement failed',
                        code: 'PARTIAL_SUCCESS_PAYMENT_FAILED',
                    },
                    HttpStatus.CONFLICT,
                );
            }

            response.billing = {
                charged: true,
                chargeId: settlement.chargeId,
                feature: settlement.feature,
                complexity: settlement.complexity,
                chargedPct: settlement.chargedPct,
                balanceBefore: settlement.balanceBefore,
                balanceAfter: settlement.balanceAfter,
            };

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
    @UseGuards(JwtAuthGuard)
    @UseInterceptors(FileInterceptor('file'))
    @ApiOperation({
        summary: 'Analyze sketch and generate workflow (direct single-agent)',
        description: 'Single Gemini vision agent generates nearest valid n8n JSON for unclear sketches using RAG context',
    })
    async analyzeSketch(
        @UploadedFile() file: Express.Multer.File,
        @Body() body?: { notes?: string },
        @Request() req?: any,
    ): Promise<WorkflowPreviewDto & { analysisTier: string; billing?: any }> {
        this.logger.log('🎨 Analyzing sketch drawing...');

        try {
            if (!file) {
                throw new BadRequestException('No sketch file provided');
            }

            const userId = req?.user?.userId;
            if (!userId) {
                throw new HttpException('User not authenticated', HttpStatus.UNAUTHORIZED);
            }

            const estimateSignal = `${body?.notes || ''}\n${file.originalname || ''}\n${file.size || 0}`;
            const estimate = this.pctBillingService.estimate('sketch-analysis', estimateSignal);
            const affordability = await this.pctBillingService.ensureCanAfford(userId, estimate.minimumPct);
            if (!affordability.canAfford) {
                throw new HttpException(
                    {
                        statusCode: HttpStatus.PAYMENT_REQUIRED,
                        message: 'Insufficient PCTT balance',
                        detail: `At least ${estimate.minimumPct} PCTT required. Current balance: ${affordability.balance} PCTT.`,
                    },
                    HttpStatus.PAYMENT_REQUIRED,
                );
            }

            const sketchBase64 = file.buffer.toString('base64');

            // Single-agent generation: image/sketch -> n8n JSON directly
            this.logger.log('🧠 Step 1: Direct sketch-to-workflow generation...');
            const { workflow, analysis } = await this.screenshotService.generateWorkflowDirectFromImage(
                sketchBase64,
                body?.notes,
                'sketch',
                file.mimetype || 'image/png',
            );
            const tier = 'gemini-rag-direct';
            this.logger.log(`✅ Direct sketch generation complete (tier: ${tier})`);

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
                billing: undefined,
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

            const idempotencyKey = this.resolveIdempotencyKey(req, userId, { notes: body?.notes, size: file.size, name: file.originalname });
            const settlement = await this.pctBillingService.settleCharge(userId, estimate, idempotencyKey);
            if (!settlement) {
                throw new HttpException(
                    {
                        statusCode: HttpStatus.CONFLICT,
                        message: 'Analysis succeeded but payment settlement failed',
                        code: 'PARTIAL_SUCCESS_PAYMENT_FAILED',
                    },
                    HttpStatus.CONFLICT,
                );
            }

            response.billing = {
                charged: true,
                chargeId: settlement.chargeId,
                feature: settlement.feature,
                complexity: settlement.complexity,
                chargedPct: settlement.chargedPct,
                balanceBefore: settlement.balanceBefore,
                balanceAfter: settlement.balanceAfter,
            };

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
                    isActive: false,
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
