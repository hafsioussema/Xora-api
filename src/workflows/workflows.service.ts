import { Injectable, Logger, HttpException, HttpStatus } from '@nestjs/common';
import { InjectModel } from '@nestjs/mongoose';
import { Model } from 'mongoose';
import { Workflow, WorkflowDocument } from './schemas/workflow.schema';
import { User, UserDocument } from '../users/schemas/user.schema';
import { CreateWorkflowDto } from './dto/create-workflow.dto';
import { TelegramAdapter } from './adapters/platforms/telegram.adapter';
import { N8nService } from './services/n8n.service';
import { TwilioService } from './services/twilio.service';
import { DiscordService } from './services/discord.service';
import { GoogleOAuthService } from './services/google-oauth.service';
import { randomUUID } from 'crypto';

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
    ) { }

    async create(createWorkflowDto: CreateWorkflowDto, userId: string): Promise<Workflow> {
        this.logger.log('Creating new workflow', { userId });

        const user = await this.userModel.findById(userId);
        const googleSheetsCredId = user?.n8nCredentials?.googleSheetsOAuth2Api || user?.googleTokens?.n8nCredentialId;
        const gmailCredId = user?.n8nCredentials?.gmailOAuth2;
        const googleCalendarCredId = user?.n8nCredentials?.googleCalendarOAuth2Api || googleSheetsCredId;

        let metadata = { ...createWorkflowDto.metadata };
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

            // Merge webhookId into metadata so n8n.service uses it and we can save it
            metadata = { ...metadata, WEBHOOK_ID: webhookId };

            const result = await this.n8nService.createAndDeploy(
                createWorkflowDto.name,
                prompt,
                telegramToken,
                createWorkflowDto.templateId,
                { ...metadata, googleSheetsCredId, gmailCredId, googleCalendarCredId },
            );

            const createdWorkflow = new this.workflowModel({
                ...createWorkflowDto,
                userId,
                n8nWorkflowId: result.n8nWorkflowId,
                n8nActive: result.n8nActive,
                n8nWorkflowJson: result.n8nWorkflowJson,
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
                    const result = await this.n8nService.deployWorkflow(local.n8nWorkflowJson);
                    await this.workflowModel.updateOne({ _id: local._id }, { n8nWorkflowId: result.id, n8nActive: true });
                    stats.redeployed++;
                } catch (e) {
                    stats.errors.push(`Redeploy failed for ${local._id}: ${e.message}`);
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
}
