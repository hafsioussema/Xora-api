import {
    Controller,
    Get,
    Post,
    Delete,
    Patch,
    Body,
    Param,
    Query,
    UseGuards,
    Request,
    BadRequestException,
    UseInterceptors,
    UploadedFile,
    HttpException,
    HttpStatus,
} from '@nestjs/common';
import { createHash } from 'crypto';
import { FileInterceptor } from '@nestjs/platform-express';
import { ApiTags, ApiOperation, ApiResponse, ApiBearerAuth, ApiParam, ApiQuery, ApiConsumes } from '@nestjs/swagger';
import { WorkflowsService } from './workflows.service';
import { N8nService } from './services/n8n.service';
import { SpeechToTextService } from './services/speech-to-text.service';
import { WorkflowAnalyzerService } from './services/workflow-analyzer.service';
import { CreateWorkflowDto } from './dto/create-workflow.dto';
import { SaveWorkflowVersionDto } from './dto/save-workflow-version.dto';
import { WorkflowAssistantApplyDto, WorkflowAssistantMessageDto } from './dto/workflow-assistant.dto';
import { JwtAuthGuard } from '../auth/guards/jwt-auth.guard';
import { Workflow } from './schemas/workflow.schema';
import { PctBillingService } from '../billing/pct-billing.service';

@ApiTags('Workflows')
@Controller('workflows')
@UseGuards(JwtAuthGuard)
export class WorkflowsController {
    constructor(
        private readonly workflowsService: WorkflowsService,
        private readonly n8nService: N8nService,
        private readonly speechToTextService: SpeechToTextService,
        private readonly workflowAnalyzerService: WorkflowAnalyzerService,
        private readonly pctBillingService: PctBillingService,
    ) { }

    // ════════════════════════════════════════════════════
    //  CRUD
    // ════════════════════════════════════════════════════

    private resolveIdempotencyKey(req: any, userId: string, payload: any): string {
        const key = req?.headers?.['x-idempotency-key'];
        if (key && typeof key === 'string') return key;
        const hash = createHash('sha256').update(userId + JSON.stringify(payload || {})).digest('hex');
        return `auto-${hash}`;
    }

    @Post()
    @ApiBearerAuth('JWT')
    @ApiOperation({ summary: 'Create a new workflow and deploy to n8n' })
    @ApiResponse({ status: 201, description: 'Workflow created and deployed', type: Workflow })
    create(@Body() createWorkflowDto: CreateWorkflowDto, @Request() req) {
        return this.workflowsService.create(createWorkflowDto, req.user.userId);
    }

    @Get()
    @ApiBearerAuth('JWT')
    @ApiOperation({ summary: 'List all workflows for the authenticated user' })
    @ApiQuery({ name: 'withStats', required: false, type: Boolean, description: 'Include execution stats' })
    @ApiResponse({ status: 200, description: 'Array of user workflows', type: [Workflow] })
    findAll(@Request() req, @Query('withStats') withStats: string) {
        return this.workflowsService.findAll(req.user.userId, withStats === 'true');
    }

    @Get('templates')
    @ApiOperation({ summary: 'Get available workflow templates' })
    @ApiResponse({
        status: 200,
        description: 'Template configuration',
        schema: {
            example: {
                templates: {
                    telegram: [
                        {
                            id: 'telegram-intelligent',
                            name: 'AI Assistant',
                            description: 'Bot avec mémoire',
                            icon: '🤖',
                            variables: { BOT_NAME: 'required' },
                            configFields: []
                        }
                    ]
                }
            }
        }
    })
    getTemplates() {
        return this.n8nService.getAvailableTemplates();
    }

    @Get('summary-stats')
    @ApiBearerAuth('JWT')
    @ApiOperation({ summary: 'Get aggregated summary stats for all user workflows' })
    @ApiResponse({
        status: 200,
        description: 'Aggregated summary stats',
        schema: {
            example: {
                activeAgents: 5,
                totalRuns: 120,
                uptime: 98,
                contractsGenerated: 0,
                apiCallsToday: 0
            }
        }
    })
    getSummaryStats(@Request() req) {
        return this.workflowsService.getSummaryStats(req.user.userId);
    }

