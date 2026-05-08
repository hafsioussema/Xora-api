import { Injectable, Logger, HttpException, HttpStatus } from '@nestjs/common';
import { ConfigService } from '@nestjs/config';
import { InjectModel } from '@nestjs/mongoose';
import { Model } from 'mongoose';
import { Workflow, WorkflowDocument } from './schemas/workflow.schema';
import { User, UserDocument } from '../users/schemas/user.schema';
import { CreateWorkflowDto } from './dto/create-workflow.dto';
import { TelegramAdapter } from './adapters/platforms/telegram.adapter';
import { N8nService } from './services/n8n.service';
import { EditorSessionService } from './services/editor-session.service';
import { TwilioService } from './services/twilio.service';
import { DiscordService } from './services/discord.service';
import { GoogleOAuthService } from './services/google-oauth.service';
import { AIWorkflowOrchestratorService } from '../ai/services/ai-workflow-orchestrator.service';
import { randomUUID } from 'crypto';

const WORKFLOW_ASSISTANT_FREE_MESSAGES_PER_DAY = 3;

type WorkflowAssistantMessageType = 'message' | 'clarification' | 'proposal' | 'status';

type WorkflowObjectIdLike = {
    _id?: { toString?: () => string } | string;
};

export interface WorkflowAssistantMessageView {
    id: string;
    role: 'user' | 'assistant';
    content: string;
    type: WorkflowAssistantMessageType;
    createdAt: string;
}

export interface WorkflowAssistantUsage {
    todayUserMessages: number;
    freeDailyLimit: number;
    willChargeOnApply: boolean;
}

export interface WorkflowAssistantThreadPayload {
    workflowId: string;
    readyToApply: boolean;
    pendingInstruction?: string | null;
    pendingSuggestion?: string | null;
    messages: WorkflowAssistantMessageView[];
    usage: WorkflowAssistantUsage;
}

export interface WorkflowAssistantMessageResult {
    success: boolean;
    assistantMessage: WorkflowAssistantMessageView;
    thread: WorkflowAssistantThreadPayload;
}

export interface WorkflowAssistantApplyResult {
    success: boolean;
    message: string;
    workflow: any;
    appliedInstruction: string;
    thread: WorkflowAssistantThreadPayload;
}

@Injectable()
export class WorkflowsService {
    private readonly logger = new Logger(WorkflowsService.name);

    constructor(
        @InjectModel(Workflow.name) private workflowModel: Model<WorkflowDocument>,
        @InjectModel(User.name) private userModel: Model<UserDocument>,
        private telegramAdapter: TelegramAdapter,
        private n8nService: N8nService,
        private twilioService: TwilioService,
        private discordService: DiscordService,
        private googleOAuthService: GoogleOAuthService,
        private configService: ConfigService,
        private orchestratorService: AIWorkflowOrchestratorService,
        private editorSessionService: EditorSessionService,
    ) { }