    @Get(':id')
    @ApiBearerAuth('JWT')
    @ApiOperation({ summary: 'Get a single workflow by ID' })
    @ApiParam({ name: 'id', description: 'MongoDB Workflow ID' })
    @ApiResponse({ status: 200, description: 'Workflow details', type: Workflow })
    @ApiResponse({ status: 404, description: 'Workflow not found' })
    findOne(@Param('id') id: string, @Request() req) {
        return this.workflowsService.findOne(id, req.user.userId);
    }

    @Delete(':id')
    @ApiBearerAuth('JWT')
    @ApiOperation({ summary: 'Delete a workflow from both DB and n8n' })
    @ApiParam({ name: 'id', description: 'MongoDB Workflow ID' })
    @ApiResponse({ status: 200, description: 'Workflow deleted' })
    @ApiResponse({ status: 404, description: 'Workflow not found' })
    remove(@Param('id') id: string, @Request() req) {
        return this.workflowsService.remove(id, req.user.userId);
    }

    // ════════════════════════════════════════════════════
    //  SYNC
    // ════════════════════════════════════════════════════

    @Post('sync')
    @ApiBearerAuth('JWT')
    @ApiOperation({
        summary: 'Bidirectional sync between DB and n8n',
        description: 'Imports missing n8n workflows to DB, re-deploys DB-only workflows to n8n, and updates existing ones.',
    })
    @ApiResponse({
        status: 200,
        description: 'Sync stats',
        schema: {
            example: {
                imported: 2,
                redeployed: 1,
                updated: 5,
                errors: []
            }
        }
    })
    syncWithN8n(@Request() req) {
        return this.workflowsService.syncWithN8n(req.user.userId);
    }

    @Post(':id/sync/n8n')
    @ApiBearerAuth('JWT')
    @ApiOperation({
        summary: 'Sync a single workflow JSON and status actively from n8n to DB',
        description: 'Updates the MongoDB workflow item with the latest nodes and connections from n8n.',
    })
    @ApiParam({ name: 'id', description: 'MongoDB Workflow ID' })
    @ApiResponse({ status: 200, description: 'Workflow successfully synced', type: Workflow })
    syncSingleFromN8n(@Param('id') id: string, @Request() req) {
        return this.workflowsService.syncSingleWorkflowFromN8n(id, req.user.userId);
    }

    // ════════════════════════════════════════════════════
    //  EXECUTIONS
    // ════════════════════════════════════════════════════

    @Get(':id/executions')
    @ApiBearerAuth('JWT')
    @ApiOperation({ summary: 'Get execution history for a workflow' })
    @ApiParam({ name: 'id', description: 'MongoDB Workflow ID' })
    @ApiQuery({ name: 'limit', required: false, description: 'Max results (default 20)' })
    @ApiResponse({
        status: 200,
        description: 'Execution history',
        schema: {
            example: [
                {
                    id: '12345',
                    status: 'success',
                    startedAt: '2024-02-14T10:00:00Z',
                    stoppedAt: '2024-02-14T10:00:05Z',
                    mode: 'webhook'
                }
            ]
        }
    })
    getExecutions(
        @Param('id') id: string,
        @Query('limit') limit: string,
        @Request() req,
    ) {
        return this.workflowsService.getExecutions(id, req.user.userId, limit ? parseInt(limit, 10) : 20);
    }



    @Get(':id/stats')
    @ApiBearerAuth('JWT')
    @ApiOperation({ summary: 'Get aggregated stats for a workflow' })
    @ApiParam({ name: 'id', description: 'MongoDB Workflow ID' })
    @ApiQuery({ name: 'range', required: false, enum: ['24h', '7d'], description: 'Time range for trends' })
    @ApiResponse({
        status: 200,
        description: 'Aggregated stats',
        schema: {
            example: {
                total: 150,
                success: 145,
                error: 5,
                successRate: '96.67%',
                lastExecution: '2024-02-14T10:00:00Z'
            }
        }
    })
    getStats(
        @Param('id') id: string,
        @Query('range') range: string,
        @Request() req
    ) {
        return this.workflowsService.getWorkflowStats(id, req.user.userId, range || '24h');
    }

    // ════════════════════════════════════════════════════
    //  ACTIVATE / DEACTIVATE
    // ════════════════════════════════════════════════════

    @Patch(':id/activate')
    @ApiBearerAuth('JWT')
    @ApiOperation({ summary: 'Activate a workflow in n8n' })
    @ApiParam({ name: 'id', description: 'MongoDB Workflow ID' })
    @ApiResponse({ status: 200, description: 'Workflow activated' })
    activate(@Param('id') id: string, @Request() req) {
        return this.workflowsService.toggleActive(id, req.user.userId, true);
    }

    @Patch(':id/deactivate')
    @ApiBearerAuth('JWT')
    @ApiOperation({ summary: 'Deactivate a workflow in n8n' })
    @ApiParam({ name: 'id', description: 'MongoDB Workflow ID' })
    @ApiResponse({ status: 200, description: 'Workflow deactivated' })
    deactivate(@Param('id') id: string, @Request() req) {
        return this.workflowsService.toggleActive(id, req.user.userId, false);
    }

    // ════════════════════════════════════════════════════
    //  CREDENTIALS
    // ════════════════════════════════════════════════════

    @Get('n8n/credentials')
    @ApiBearerAuth('JWT')
    @ApiOperation({ summary: 'List all n8n credentials' })
    @ApiResponse({
        status: 200,
        description: 'Array of credential objects',
        schema: {
            example: [
                {
                    id: 'DtSRE...',
                    name: 'Google Sheets (User 123)',
                    type: 'googleSheetsOAuth2Api'
                }
            ]
        }
    })
    listCredentials(@Request() req) {
        return this.workflowsService.getUserCredentials(req.user.userId);
    }

    @Delete('n8n/credentials/:credentialId')
    @ApiBearerAuth('JWT')
    @ApiOperation({ summary: 'Delete an n8n credential' })
    @ApiParam({ name: 'credentialId', description: 'n8n credential ID' })
    @ApiResponse({ status: 200, description: 'Credential deleted' })
    deleteCredential(@Param('credentialId') credentialId: string) {
        return this.n8nService.deleteCredential(credentialId);
    }

    @Get(':id/assistant/thread')
    @ApiBearerAuth('JWT')
    @ApiOperation({ summary: 'Get workflow assistant conversation thread' })
    @ApiParam({ name: 'id', description: 'MongoDB Workflow ID' })
    async getAssistantThread(
        @Param('id') id: string,
        @Request() req,
    ) {
        const userId = req?.user?.userId;
        if (!userId) {
            throw new HttpException('User not authenticated', HttpStatus.UNAUTHORIZED);
        }

        const thread = await this.workflowsService.getAssistantThread(id, userId);
        return {
            success: true,
            ...thread,
        };
    }

    @Post(':id/assistant/message')
    @ApiBearerAuth('JWT')
    @ApiOperation({ summary: 'Send a workflow assistant message (clarification-first)' })
    @ApiParam({ name: 'id', description: 'MongoDB Workflow ID' })
    async sendAssistantMessage(
        @Param('id') id: string,
        @Body() body: WorkflowAssistantMessageDto,
        @Request() req,
    ) {
        const userId = req?.user?.userId;
        if (!userId) {
            throw new HttpException('User not authenticated', HttpStatus.UNAUTHORIZED);
        }

        return this.workflowsService.sendAssistantMessage(id, userId, body.message);
    }

    @Post(':id/assistant/apply')
    @ApiBearerAuth('JWT')
    @ApiOperation({ summary: 'Apply workflow assistant changes (PCTT charged only on apply after 3+ messages/day)' })
    @ApiParam({ name: 'id', description: 'MongoDB Workflow ID' })
    async applyAssistantChanges(
        @Param('id') id: string,
        @Body() body: WorkflowAssistantApplyDto,
        @Request() req,
    ) {
        const userId = req?.user?.userId;
        if (!userId) {
            throw new HttpException('User not authenticated', HttpStatus.UNAUTHORIZED);
        }

        const threadBefore = await this.workflowsService.getAssistantThread(id, userId);
        const instruction = (body?.instruction || threadBefore.pendingInstruction || '').trim();
        if (!instruction) {
            throw new BadRequestException('No pending instruction to apply');
        }

        const shouldCharge = threadBefore.usage.todayUserMessages > threadBefore.usage.freeDailyLimit;

        let estimate: ReturnType<PctBillingService['estimate']> | null = null;
        if (shouldCharge) {
            estimate = this.pctBillingService.estimate('workflow-ai-edit', instruction);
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
        }

        const result = await this.workflowsService.applyAssistantChanges(id, userId, body?.instruction);

        if (!shouldCharge || !estimate) {
            return {
                ...result,
                billing: {
                    charged: false,
                    waived: true,
                    reason: 'free-daily-assistant-messages',
                    threshold: threadBefore.usage.freeDailyLimit,
                    todayUserMessages: threadBefore.usage.todayUserMessages,
                },
            };
        }

        const settlement = await this.pctBillingService.settleCharge(userId, estimate);
        if (!settlement) {
            throw new HttpException(
                {
                    statusCode: HttpStatus.CONFLICT,
                    message: 'Assistant apply succeeded but payment settlement failed',
                    code: 'PARTIAL_SUCCESS_PAYMENT_FAILED',
                },
                HttpStatus.CONFLICT,
            );
        }

        return {
            ...result,
            billing: {
                charged: true,
                chargeId: settlement.chargeId,
                feature: settlement.feature,
                complexity: settlement.complexity,
                chargedPct: settlement.chargedPct,
                balanceBefore: settlement.balanceBefore,
                balanceAfter: settlement.balanceAfter,
                threshold: threadBefore.usage.freeDailyLimit,
                todayUserMessages: threadBefore.usage.todayUserMessages,
            },
        };
    }