    async create(createWorkflowDto: CreateWorkflowDto, userId: string): Promise<Workflow> {
        this.logger.log('Creating new workflow', { userId });

        const user = await this.userModel.findById(userId);
        const googleSheetsCredId = user?.n8nCredentials?.googleSheetsOAuth2Api || user?.googleTokens?.n8nCredentialId;
        const gmailCredId = user?.n8nCredentials?.gmailOAuth2;
        const googleCalendarCredId = user?.n8nCredentials?.googleCalendarOAuth2Api || googleSheetsCredId;

        let metadata = { ...createWorkflowDto.metadata };
        const isManualMode = createWorkflowDto.triggerType === 'manual';
        let googleSheetId = metadata.googleSheetId || metadata.GOOGLE_SHEET_ID;
        let sheetName = metadata.SHEET_NAME || metadata.sheetName || 'Sheet1';

        if (googleSheetsCredId && !googleSheetId) {
            const templateId = createWorkflowDto.templateId;
            let headers: string[] = [];
            let sheetTitle = `${createWorkflowDto.name} Data`;

            if (templateId === 'telegram-faq' || templateId === 'whatsapp-faq' || templateId === 'discord-faq') {
                headers = ['Question', 'Answer', 'Timestamp', 'User'];
            } else if (templateId === 'telegram-lead-collector' || templateId === 'whatsapp-lead-collector' || templateId === 'discord-lead-collector') {
                headers = ['Timestamp', 'Name', 'Email', 'Phone', 'Answer1', 'Answer2', 'Status'];
            } else if (templateId === 'telegram-appointment' || templateId === 'whatsapp-appointment' || templateId === 'discord-appointment') {
                metadata.GOOGLE_CALENDAR_ID = metadata.GOOGLE_CALENDAR_ID || metadata.googleCalendarId || 'primary';
                metadata.GOOGLE_CALENDAR_CREDENTIAL_ID = googleCalendarCredId;
            }

            if (headers.length > 0) {
                try {
                    const sheetResult = await this.googleOAuthService.createSpreadsheet(userId, sheetTitle, headers);
                    googleSheetId = sheetResult.spreadsheetId;
                    sheetName = sheetResult.sheetName;
                    metadata.googleSheetId = googleSheetId;
                    metadata.GOOGLE_SHEET_ID = googleSheetId;
                    metadata.SHEET_NAME = sheetName;
                } catch (error) {
                    this.logger.error(`Automated sheet creation failed: ${error.message}`);
                    if (error.message?.includes('re-authenticate') || error.message?.includes('invalid_grant')) {
                        throw new HttpException(
                            'Google account token expired. Please reconnect your Google account in the workflow creation form.',
                            HttpStatus.BAD_REQUEST,
                        );
                    }
                    throw new HttpException(
                        `Failed to create Google Sheet: ${error.message}`,
                        HttpStatus.BAD_REQUEST,
                    );
                }
            }
        }

        if (metadata.googleSheetId && !metadata.GOOGLE_SHEET_ID) metadata.GOOGLE_SHEET_ID = metadata.googleSheetId;
        if (!metadata.SHEET_NAME) metadata.SHEET_NAME = sheetName;

        if (createWorkflowDto.triggerType === 'telegram') {
            const token = metadata?.telegramBotToken;
            if (!token) throw new Error('Telegram Bot Token is required for Telegram workflows');
            await this.telegramAdapter.getMe(token);
        } else if (createWorkflowDto.triggerType === 'whatsapp') {
            const sid = metadata?.twilioAccountSid || metadata?.TWILIO_ACCOUNT_SID;
            const auth = metadata?.twilioAuthToken || metadata?.TWILIO_AUTH_TOKEN;
            const waNumber = metadata?.whatsappNumber || metadata?.WHATSAPP_NUMBER;
            if (!sid || !auth) throw new Error('Twilio Account SID and Auth Token are required for WhatsApp workflows');
            if (!waNumber) throw new Error('WhatsApp phone number is required');
        } else if (createWorkflowDto.triggerType === 'discord') {
            const token = metadata?.botToken || metadata?.BOT_TOKEN || metadata?.discordBotToken;
            const appId = metadata?.applicationId || metadata?.APPLICATION_ID || metadata?.discordApplicationId;
            const publicKey = metadata?.discordPublicKey || metadata?.publicKey || metadata?.PUBLIC_KEY;

            if (!token) throw new Error('Discord Bot Token is required for Discord workflows');
            if (!appId) throw new Error('Discord Application ID is required');
            if (!publicKey) throw new Error('Discord Public Key is required for Signature Verification');

            const isValid = await this.discordService.validateBotToken(token);
            if (!isValid) throw new HttpException('Invalid Discord bot token', HttpStatus.BAD_REQUEST);

            const botInfo = await this.discordService.getBotInfo(token);

            // Register /chat slash command for the interactions endpoint to work
            await this.discordService.registerChatCommand(appId, token);

            const inviteUrl = this.discordService.generateInviteUrl(appId);

            const discordCredId = await this.discordService.createDiscordCredential(
                token,
                `Discord - ${createWorkflowDto.name} - ${Date.now()}`
            );

            metadata = {
                ...metadata,
                BOT_TOKEN: token,
                APPLICATION_ID: appId,
                PUBLIC_KEY: publicKey,
                DISCORD_CREDENTIAL_ID: discordCredId,
                _botInfo: botInfo,
                _inviteUrl: inviteUrl
            };
        }

        try {
            const prompt = metadata?.prompt || 'A helpful assistant';
            const telegramToken = metadata?.telegramBotToken || metadata?.botToken || '';
            const webhookId = randomUUID();
            const templateIdToUse = createWorkflowDto.templateId || (isManualMode ? 'manual' : 'telegram-intelligent');

            // Merge webhookId into metadata so n8n.service uses it and we can save it
            metadata = { ...metadata, WEBHOOK_ID: webhookId };

            const result = await this.n8nService.createAndDeploy(
                createWorkflowDto.name,
                prompt,
                telegramToken,
                templateIdToUse,
                { ...metadata, googleSheetsCredId, gmailCredId, googleCalendarCredId },
            );

            const persistedWorkflowJson =
                result?.n8nWorkflowJson &&
                    typeof result.n8nWorkflowJson === 'object' &&
                    !Array.isArray(result.n8nWorkflowJson)
                    ? {
                        name:
                            typeof result.n8nWorkflowJson.name === 'string' && result.n8nWorkflowJson.name.trim().length > 0
                                ? result.n8nWorkflowJson.name
                                : createWorkflowDto.name,
                        nodes: Array.isArray(result.n8nWorkflowJson.nodes)
                            ? result.n8nWorkflowJson.nodes
                            : [],
                        connections:
                            result.n8nWorkflowJson.connections &&
                                typeof result.n8nWorkflowJson.connections === 'object' &&
                                !Array.isArray(result.n8nWorkflowJson.connections)
                                ? result.n8nWorkflowJson.connections
                                : {},
                        settings:
                            result.n8nWorkflowJson.settings &&
                                typeof result.n8nWorkflowJson.settings === 'object' &&
                                !Array.isArray(result.n8nWorkflowJson.settings)
                                ? result.n8nWorkflowJson.settings
                                : {},
                    }
                    : {
                        name: createWorkflowDto.name,
                        nodes: [],
                        connections: {},
                        settings: {},
                    };

            this.logger.log(
                `Persisting workflow ${createWorkflowDto.name} with nodes=${persistedWorkflowJson.nodes.length} connections=${Object.keys(persistedWorkflowJson.connections).length}`,
            );

            const createdWorkflow = new this.workflowModel({
                ...createWorkflowDto,
                userId,
                n8nWorkflowId: result.n8nWorkflowId,
                n8nActive: result.n8nActive,
                n8nWorkflowJson: persistedWorkflowJson,
                templateId: createWorkflowDto.templateId,
                metadata, // Save the updated metadata with WEBHOOK_ID
                webhookConfigStatus: 'pending'
            });
            const savedWorkflow = await createdWorkflow.save();

            // WhatsApp Webhook Auto-Configuration (Non-blocking)
            if (createWorkflowDto.triggerType === 'whatsapp') {
                const sid = metadata?.twilioAccountSid || metadata?.TWILIO_ACCOUNT_SID;
                const auth = metadata?.twilioAuthToken || metadata?.TWILIO_AUTH_TOKEN;
                const waNumber = metadata?.whatsappNumber || metadata?.WHATSAPP_NUMBER;

                try {
                    if (waNumber.includes('14155238886')) {
                        // Twilio Sandbox cannot be auto-configured
                        this.logger.log('Twilio Sandbox detected, auto-config skipped.');
                        savedWorkflow.webhookConfigStatus = 'sandbox';
                    } else {
                        // 1. Find the Phone Number SID
                        const phoneSid = await this.twilioService.getPhoneNumberSid(sid, auth, waNumber);

                        if (phoneSid) {
                            // 2. Construct webhook URL (Prioritize WEBHOOK_URL from .env)
                            const baseUrl = process.env.WEBHOOK_URL || process.env.N8N_WEBHOOK_URL || process.env.N8N_EXTERNAL_URL || 'http://localhost:5678';
                            // Ensure no trailing slash for consistency
                            const normalizedBaseUrl = baseUrl.endsWith('/') ? baseUrl.slice(0, -1) : baseUrl;
                            // n8n generic webhook path format
                            const webhookUrl = `${normalizedBaseUrl}/webhook/webhook-${webhookId}`;

                            // 3. Configure it
                            await this.twilioService.configureIncomingWebhook(sid, auth, phoneSid, webhookUrl);

                            savedWorkflow.webhookConfigStatus = 'success';
                            this.logger.log(`Successfully auto-configured Twilio webhook for workflow ${savedWorkflow._id}`);
                        } else {
                            this.logger.warn(`Could not find Phone SID for number ${waNumber}`);
                            savedWorkflow.webhookConfigStatus = 'failed';
                        }
                    }
                } catch (configError: any) {
                    this.logger.error(`Failed to auto-configure Twilio webhook: ${configError.message}`);
                    savedWorkflow.webhookConfigStatus = 'failed';
                }

                // Save the updated status
                await savedWorkflow.save();
            }

            // Add the new workflow to the user's editor session(s)
            const allowedWorkflowId = savedWorkflow.n8nWorkflowId
                ? String(savedWorkflow.n8nWorkflowId)
                : (savedWorkflow as WorkflowObjectIdLike)?._id &&
                  typeof (savedWorkflow as WorkflowObjectIdLike)._id === 'object' &&
                  typeof (savedWorkflow as WorkflowObjectIdLike)._id?.toString === 'function'
                    ? (savedWorkflow as WorkflowObjectIdLike)._id.toString()
                    : String((savedWorkflow as WorkflowObjectIdLike)?._id || '');

            if (!allowedWorkflowId) {
                this.logger.warn(`Unable to resolve workflow id for session update (userId=${userId})`);
                return savedWorkflow;
            }

            await this.editorSessionService.addWorkflowToUserSessions(userId, allowedWorkflowId);

            return savedWorkflow;
        } catch (error: any) {
            this.logger.error('Failed to deploy n8n workflow', error?.message);
            throw new HttpException(
                error.response?.data || error.message || 'Unknown n8n error',
                HttpStatus.INTERNAL_SERVER_ERROR,
            );
        }
    }

    async findAll(userId: string, withStats = false): Promise<any[]> {
        const workflows = await this.workflowModel.find({ userId }).sort({ createdAt: -1 }).exec();

        if (!withStats) {
            return workflows;
        }

        // Enrich with stats if requested
        return Promise.all(workflows.map(async (wf) => {
            let stats = { total: 0, success: 0, successRate: 0 };
            try {
                const s = await this.getWorkflowStats(wf._id.toString(), userId);
                stats = { total: s.total, success: s.success, successRate: s.successRate };
            } catch (e) {
                // ignore stats error
            }

            return {
                ...wf.toObject(),
                stats
            };
        }));
    }

    async findOne(id: string, userId: string): Promise<Workflow> {
        // If ID is a valid MongoDB ObjectId hex string (24 chars)
        if (id.match(/^[0-9a-fA-F]{24}$/)) {
            return this.workflowModel.findOne({ _id: id, userId }).exec();
        }
        // Otherwise, assume it might be an n8nWorkflowId (alphanumeric)
        return this.workflowModel.findOne({ n8nWorkflowId: id, userId }).exec();
    }