    @Post(':id/ai-edit')
    @ApiBearerAuth('JWT')
    @ApiOperation({ summary: 'Edit workflow with natural language using AI' })
    @ApiParam({ name: 'id', description: 'MongoDB Workflow ID' })
    async editWithAi(
        @Param('id') id: string,
        @Body() body: { instruction: string; forceApply?: boolean },
        @Request() req,
    ) {
        if (!body?.instruction?.trim()) {
            throw new BadRequestException('instruction is required');
        }

        const userId = req?.user?.userId;
        if (!userId) {
            throw new HttpException('User not authenticated', HttpStatus.UNAUTHORIZED);
        }

        const estimate = this.pctBillingService.estimate('workflow-ai-edit', body.instruction);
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

        const result = await this.workflowsService.editWorkflowWithAi(
            id,
            userId,
            body.instruction,
            !!body.forceApply,
        );

        const idempotencyKey = this.resolveIdempotencyKey(req, userId, { workflowId: id, instruction: body.instruction });
        const settlement = await this.pctBillingService.settleCharge(userId, estimate, idempotencyKey);
        if (!settlement) {
            throw new HttpException(
                {
                    statusCode: HttpStatus.CONFLICT,
                    message: 'AI edit succeeded but payment settlement failed',
                    code: 'PARTIAL_SUCCESS_PAYMENT_FAILED',
                },
                HttpStatus.CONFLICT,
            );
        }

        return {
            ...result,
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
    }

    @Get(':id/ai-edit/estimate')
    @ApiBearerAuth('JWT')
    @ApiOperation({ summary: 'Estimate PCTT cost for workflow AI edit' })
    @ApiResponse({ status: 200, description: 'Estimated AI edit cost and affordability' })
    @ApiParam({ name: 'id', description: 'MongoDB Workflow ID' })
    async estimateWorkflowAiEditCost(
        @Param('id') workflowId: string,
        @Query('instruction') instruction: string,
        @Request() req,
    ) {
        try {
            const userId = req?.user?.userId;
            if (!userId) {
                throw new HttpException('User not authenticated', HttpStatus.UNAUTHORIZED);
            }

            const workflow = await this.workflowsService.findOne(workflowId, userId);
            if (!workflow) {
                throw new BadRequestException('Workflow not found');
            }

            const estimate = this.pctBillingService.estimate('workflow-ai-edit', instruction || '');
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
        } catch (error: any) {
            throw new HttpException(
                error.message || 'Failed to estimate workflow AI edit cost',
                HttpStatus.BAD_REQUEST,
            );
        }
    }

    @Post('voice/transcribe')
    @ApiBearerAuth('JWT')
    @ApiOperation({ summary: 'Transcribe voice command to text using Groq Whisper' })
    @ApiConsumes('multipart/form-data')
    @ApiResponse({ status: 200, description: 'Audio transcribed successfully', schema: { example: { text: 'Add a delay node' } } })
    @ApiResponse({ status: 400, description: 'No audio file provided' })
    @UseInterceptors(FileInterceptor('audio'))
    async transcribeVoiceCommand(
        @UploadedFile() file: Express.Multer.File,
        @Request() req,
    ) {
        if (!file) {
            throw new BadRequestException('audio file is required');
        }

        try {
            const transcribedText = await this.speechToTextService.transcribeAudio(
                file.buffer,
                file.originalname,
            );
            return {
                success: true,
                text: transcribedText,
            };
        } catch (error: any) {
            throw new HttpException(
                `Transcription failed: ${error.message}`,
                HttpStatus.BAD_REQUEST,
            );
        }
    }

    // ════════════════════════════════════════════════════
    // WORKFLOW ANALYSIS & OPTIMIZATION
    // ════════════════════════════════════════════════════

    @Post(':id/analyze')
    @ApiBearerAuth('JWT')
    @ApiOperation({ summary: 'Analyze workflow and generate optimization recommendations' })
    @ApiResponse({ status: 200, description: 'Analysis complete with recommendations' })
    @ApiResponse({ status: 404, description: 'Workflow not found' })
    @ApiParam({ name: 'id', description: 'MongoDB Workflow ID' })
    async analyzeWorkflow(
        @Param('id') workflowId: string,
        @Request() req,
    ) {
        try {
            const userId = req?.user?.userId;
            if (!userId) {
                throw new HttpException('User not authenticated', HttpStatus.UNAUTHORIZED);
            }

            // Fetch workflow
            const workflow = await this.workflowsService.findOne(workflowId, userId);
            if (!workflow) {
                throw new BadRequestException('Workflow not found');
            }

            const estimateSignal = `${workflow?.name || ''}\n${workflow?.description || ''}`;
            const estimate = this.pctBillingService.estimate('workflow-analysis', estimateSignal);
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

            // Fetch n8n workflow data
            const n8nWorkflow = await this.n8nService.getWorkflow(workflow.n8nWorkflowId);
            if (!n8nWorkflow) {
                throw new BadRequestException('N8N workflow not found');
            }

            // Fetch n8n documentation (from RAG or cache)
            // For now, use a basic documentation snippet
            const documentation = 'n8n is a workflow automation platform with 200+ integrations. Best practices: error handling, batching API calls, caching data, monitoring performance.';

            // Run analysis
            const analysis = await this.workflowAnalyzerService.analyzeWorkflow(
                n8nWorkflow,
                documentation,
                userId,
            );

            const idempotencyKey = this.resolveIdempotencyKey(req, userId, { workflowId });
            const settlement = await this.pctBillingService.settleCharge(userId, estimate, idempotencyKey);
            if (!settlement) {
                throw new HttpException(
                    {
                        statusCode: HttpStatus.CONFLICT,
                        message: 'Workflow analysis succeeded but payment settlement failed',
                        code: 'PARTIAL_SUCCESS_PAYMENT_FAILED',
                    },
                    HttpStatus.CONFLICT,
                );
            }

            return {
                success: true,
                data: analysis,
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
        } catch (error: any) {
            throw new HttpException(
                error.message || 'Failed to analyze workflow',
                HttpStatus.BAD_REQUEST,
            );
        }
    }

    @Get(':id/analyze/estimate')
    @ApiBearerAuth('JWT')
    @ApiOperation({ summary: 'Estimate PCTT cost for workflow analysis' })
    @ApiResponse({ status: 200, description: 'Estimated analysis cost and affordability' })
    @ApiParam({ name: 'id', description: 'MongoDB Workflow ID' })
    async estimateWorkflowAnalysisCost(
        @Param('id') workflowId: string,
        @Request() req,
    ) {
        try {
            const userId = req?.user?.userId;
            if (!userId) {
                throw new HttpException('User not authenticated', HttpStatus.UNAUTHORIZED);
            }

            const workflow = await this.workflowsService.findOne(workflowId, userId);
            if (!workflow) {
                throw new BadRequestException('Workflow not found');
            }

            const estimateSignal = `${workflow?.name || ''}\n${workflow?.description || ''}`;
            const estimate = this.pctBillingService.estimate('workflow-analysis', estimateSignal);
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
        } catch (error: any) {
            throw new HttpException(
                error.message || 'Failed to estimate workflow analysis cost',
                HttpStatus.BAD_REQUEST,
            );
        }
    }

    // ════════════════════════════════════════════════════
    //  WORKFLOW VERSIONING
    // ════════════════════════════════════════════════════

    @Post(':id/versions')
    @ApiBearerAuth('JWT')
    @ApiOperation({ summary: 'Save a new version of the workflow' })
    @ApiResponse({ status: 201, description: 'Version saved successfully', type: Workflow })
    @ApiParam({ name: 'id', description: 'MongoDB Workflow ID' })
    async saveVersion(
        @Param('id') workflowId: string,
        @Body() saveVersionDto: SaveWorkflowVersionDto,
        @Request() req,
    ) {
        try {
            const result = await this.workflowsService.saveVersion(
                workflowId,
                req.user.userId,
                saveVersionDto.workflowSnapshot,
                saveVersionDto.message || 'Workflow snapshot',
                saveVersionDto.type || 'minor',
            );

            return {
                success: true,
                message: 'Version saved successfully',
                workflow: result,
            };
        } catch (error: any) {
            throw new HttpException(
                error.message || 'Failed to save version',
                error.status || HttpStatus.BAD_REQUEST,
            );
        }
    }

    @Get(':id/versions')
    @ApiBearerAuth('JWT')
    @ApiOperation({ summary: 'Get version history of a workflow' })
    @ApiResponse({ status: 200, description: 'Version history retrieved' })
    @ApiParam({ name: 'id', description: 'MongoDB Workflow ID' })
    async getVersionHistory(
        @Param('id') workflowId: string,
        @Request() req,
    ) {
        try {
            const result = await this.workflowsService.getVersionHistory(workflowId, req.user.userId);

            return {
                success: true,
                data: result,
            };
        } catch (error: any) {
            throw new HttpException(
                error.message || 'Failed to retrieve version history',
                error.status || HttpStatus.NOT_FOUND,
            );
        }
    }

    @Get(':id/versions/:versionId')
    @ApiBearerAuth('JWT')
    @ApiOperation({ summary: 'Get a specific workflow version' })
    @ApiResponse({ status: 200, description: 'Version retrieved' })
    @ApiParam({ name: 'id', description: 'MongoDB Workflow ID' })
    @ApiParam({ name: 'versionId', description: 'Version ID' })
    async getSpecificVersion(
        @Param('id') workflowId: string,
        @Param('versionId') versionId: string,
        @Request() req,
    ) {
        try {
            const result = await this.workflowsService.getSpecificVersion(
                workflowId,
                versionId,
                req.user.userId,
            );

            return {
                success: true,
                data: result,
            };
        } catch (error: any) {
            throw new HttpException(
                error.message || 'Failed to retrieve version',
                error.status || HttpStatus.NOT_FOUND,
            );
        }
    }

    @Post(':id/versions/:versionId/restore')
    @ApiBearerAuth('JWT')
    @ApiOperation({ summary: 'Restore a workflow to a previous version (non-destructive)' })
    @ApiResponse({ status: 200, description: 'Version restored successfully', type: Workflow })
    @ApiParam({ name: 'id', description: 'MongoDB Workflow ID' })
    @ApiParam({ name: 'versionId', description: 'Version ID to restore' })
    async restoreVersion(
        @Param('id') workflowId: string,
        @Param('versionId') versionId: string,
        @Request() req,
    ) {
        try {
            const result = await this.workflowsService.restoreVersion(workflowId, versionId, req.user.userId);

            return {
                success: true,
                message: 'Version restored successfully',
                workflow: result,
            };
        } catch (error: any) {
            throw new HttpException(
                error.message || 'Failed to restore version',
                error.status || HttpStatus.BAD_REQUEST,
            );
        }
    }

    @Get(':id/versions/:versionId1/:versionId2/diff')
    @ApiBearerAuth('JWT')
    @ApiOperation({ summary: 'Compare two versions of a workflow' })
    @ApiResponse({ status: 200, description: 'Version comparison retrieved' })
    @ApiParam({ name: 'id', description: 'MongoDB Workflow ID' })
    @ApiParam({ name: 'versionId1', description: 'First version ID' })
    @ApiParam({ name: 'versionId2', description: 'Second version ID' })
    async compareVersions(
        @Param('id') workflowId: string,
        @Param('versionId1') versionId1: string,
        @Param('versionId2') versionId2: string,
        @Request() req,
    ) {
        try {
            const result = await this.workflowsService.compareVersions(
                workflowId,
                versionId1,
                versionId2,
                req.user.userId,
            );

            return {
                success: true,
                data: result,
            };
        } catch (error: any) {
            throw new HttpException(
                error.message || 'Failed to compare versions',
                error.status || HttpStatus.BAD_REQUEST,
            );
        }
    }
}