    async remove(id: string, userId: string): Promise<any> {
        const workflow = await this.findOne(id, userId);
        if (!workflow) throw new HttpException('Workflow not found', HttpStatus.NOT_FOUND);

        if (workflow.n8nWorkflowId) {
            try {
                await this.n8nService.deleteWorkflow(workflow.n8nWorkflowId);
            } catch (error) {
                this.logger.warn(`Failed to delete n8n workflow ${workflow.n8nWorkflowId}: ${error.message}`);
            }
        }

        return this.workflowModel.deleteOne({ _id: id, userId });
    }

    async syncWithN8n(userId?: string): Promise<{ imported: number; redeployed: number; updated: number; errors: string[] }> {
        const n8nWorkflows = await this.n8nService.listWorkflows();
        const localWorkflows = await this.workflowModel.find(userId ? { userId } : {}).exec();

        const n8nIds = new Set(n8nWorkflows.map(w => w.id.toString()));
        const stats = { imported: 0, redeployed: 0, updated: 0, errors: [] };

        // 1. n8n -> DB: Import
        for (const n8nWf of n8nWorkflows) {
            const existing = localWorkflows.find(lw => lw.n8nWorkflowId === n8nWf.id.toString());
            if (!existing) {
                // SKIP IMPORT: As per requirement, we do NOT want to import new workflows from n8n to DB.
                // We only sync status for existing linked workflows.
                continue;
            } else {
                // Update local state if needed
                if (existing.n8nActive !== n8nWf.active) {
                    await this.workflowModel.updateOne({ _id: existing._id }, { n8nActive: n8nWf.active, isActive: n8nWf.active });
                    stats.updated++;
                }
            }
        }

        // 2. DB -> n8n: Redeploy
        for (const local of localWorkflows) {
            if (local.n8nWorkflowId && !n8nIds.has(local.n8nWorkflowId) && local.n8nWorkflowJson) {
                try {
                    // Restore in INACTIVE mode and strip credentials from historical JSON.
                    // Stale credential IDs are instance-specific and can break restore.
                    const result = await this.n8nService.deployWorkflow(local.n8nWorkflowJson, false, true);
                    await this.workflowModel.updateOne(
                        { _id: local._id },
                        {
                            n8nWorkflowId: result.id,
                            n8nActive: result.active,
                            isActive: result.active,
                        }
                    );
                    stats.redeployed++;
                } catch (e: any) {
                    const details = e?.response?.data?.message || e?.message || 'Unknown error';
                    stats.errors.push(`Redeploy failed for ${local._id}: ${details}`);
                }
            }
        }

        return stats;
    }

    async syncSingleWorkflowFromN8n(id: string, userId: string): Promise<Workflow> {
        const workflow = await this.findOne(id, userId);
        if (!workflow?.n8nWorkflowId) {
            throw new HttpException('Workflow not found or missing n8n connection', HttpStatus.NOT_FOUND);
        }

        try {
            // Fetch latest workflow JSON from n8n natively
            const n8nWorkflow = await this.n8nService.getWorkflow(workflow.n8nWorkflowId);
            
            // Only update the JSON components that reflect editor modifications
            workflow.n8nWorkflowJson = {
                ...workflow.n8nWorkflowJson,
                nodes: n8nWorkflow.nodes,
                connections: n8nWorkflow.connections,
                settings: n8nWorkflow.settings
            };
            workflow.n8nActive = n8nWorkflow.active;
            
            // Apply updates to the MongoDB document
            await this.workflowModel.updateOne(
                { _id: (workflow as any)._id }, 
                { 
                    n8nWorkflowJson: workflow.n8nWorkflowJson, 
                    n8nActive: workflow.n8nActive,
                    isActive: workflow.n8nActive 
                }
            );

            this.logger.log(`Successfully synced workflow ${(workflow as any)._id} from n8n`);
            return workflow;
        } catch (error: any) {
            this.logger.error(`Failed to sync workflow tracking JSON from n8n: ${error.message}`);
            throw new HttpException('Failed to sync workflow from n8n', HttpStatus.INTERNAL_SERVER_ERROR);
        }
    }

    async getExecutions(id: string, userId: string, limit = 20): Promise<any> {
        const workflow = await this.findOne(id, userId);
        if (!workflow?.n8nWorkflowId) throw new HttpException('Workflow missing n8n connection', HttpStatus.BAD_REQUEST);
        return this.n8nService.getExecutions(workflow.n8nWorkflowId, limit);
    }

    async toggleActive(id: string, userId: string, active: boolean): Promise<Workflow> {
        const workflow = await this.findOne(id, userId);
        if (!workflow?.n8nWorkflowId) throw new HttpException('Workflow not found', HttpStatus.NOT_FOUND);

        if (active) await this.n8nService.activateWorkflow(workflow.n8nWorkflowId);
        else await this.n8nService.deactivateWorkflow(workflow.n8nWorkflowId);

        await this.workflowModel.updateOne({ _id: id }, { n8nActive: active, isActive: active });
        return this.findOne(id, userId);
    }

    async getWorkflowStats(id: string, userId: string, range = '24h'): Promise<any> {
        // Fetch more executions to get a better statistical sample
        const limit = 250; // Increased limit for 7d range
        const executionData = await this.getExecutions(id, userId, limit);
        const workflow = await this.findOne(id, userId);

        const executions = executionData.executions || [];
        const lastExecution = executions[0];

        // 1. Calculate Success Rate
        const total = executionData.stats.total;
        const success = executionData.stats.success;
        const successRate = total > 0 ? Math.round((success / total) * 100) : 0;

        // 2. Calculate Average Latency (for successful runs)
        let totalLatencyMs = 0;
        let latencyCount = 0;
        executions.forEach((exec: any) => {
            if (exec.status === 'success' && exec.startedAt && exec.stoppedAt) {
                const start = new Date(exec.startedAt).getTime();
                const end = new Date(exec.stoppedAt).getTime();
                const diff = end - start;
                if (diff >= 0) {
                    totalLatencyMs += diff;
                    latencyCount++;
                }
            }
        });
        const avgLatencyMs = latencyCount > 0 ? Math.round(totalLatencyMs / latencyCount) : 0;
        const avgLatency = avgLatencyMs < 1000 ? `${avgLatencyMs}ms` : `${(avgLatencyMs / 1000).toFixed(1)}s`;

        // 3. Error Count
        const errorCount = executionData.stats.failed || 0;

        // 4. Execution Volume Trends
        const trends = [];
        const now = new Date();

        if (range === '7d') {
            const sevenDaysAgo = new Date(now.getTime() - 7 * 24 * 60 * 60 * 1000);
            const daysMap = new Map<string, number>();

            // Initialize last 7 days buckets
            for (let i = 0; i < 7; i++) {
                const d = new Date(now.getTime() - i * 24 * 60 * 60 * 1000);
                const key = d.toISOString().slice(0, 10); // YYYY-MM-DD
                daysMap.set(key, 0);
            }

            executions.forEach((exec: any) => {
                if (exec.startedAt) {
                    const d = new Date(exec.startedAt);
                    if (d >= sevenDaysAgo) {
                        const key = d.toISOString().slice(0, 10);
                        if (daysMap.has(key)) {
                            daysMap.set(key, (daysMap.get(key) || 0) + 1);
                        }
                    }
                }
            });

            Array.from(daysMap.entries())
                .forEach(([timeKey, count]) => {
                    const date = new Date(timeKey + 'T00:00:00Z');
                    trends.push({
                        timestamp: timeKey,
                        label: date.toLocaleDateString([], { month: 'short', day: 'numeric' }),
                        count: count
                    });
                });
        } else {
            // Default 24h
            const oneDayAgo = new Date(now.getTime() - 24 * 60 * 60 * 1000);
            const hoursMap = new Map<string, number>();

            for (let i = 0; i < 24; i++) {
                const d = new Date(now.getTime() - i * 60 * 60 * 1000);
                const key = d.toISOString().slice(0, 13); // YYYY-MM-DDTHH
                hoursMap.set(key, 0);
            }

            executions.forEach((exec: any) => {
                if (exec.startedAt) {
                    const d = new Date(exec.startedAt);
                    if (d >= oneDayAgo) {
                        const key = d.toISOString().slice(0, 13);
                        if (hoursMap.has(key)) {
                            hoursMap.set(key, (hoursMap.get(key) || 0) + 1);
                        }
                    }
                }
            });

            Array.from(hoursMap.entries())
                .forEach(([timeKey, count]) => {
                    const date = new Date(timeKey + ':00:00Z');
                    trends.push({
                        timestamp: timeKey,
                        label: date.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }),
                        count: count
                    });
                });
        }

        return {
            ...executionData.stats,
            successRate,
            avgLatency,
            errorCount,
            executionTrends: trends.reverse(),
            lastRun: lastExecution ? lastExecution.startedAt : null,
            status: workflow?.n8nActive ? 'active' : 'inactive',
        };
    }

    async getSummaryStats(userId: string): Promise<any> {
        const workflows = await this.workflowModel.find({ userId }).exec();

        let totalRuns = 0;
        let totalSuccess = 0;
        const activeAgents = workflows.filter(wf => wf.isActive || wf.n8nActive).length;

        // Fetch stats for all workflows concurrently
        const statsPromises = workflows.map(wf =>
            this.getWorkflowStats(wf._id.toString(), userId).catch(() => ({ total: 0, success: 0 }))
        );
        const statsResults = await Promise.all(statsPromises);

        statsResults.forEach(s => {
            totalRuns += s.total || 0;
            totalSuccess += s.success || 0;
        });

        const avgSuccessRate = totalRuns > 0
            ? Math.round((totalSuccess / totalRuns) * 100)
            : 100;

        return {
            activeAgents,
            totalRuns,
            uptime: avgSuccessRate, // The user said "uptime should be success rate"
            contractsGenerated: 0, // Placeholder
            apiCallsToday: 0 // Placeholder
        };
    }

    async getUserCredentials(userId: string): Promise<any[]> {
        const user = await this.userModel.findById(userId);
        if (!user) return [];

        const credentialArray: { id: string; name: string; type: string }[] = [];

        // 1. From n8nCredentials map
        if (user.n8nCredentials) {
            Object.entries(user.n8nCredentials).forEach(([key, value]) => {
                credentialArray.push({ id: value as string, name: key, type: key });
            });
        }

        // 2. From googleTokens
        if (user.googleTokens?.n8nCredentialId) {
            credentialArray.push({ id: user.googleTokens.n8nCredentialId, name: 'Google OAuth', type: 'googleSheetsOAuth2Api' });
        }

        // 3. Try enriching with real data, but keep fallback
        const results = [];
        for (const cred of credentialArray) {
            let details = null;
            try {
                details = await this.n8nService.getCredential(cred.id);
            } catch (e) {
                // Ignore failure
            }

            if (details) {
                results.push(details);
            } else {
                // Fallback: Use local info
                results.push({
                    id: cred.id,
                    name: `Linked ${cred.name} Credential`,
                    type: cred.type,
                    isPlaceholder: true // flag for frontend if needed
                });
            }
        }

        // return unique by ID
        return results.filter((v, i, a) => a.findIndex(t => t.id === v.id) === i);
    }

    async getAssistantThread(id: string, userId: string): Promise<WorkflowAssistantThreadPayload> {
        const workflow = await this.findOne(id, userId) as any;
        if (!workflow) {
            throw new HttpException('Workflow not found', HttpStatus.NOT_FOUND);
        }

        const thread = this.ensureAssistantThread(workflow);
        const usage = await this.getAssistantUsageForUser(userId);

        return {
            workflowId: workflow._id?.toString?.() || id,
            readyToApply: !!thread.readyToApply,
            pendingInstruction: thread.pendingInstruction || null,
            pendingSuggestion: thread.pendingSuggestion || null,
            messages: (thread.messages || []).map((msg: any) => this.toAssistantMessageView(msg)),
            usage,
        };
    }

    async getAssistantUsageForWorkflow(id: string, userId: string): Promise<WorkflowAssistantUsage> {
        const workflow = await this.findOne(id, userId) as any;
        if (!workflow) {
            throw new HttpException('Workflow not found', HttpStatus.NOT_FOUND);
        }
        return this.getAssistantUsageForUser(userId);
    }

    async sendAssistantMessage(
        id: string,
        userId: string,
        message: string,
    ): Promise<WorkflowAssistantMessageResult> {
        const workflow = await this.findOne(id, userId) as any;
        if (!workflow) {
            throw new HttpException('Workflow not found', HttpStatus.NOT_FOUND);
        }

        const cleanedMessage = String(message || '').trim();
        if (!cleanedMessage) {
            throw new HttpException('message is required', HttpStatus.BAD_REQUEST);
        }

        const thread = this.ensureAssistantThread(workflow);
        const now = new Date();

        const userMessage = {
            id: randomUUID(),
            role: 'user' as const,
            content: cleanedMessage,
            type: 'message' as const,
            createdAt: now,
        };
        thread.messages.push(userMessage as any);

        let assistantType: WorkflowAssistantMessageType = 'clarification';
        let assistantContent = '';

        const conversationInstruction = this.buildAssistantInstruction(thread.messages || []);
        const needsClarification = this.shouldAskClarification(cleanedMessage, thread.messages || []);

        if (needsClarification) {
            assistantType = 'clarification';
            assistantContent = this.buildClarificationPrompt(cleanedMessage);
            thread.readyToApply = false;
            thread.pendingInstruction = null;
            thread.pendingSuggestion = null;
        } else {
            const latest = await this.getLatestWorkflowFromN8nOrThrow(workflow);

            let generated: any;
            try {
                generated = await this.orchestratorService.generateWorkflow(
                    conversationInstruction,
                    'edit',
                    latest,
                    { forceApply: false },
                );
            } catch (error: any) {
                throw new HttpException(
                    `AI generation failed: ${error?.message || 'unknown error'}`,
                    HttpStatus.BAD_REQUEST,
                );
            }

            if (generated?.mode === 'apply') {
                assistantType = 'proposal';
                assistantContent = this.buildApplyReadyConfirmation(
                    cleanedMessage,
                    generated?.suggestion,
                    generated?.explanation,
                );
                thread.readyToApply = true;
                thread.pendingInstruction = conversationInstruction;
                thread.pendingSuggestion = generated?.suggestion || null;
            } else {
                assistantType = 'clarification';
                assistantContent = generated?.explanation
                    || generated?.suggestion
                    || 'I need one more detail before applying changes. Can you clarify what to update first?';
                thread.readyToApply = false;
                thread.pendingInstruction = null;
                thread.pendingSuggestion = generated?.suggestion || null;
            }
        }

        const assistantMessage = {
            id: randomUUID(),
            role: 'assistant' as const,
            content: assistantContent,
            type: assistantType,
            createdAt: new Date(),
        };
        thread.messages.push(assistantMessage as any);

        if (thread.messages.length > 120) {
            thread.messages = thread.messages.slice(-120);
        }

        thread.updatedAt = new Date();
        workflow.assistantThread = thread;
        workflow.markModified('assistantThread');
        await workflow.save();

        const usage = await this.getAssistantUsageForUser(userId);
        return {
            success: true,
            assistantMessage: this.toAssistantMessageView(assistantMessage),
            thread: {
                workflowId: workflow._id?.toString?.() || id,
                readyToApply: !!thread.readyToApply,
                pendingInstruction: thread.pendingInstruction || null,
                pendingSuggestion: thread.pendingSuggestion || null,
                messages: (thread.messages || []).map((msg: any) => this.toAssistantMessageView(msg)),
                usage,
            },
        };
    }

    async applyAssistantChanges(
        id: string,
        userId: string,
        instruction?: string,
    ): Promise<WorkflowAssistantApplyResult> {
        const workflow = await this.findOne(id, userId) as any;
        if (!workflow) {
            throw new HttpException('Workflow not found', HttpStatus.NOT_FOUND);
        }

        const thread = this.ensureAssistantThread(workflow);
        const instructionToApply = String(instruction || thread.pendingInstruction || '').trim();
        if (!instructionToApply) {
            throw new HttpException(
                'No pending instruction to apply. Send a message first.',
                HttpStatus.BAD_REQUEST,
            );
        }

        const applyResult = await this.editWorkflowWithAi(id, userId, instructionToApply, true);

        const statusMessage = {
            id: randomUUID(),
            role: 'assistant' as const,
            content: applyResult.message || 'Workflow updated successfully.',
            type: 'status' as const,
            createdAt: new Date(),
        };

        thread.messages.push(statusMessage as any);
        if (thread.messages.length > 120) {
            thread.messages = thread.messages.slice(-120);
        }

        thread.readyToApply = false;
        thread.pendingInstruction = null;
        thread.pendingSuggestion = null;
        thread.updatedAt = new Date();

        workflow.assistantThread = thread;
        workflow.markModified('assistantThread');
        await workflow.save();

        const usage = await this.getAssistantUsageForUser(userId);

        return {
            success: true,
            message: applyResult.message || 'Workflow updated successfully.',
            workflow: applyResult.workflow,
            appliedInstruction: instructionToApply,
            thread: {
                workflowId: workflow._id?.toString?.() || id,
                readyToApply: !!thread.readyToApply,
                pendingInstruction: thread.pendingInstruction || null,
                pendingSuggestion: thread.pendingSuggestion || null,
                messages: (thread.messages || []).map((msg: any) => this.toAssistantMessageView(msg)),
                usage,
            },
        };
    }

    /**
     * Edit workflow with AI assistance using unified orchestrator
     * Delegates to AIWorkflowOrchestratorService with 'edit' mode
     */
    async editWorkflowWithAi(
        id: string,
        userId: string,
        instruction: string,
        forceApply = false,
    ): Promise<{ success: boolean; requiresConfirmation: boolean; message: string; suggestion?: string; workflow?: any }> {
        const workflow = await this.findOne(id, userId);
        if (!workflow?.n8nWorkflowId) {
            throw new HttpException('Workflow not found or missing n8n connection', HttpStatus.NOT_FOUND);
        }

        this.logger.log(`🤖 Fetching latest workflow from n8n: ${workflow.n8nWorkflowId}`);
        let latest: any;
        try {
            latest = await this.n8nService.getWorkflow(workflow.n8nWorkflowId);
        } catch (error) {
            this.logger.error(`Failed to fetch workflow from n8n: ${error.message}`);
            throw new HttpException(`Could not fetch workflow from n8n: ${error.message}`, HttpStatus.BAD_REQUEST);
        }

        if (!latest) {
            throw new HttpException('Workflow not found in n8n', HttpStatus.NOT_FOUND);
        }

        const latestNodeCount = Array.isArray(latest?.nodes) ? latest.nodes.length : 0;

        this.logger.log(`🤖 Calling AI orchestrator in edit mode...`);
        let result: any;
        try {
            // Use orchestrator in 'edit' mode
            result = await this.orchestratorService.generateWorkflow(
                instruction,
                'edit',
                latest,
                { forceApply },
            );
        } catch (error) {
            this.logger.error(`AI generation failed: ${error.message}`);
            throw new HttpException(`AI generation failed: ${error.message}`, HttpStatus.BAD_REQUEST);
        }

        // Handle suggestion mode (requires user confirmation)
        if (result.mode === 'suggest' && !forceApply) {
            return {
                success: true,
                requiresConfirmation: true,
                message: result.explanation,
                suggestion: result.suggestion || instruction,
            };
        }

        // Handle apply mode (direct application)
        let generatedWorkflow = result.workflow;
        if (!generatedWorkflow) {
            throw new HttpException('AI did not return a workflow', HttpStatus.BAD_REQUEST);
        }

        if (!Array.isArray(generatedWorkflow.nodes)) {
            this.logger.error(`Invalid workflow structure: nodes is not an array`, { generatedWorkflow });
            throw new HttpException('AI returned invalid workflow structure: nodes must be an array', HttpStatus.BAD_REQUEST);
        }

        if (typeof generatedWorkflow.connections !== 'object') {
            this.logger.error(`Invalid workflow structure: connections is not an object`, { generatedWorkflow });
            throw new HttpException('AI returned invalid workflow structure: connections must be an object', HttpStatus.BAD_REQUEST);
        }

        const generatedNodeCount = generatedWorkflow.nodes.length;
        if (latestNodeCount > 0 && generatedNodeCount === 0) {
            throw new HttpException(
                'AI returned an empty workflow update. Please provide a more specific instruction.',
                HttpStatus.BAD_REQUEST,
            );
        }

        generatedWorkflow = this.ensureWorkflowNodeIds(generatedWorkflow, latest);

        // Normalize connections: if keys are node names instead of IDs, map them to IDs
        generatedWorkflow = this.normalizeWorkflowConnections(generatedWorkflow);

        // CRITICAL: Merge AI-generated workflow with existing metadata
        // The AI only generates nodes and connections, but n8n requires the full workflow object
        // including name, settings, staticData, meta, etc.
        const mergedWorkflow = {
            ...latest, // Start with existing workflow properties
            ...generatedWorkflow, // Override with AI-generated nodes and connections
            // Ensure these critical fields are preserved from the existing workflow
            name: latest.name || 'Updated Workflow',
            id: latest.id,
            active: latest.active !== undefined ? latest.active : true,
        };

        const mergedNodeCount = Array.isArray(mergedWorkflow?.nodes) ? mergedWorkflow.nodes.length : 0;
        if (latestNodeCount > 0 && mergedNodeCount === 0) {
            throw new HttpException(
                'Refusing to apply an empty workflow update to avoid data loss.',
                HttpStatus.BAD_REQUEST,
            );
        }

        this.logger.log(`📤 Updating workflow in n8n...`);
        try {
            await this.n8nService.updateWorkflow(workflow.n8nWorkflowId, mergedWorkflow);
        } catch (error) {
            this.logger.error(`Failed to update workflow in n8n: ${error.message}`);
            throw new HttpException(`Failed to update workflow: ${error.message}`, HttpStatus.BAD_REQUEST);
        }

        let updated: any;
        try {
            updated = await this.getWorkflowWithRetry(workflow.n8nWorkflowId, mergedNodeCount);
        } catch (error) {
            this.logger.error(`Failed to fetch updated workflow: ${error.message}`);
            throw new HttpException(`Failed to fetch updated workflow: ${error.message}`, HttpStatus.BAD_REQUEST);
        }

        const updatedNodeCount = Array.isArray(updated?.nodes) ? updated.nodes.length : 0;
        if (mergedNodeCount > 0 && updatedNodeCount === 0) {
            this.logger.error(
                `Applied workflow appears empty after update (expected ~${mergedNodeCount} nodes). Rolling back to previous version...`,
            );

            try {
                await this.n8nService.updateWorkflow(workflow.n8nWorkflowId, latest);
                await this.sleep(350);
            } catch (rollbackError: any) {
                this.logger.error(
                    `Rollback failed for workflow ${workflow.n8nWorkflowId}: ${rollbackError?.message || rollbackError}`,
                );
            }

            throw new HttpException(
                'AI apply returned an empty workflow. Previous workflow was restored. Please retry with a clearer instruction.',
                HttpStatus.BAD_REQUEST,
            );
        }

        // Update in MongoDB
        this.logger.log(`💾 Updating workflow in MongoDB...`);
        await this.workflowModel.updateOne(
            { _id: (workflow as any)._id },
            {
                n8nWorkflowJson: updated,
                n8nActive: updated.active,
                isActive: updated.active,
            },
        );

        return {
            success: true,
            requiresConfirmation: false,
            message: result.explanation,
            workflow: updated,
        };
    }

    private ensureWorkflowNodeIds(workflow: any, latestWorkflow: any): any {
        if (!workflow || typeof workflow !== 'object' || !Array.isArray(workflow.nodes)) {
            return workflow;
        }

        const existingIdByName = new Map<string, string>();
        if (Array.isArray(latestWorkflow?.nodes)) {
            for (const node of latestWorkflow.nodes) {
                if (node?.name && node?.id) {
                    existingIdByName.set(String(node.name), String(node.id));
                }
            }
        }

        const usedIds = new Set<string>();
        const normalizedNodes = workflow.nodes.map((rawNode: any, index: number) => {
            const node = rawNode && typeof rawNode === 'object' ? { ...rawNode } : {};

            let id = node?.id ? String(node.id) : '';
            if (!id && node?.name && existingIdByName.has(String(node.name))) {
                id = existingIdByName.get(String(node.name)) || '';
            }
            if (!id) {
                id = randomUUID();
            }

            while (usedIds.has(id)) {
                id = randomUUID();
            }
            usedIds.add(id);

            node.id = id;
            if (!node.name || typeof node.name !== 'string') {
                node.name = `Node ${index + 1}`;
            }

            return node;
        });

        return {
            ...workflow,
            nodes: normalizedNodes,
        };
    }

    private async getWorkflowWithRetry(n8nWorkflowId: string, expectedNodeCount: number): Promise<any> {
        const maxAttempts = expectedNodeCount > 0 ? 5 : 1;
        let lastWorkflow: any = null;

        for (let attempt = 1; attempt <= maxAttempts; attempt++) {
            const workflow = await this.n8nService.getWorkflow(n8nWorkflowId);
            lastWorkflow = workflow;

            const currentNodeCount = Array.isArray(workflow?.nodes) ? workflow.nodes.length : 0;
            if (expectedNodeCount <= 0 || currentNodeCount > 0) {
                if (attempt > 1) {
                    this.logger.log(
                        `Workflow ${n8nWorkflowId} became ready on attempt ${attempt}/${maxAttempts} (nodes=${currentNodeCount})`,
                    );
                }
                return workflow;
            }

            if (attempt < maxAttempts) {
                this.logger.warn(
                    `Workflow ${n8nWorkflowId} fetched empty on attempt ${attempt}/${maxAttempts}; retrying...`,
                );
                await this.sleep(350);
            }
        }

        return lastWorkflow;
    }

    private async sleep(ms: number): Promise<void> {
        await new Promise((resolve) => setTimeout(resolve, ms));
    }

    private ensureAssistantThread(workflow: any): any {
        if (!workflow.assistantThread || typeof workflow.assistantThread !== 'object') {
            workflow.assistantThread = {
                messages: [],
                readyToApply: false,
                pendingInstruction: null,
                pendingSuggestion: null,
                updatedAt: new Date(),
            };
            return workflow.assistantThread;
        }

        if (!Array.isArray(workflow.assistantThread.messages)) {
            workflow.assistantThread.messages = [];
        }

        if (typeof workflow.assistantThread.readyToApply !== 'boolean') {
            workflow.assistantThread.readyToApply = false;
        }

        if (workflow.assistantThread.pendingInstruction === undefined) {
            workflow.assistantThread.pendingInstruction = null;
        }

        if (workflow.assistantThread.pendingSuggestion === undefined) {
            workflow.assistantThread.pendingSuggestion = null;
        }

        if (!workflow.assistantThread.updatedAt) {
            workflow.assistantThread.updatedAt = new Date();
        }

        return workflow.assistantThread;
    }

    private toAssistantMessageView(msg: any): WorkflowAssistantMessageView {
        return {
            id: String(msg?.id || randomUUID()),
            role: msg?.role === 'assistant' ? 'assistant' : 'user',
            content: String(msg?.content || ''),
            type: (msg?.type || 'message') as WorkflowAssistantMessageType,
            createdAt: new Date(msg?.createdAt || Date.now()).toISOString(),
        };
    }

    private async getAssistantUsageForUser(userId: string): Promise<WorkflowAssistantUsage> {
        const todayUserMessages = await this.countTodayUserMessagesForUser(userId);
        return {
            todayUserMessages,
            freeDailyLimit: WORKFLOW_ASSISTANT_FREE_MESSAGES_PER_DAY,
            willChargeOnApply: todayUserMessages > WORKFLOW_ASSISTANT_FREE_MESSAGES_PER_DAY,
        };
    }

    private async countTodayUserMessagesForUser(userId: string): Promise<number> {
        const startOfDay = new Date();
        startOfDay.setHours(0, 0, 0, 0);

        const workflows = await this.workflowModel
            .find(
                {
                    userId,
                    'assistantThread.messages.createdAt': { $gte: startOfDay },
                },
                {
                    assistantThread: 1,
                },
            )
            .lean();

        let total = 0;
        for (const workflow of workflows || []) {
            const messages = (workflow as any)?.assistantThread?.messages || [];
            for (const msg of messages) {
                if (msg?.role !== 'user') {
                    continue;
                }
                const ts = new Date(msg?.createdAt || 0);
                if (Number.isNaN(ts.getTime())) {
                    continue;
                }
                if (ts >= startOfDay) {
                    total += 1;
                }
            }
        }

        return total;
    }

    private shouldAskClarification(message: string, messages: any[]): boolean {
        const trimmed = (message || '').trim().toLowerCase();
        if (!trimmed) {
            return true;
        }

        const hasFewTokens = trimmed.split(/\s+/).filter(Boolean).length < 5;
        const vagueKeywords = /(improve|optimize|fix|make better|upgrade|update it|clean this|enhance)/i.test(trimmed);
        const hasSpecificAction = /(add|remove|replace|rename|connect|set|change|create|route|if|when|retry|http|webhook|slack|email|discord|whatsapp|telegram|google sheets|node)/i.test(trimmed);
        const hasExplicitReplacement = /(change|replace|switch|swap|migrate)\s+.+\s+(to|with)\s+.+/i.test(trimmed);
        const answeredPriorClarification = this.didAnswerLastClarification(trimmed, messages || []);
        const recentUserTurns = (messages || []).filter((m: any) => m?.role === 'user').slice(-3).length;

        if ((hasExplicitReplacement || answeredPriorClarification) && hasSpecificAction) {
            return false;
        }

        if (hasFewTokens && !hasExplicitReplacement && !answeredPriorClarification) {
            return true;
        }

        if (vagueKeywords && !hasSpecificAction) {
            return true;
        }

        if (recentUserTurns <= 1 && !hasSpecificAction) {
            return true;
        }

        return false;
    }

    private didAnswerLastClarification(message: string, messages: any[]): boolean {
        if (!Array.isArray(messages) || messages.length === 0) {
            return false;
        }

        const lastAssistant = [...messages].reverse().find((m: any) => m?.role === 'assistant');
        if (!lastAssistant) {
            return false;
        }

        const assistantText = String(lastAssistant?.content || '').toLowerCase();
        const askedClarification =
            lastAssistant?.type === 'clarification'
            || /clarify|which node|exact rule|expected output|before i apply/i.test(assistantText);

        if (!askedClarification) {
            return false;
        }

        const providedActionableFollowup = /(change|replace|switch|swap|migrate|add|remove|rename|to|node|if|when|retry|slack|discord|telegram|whatsapp|webhook|http|email)/i.test(
            message,
        );

        return providedActionableFollowup;
    }

    private buildClarificationPrompt(message: string): string {
        const normalized = (message || '').trim();
        if (!normalized) {
            return 'What exact change should I apply first? Tell me target node(s), trigger condition, and expected output.';
        }

        return `I can do that. Before I apply anything, please clarify three details: 1) which node(s) to change, 2) the exact rule/condition, and 3) expected output.`;
    }

    private buildApplyReadyConfirmation(
        userMessage: string,
        suggestion?: string,
        explanation?: string,
    ): string {
        const conciseAction = this.summarizeAction(userMessage, suggestion);
        const intro = conciseAction
            ? `Understood: ${conciseAction}.`
            : 'Understood.';
        const detail = explanation && explanation.trim().length > 0
            ? ` ${explanation.trim()}`
            : '';

        return `${intro}${detail} I am ready to apply these changes.`;
    }

    private summarizeAction(userMessage: string, suggestion?: string): string | null {
        const source = `${suggestion || ''} ${userMessage || ''}`.trim();
        if (!source) {
            return null;
        }

        const normalized = source.replace(/\s+/g, ' ').trim();
        const replacementMatch = normalized.match(/(?:change|replace|switch|swap|migrate)\s+(.+?)\s+(?:to|with)\s+(.+?)(?:[\.,;!?]|$)/i);
        if (replacementMatch && replacementMatch[1] && replacementMatch[2]) {
            const from = replacementMatch[1].trim();
            const to = replacementMatch[2].trim();
            if (from && to) {
                return `replace ${from} with ${to}`;
            }
        }

        const clipped = normalized.length > 120 ? `${normalized.slice(0, 117)}...` : normalized;
        return clipped;
    }

    private buildAssistantInstruction(messages: any[]): string {
        const recent = (messages || []).slice(-10);
        const lines = recent.map((msg: any) => {
            const role = msg?.role === 'assistant' ? 'Assistant' : 'User';
            const content = String(msg?.content || '').trim();
            return `${role}: ${content}`;
        });

        return [
            'Use this conversation context to edit the workflow.',
            ...lines,
        ].join('\n');
    }

    private async getLatestWorkflowFromN8nOrThrow(workflow: any): Promise<any> {
        if (!workflow?.n8nWorkflowId) {
            throw new HttpException('Workflow not found or missing n8n connection', HttpStatus.NOT_FOUND);
        }

        try {
            const latest = await this.n8nService.getWorkflow(workflow.n8nWorkflowId);
            if (!latest) {
                throw new HttpException('Workflow not found in n8n', HttpStatus.NOT_FOUND);
            }
            return latest;
        } catch (error: any) {
            if (error instanceof HttpException) {
                throw error;
            }
            throw new HttpException(
                `Could not fetch workflow from n8n: ${error?.message || 'unknown error'}`,
                HttpStatus.BAD_REQUEST,
            );
        }
    }

    /**
     * Normalizes workflow connections by mapping node names to node IDs if necessary.
     * n8n API expects connections object keys to be node IDs, not names.
     */
    private normalizeWorkflowConnections(workflow: any): any {
        if (!workflow.connections || typeof workflow.connections !== 'object' || !Array.isArray(workflow.nodes)) {
            return workflow;
        }

        // Build a map of node names to IDs
        const nameToIdMap: Record<string, string> = {};
        for (const node of workflow.nodes) {
            if (node.id && node.name) {
                nameToIdMap[node.name] = node.id;
            }
        }

        // Check if any connection keys are names instead of IDs
        const normalizedConnections: any = {};
        let needsNormalization = false;

        for (const [key, value] of Object.entries(workflow.connections)) {
            const actualKey = nameToIdMap[key] || key; // Map name to ID if it exists in map
            normalizedConnections[actualKey] = value;

            if (actualKey !== key) {
                needsNormalization = true;
                this.logger.debug(`Normalized connection key from "${key}" to "${actualKey}"`);
            }
        }

        if (needsNormalization) {
            this.logger.log('Connections normalized: mapped node names to IDs');
            return { ...workflow, connections: normalizedConnections };
        }

        return workflow;
    }

    /**
     * Calculate diff between two workflow versions
     */
    private calculateWorkflowDiff(oldWorkflow: any, newWorkflow: any): { nodesAdded: number; nodesRemoved: number; connectionsChanged: number } {
        const oldNodes = new Set((oldWorkflow.nodes || []).map((n: any) => n.id));
        const newNodes = new Set((newWorkflow.nodes || []).map((n: any) => n.id));
        
        let nodesAdded = 0;
        let nodesRemoved = 0;
        
        for (const nodeId of newNodes) {
            if (!oldNodes.has(nodeId)) nodesAdded++;
        }
        
        for (const nodeId of oldNodes) {
            if (!newNodes.has(nodeId)) nodesRemoved++;
        }
        
        // Simple connection diff: compare stringified connections
        const oldConnStr = JSON.stringify(oldWorkflow.connections || {});
        const newConnStr = JSON.stringify(newWorkflow.connections || {});
        const connectionsChanged = oldConnStr !== newConnStr ? 1 : 0;
        
        return { nodesAdded, nodesRemoved, connectionsChanged };
    }

    /**
     * Resolve a workflow version from either Mongo _id or version number selectors.
     * Accepts values like: "<objectId>", "3", "v3", "version-3".
     */
    private resolveVersionFromSelector(versions: any[], selector: string): any | null {
        if (!selector) return null;

        const normalizedSelector = String(selector).trim();

        return (
            versions.find((v: any) => v?._id?.toString() === normalizedSelector) ||
            versions.find((v: any) => `${v?.versionNumber}` === normalizedSelector) ||
            versions.find((v: any) => `v${v?.versionNumber}` === normalizedSelector) ||
            versions.find((v: any) => `version-${v?.versionNumber}` === normalizedSelector) ||
            null
        );
    }

    /**
     * Save a new version of the workflow
     */
    async saveVersion(
        id: string,
        userId: string,
        workflowSnapshot: Record<string, any>,
        message: string = 'Workflow snapshot',
        type: 'major' | 'minor' = 'minor',
        tags: string[] = []
    ): Promise<Workflow> {
        const workflow = await this.workflowModel.findById(id) as any;
        if (!workflow || workflow.userId !== userId) {
            throw new HttpException('Workflow not found', HttpStatus.NOT_FOUND);
        }

        // Prefer latest source-of-truth from n8n editor when available.
        // This avoids saving stale snapshots from frontend state.
        let effectiveSnapshot: Record<string, any> = workflowSnapshot || {};
        if (workflow.n8nWorkflowId) {
            try {
                const latestFromN8n = await this.n8nService.getWorkflow(workflow.n8nWorkflowId);
                if (latestFromN8n && typeof latestFromN8n === 'object') {
                    effectiveSnapshot = latestFromN8n;
                }
            } catch (error: any) {
                this.logger.warn(`Could not fetch latest n8n workflow for version save: ${error?.message || error}`);
            }
        }

        if (!effectiveSnapshot || Object.keys(effectiveSnapshot).length === 0) {
            effectiveSnapshot = workflow.n8nWorkflowJson || {};
        }

        // Calculate changes from previous version
        const lastVersion = workflow.versions?.length > 0 
            ? workflow.versions[workflow.versions.length - 1] 
            : null;
        const changes = lastVersion 
            ? this.calculateWorkflowDiff(lastVersion.workflowSnapshot, effectiveSnapshot)
            : { nodesAdded: 0, nodesRemoved: 0, connectionsChanged: 0 };

        // Create new version
        const newVersion = {
            versionNumber: (workflow.versions?.length || 0) + 1,
            workflowSnapshot: effectiveSnapshot,
            message,
            author: userId,
            changes,
            type,
            tags,
            createdAt: new Date()
        };

        // Add version to workflow
        if (!workflow.versions) {
            workflow.versions = [];
        }
        workflow.versions.push(newVersion as any);
        const persistedVersion = workflow.versions[workflow.versions.length - 1] as any;
        workflow.currentVersionId = persistedVersion?._id;
        workflow.n8nWorkflowJson = effectiveSnapshot;

        return workflow.save();
    }

    /**
     * Get all versions of a workflow
     */
    async getVersionHistory(id: string, userId: string): Promise<any> {
        const workflow = await this.workflowModel.findById(id) as any;
        if (!workflow || workflow.userId !== userId) {
            throw new HttpException('Workflow not found', HttpStatus.NOT_FOUND);
        }

        const sortedVersions = [...(workflow.versions || [])]
            .sort((a: any, b: any) => {
                const av = a?.versionNumber || 0;
                const bv = b?.versionNumber || 0;
                return bv - av;
            });

        const explicitCurrentId = workflow.currentVersionId?.toString() || null;
        const hasExplicitCurrent = !!explicitCurrentId && sortedVersions.some((v: any) => v?._id?.toString() === explicitCurrentId);
        const fallbackCurrentVersionNumber = !hasExplicitCurrent && sortedVersions.length > 0
            ? sortedVersions[0]?.versionNumber
            : null;

        const versions = sortedVersions.map((v: any) => {
            const resolvedId = v?._id?.toString() || `version-${v?.versionNumber}`;
            const isCurrent = hasExplicitCurrent
                ? explicitCurrentId === v?._id?.toString()
                : v?.versionNumber === fallbackCurrentVersionNumber;

            return {
                id: resolvedId,
                versionNumber: v.versionNumber,
                message: v.message,
                author: v.author,
                type: v.type,
                changes: v.changes,
                createdAt: v.createdAt,
                tags: v.tags || [],
                isCurrent,
            };
        });

        return {
            workflowId: workflow._id,
            workflowName: workflow.name,
            totalVersions: workflow.versions?.length || 0,
            versions,
        };
    }

    /**
     * Get a specific version
     */
    async getSpecificVersion(id: string, versionId: string, userId: string): Promise<any> {
        const workflow = await this.findOne(id, userId);
        if (!workflow) {
            throw new HttpException('Workflow not found', HttpStatus.NOT_FOUND);
        }

        const version = this.resolveVersionFromSelector(workflow.versions || [], versionId);
        if (!version) {
            throw new HttpException('Version not found', HttpStatus.NOT_FOUND);
        }

        return {
            id: version._id,
            versionNumber: version.versionNumber,
            workflowSnapshot: version.workflowSnapshot,
            message: version.message,
            author: version.author,
            type: version.type,
            changes: version.changes,
            createdAt: version.createdAt,
            tags: version.tags || []
        };
    }

    /**
     * Restore a previous version (non-destructively)
     * Creates a new version entry marking the restore action
     */
    async restoreVersion(id: string, versionId: string, userId: string): Promise<Workflow> {
        const workflow = await this.workflowModel.findById(id) as any;
        if (!workflow || workflow.userId !== userId) {
            throw new HttpException('Workflow not found', HttpStatus.NOT_FOUND);
        }

        const versionToRestore = this.resolveVersionFromSelector(workflow.versions || [], versionId);
        if (!versionToRestore) {
            throw new HttpException('Version not found', HttpStatus.NOT_FOUND);
        }

        const restoredSnapshot = JSON.parse(
            JSON.stringify(versionToRestore.workflowSnapshot || {}),
        );

        // Capture the latest editor state as backup source BEFORE applying restore.
        // This guarantees auto-backup reflects what is currently in n8n editor,
        // even when MongoDB n8nWorkflowJson is stale.
        let currentSnapshot = workflow.n8nWorkflowJson || {};
        if (workflow.n8nWorkflowId) {
            try {
                const latestFromN8n = await this.n8nService.getWorkflow(workflow.n8nWorkflowId);
                if (latestFromN8n && typeof latestFromN8n === 'object') {
                    currentSnapshot = latestFromN8n;
                }
            } catch (error: any) {
                this.logger.warn(`Could not fetch latest n8n workflow for auto-backup: ${error?.message || error}`);
            }
        }

        currentSnapshot = JSON.parse(JSON.stringify(currentSnapshot || {}));

        // Keep n8n editor state aligned with the restored snapshot.
        if (workflow.n8nWorkflowId) {
            try {
                await this.n8nService.updateWorkflow(workflow.n8nWorkflowId, restoredSnapshot);
                if (workflow.n8nActive) {
                    await this.n8nService.activateWorkflow(workflow.n8nWorkflowId);
                } else {
                    await this.n8nService.deactivateWorkflow(workflow.n8nWorkflowId);
                }
            } catch (error: any) {
                this.logger.error(`Failed to restore workflow in n8n: ${error?.message || error}`);
                throw new HttpException(
                    `Failed to restore workflow in n8n: ${error?.message || 'unknown error'}`,
                    HttpStatus.BAD_GATEWAY,
                );
            }
        }

        // Save current workflow as new version (backup before restore)
        const backupVersion = {
            versionNumber: (workflow.versions?.length || 0) + 1,
            workflowSnapshot: currentSnapshot,
            message: `Auto-backup before restoring to v${versionToRestore.versionNumber}`,
            author: userId,
            changes: this.calculateWorkflowDiff(
                (workflow.versions?.[workflow.versions.length - 1]?.workflowSnapshot) || {},
                currentSnapshot
            ),
            type: 'minor' as const,
            tags: ['auto-backup'],
            createdAt: new Date()
        };

        workflow.versions = workflow.versions || [];
        workflow.versions.push(backupVersion as any);

        // Create restore version entry
        const restoreVersion = {
            versionNumber: (workflow.versions?.length || 0) + 1,
            workflowSnapshot: restoredSnapshot,
            message: `Restored from v${versionToRestore.versionNumber}`,
            author: userId,
            changes: { nodesAdded: 0, nodesRemoved: 0, connectionsChanged: 0 },
            type: 'minor' as const,
            tags: ['restore'],
            createdAt: new Date()
        };

        workflow.versions.push(restoreVersion as any);
        const persistedRestoreVersion = workflow.versions[workflow.versions.length - 1] as any;

        // Update workflow JSON and current version
        workflow.n8nWorkflowJson = restoredSnapshot;
        workflow.currentVersionId = persistedRestoreVersion?._id;

        return workflow.save();
    }

    /**
     * Compare two versions (returns diff details)
     */
    async compareVersions(id: string, versionId1: string, versionId2: string, userId: string): Promise<any> {
        const workflow = await this.findOne(id, userId);
        if (!workflow) {
            throw new HttpException('Workflow not found', HttpStatus.NOT_FOUND);
        }

        const version1 = this.resolveVersionFromSelector(workflow.versions || [], versionId1);
        const version2 = this.resolveVersionFromSelector(workflow.versions || [], versionId2);

        if (!version1 || !version2) {
            throw new HttpException('One or both versions not found', HttpStatus.NOT_FOUND);
        }

        const diff = this.calculateWorkflowDiff(version1.workflowSnapshot, version2.workflowSnapshot);

        return {
            version1: {
                id: version1._id,
                versionNumber: version1.versionNumber,
                message: version1.message,
                createdAt: version1.createdAt
            },
            version2: {
                id: version2._id,
                versionNumber: version2.versionNumber,
                message: version2.message,
                createdAt: version2.createdAt
            },
            changes: diff,
            workflow1Json: version1.workflowSnapshot,
            workflow2Json: version2.workflowSnapshot
        };
    }
}
