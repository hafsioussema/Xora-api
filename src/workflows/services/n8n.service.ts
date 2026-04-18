import { Injectable, Logger } from '@nestjs/common';
import { ConfigService } from '@nestjs/config';
import { GroqProvider } from '../adapters/ai/groq.provider';
import axios from 'axios';
import { readFile } from 'fs/promises';
import { existsSync } from 'fs';
import { join } from 'path';
import { randomUUID } from 'crypto';

/**
 * Service responsible for interacting with the n8n REST API.
 * Handles credential creation, workflow generation, and deployment.
 */
@Injectable()
export class N8nService {
    private readonly logger = new Logger(N8nService.name);
    private readonly n8nUrl: string;
    private readonly n8nApiKey: string;

    constructor(
        private readonly configService: ConfigService,
        private readonly groqProvider: GroqProvider,
    ) {
        this.n8nUrl = this.configService.get<string>('N8N_URL') || 'http://localhost:5678/api/v1';
        this.n8nApiKey = this.configService.get<string>('N8N_API_KEY') || '';
    }

    /** Axios headers for n8n API calls */
    private get headers() {
        return { 'X-N8N-API-KEY': this.n8nApiKey };
    }

    /**
     * Resolve template files in both dev (src) and built/runtime environments.
     */
    private resolveTemplatePath(...segments: string[]): string {
        const candidates = [
            join(process.cwd(), 'src', 'n8n_templates', ...segments),
            join(process.cwd(), 'dist', 'src', 'n8n_templates', ...segments),
            join(process.cwd(), 'n8n_templates', ...segments),
            join(__dirname, '../../n8n_templates', ...segments),
            join(__dirname, '../../../n8n_templates', ...segments),
            join(__dirname, '../../../../src/n8n_templates', ...segments),
        ];

        const resolved = candidates.find((path) => existsSync(path));
        if (resolved) {
            return resolved;
        }

        throw new Error(`Template path not found. Tried: ${candidates.join(' | ')}`);
    }

    /**
     * n8n validates `settings` strictly (no additional properties).
     * Keep only known-safe keys to avoid 400 errors on create/update.
     */
    private sanitizeWorkflowSettings(rawSettings: any): Record<string, any> | undefined {
        if (!rawSettings || typeof rawSettings !== 'object') {
            return undefined;
        }

        const allowedSettingsKeys = new Set([
            'executionOrder',
            'saveManualExecutions',
            'saveExecutionProgress',
            'saveDataErrorExecution',
            'saveDataSuccessExecution',
            'executionTimeout',
            'errorWorkflow',
            'timezone',
            'callerPolicy',
        ]);

        const sanitized: Record<string, any> = {};
        for (const [key, value] of Object.entries(rawSettings)) {
            if (allowedSettingsKeys.has(key) && value !== undefined) {
                sanitized[key] = value;
            }
        }

        if (sanitized.executionOrder && !['v0', 'v1'].includes(sanitized.executionOrder)) {
            delete sanitized.executionOrder;
        }

        return Object.keys(sanitized).length > 0 ? sanitized : undefined;
    }

    /**
     * Returns available workflow templates from the templates.config.json file.
     * Used by the frontend to display template selection UI.
     */
    async getAvailableTemplates(): Promise<any> {
        try {
            const configPath = this.resolveTemplatePath('metadata', 'templates.config.json');
            this.logger.debug(`Loading templates config from: ${configPath}`);
            const content = await readFile(configPath, 'utf-8');
            return JSON.parse(content);
        } catch (error) {
            this.logger.error(`Failed to load templates config: ${error.message}`);
            throw new Error('Templates configuration not found');
        }
    }

    /**
     * Loads a workflow template from the disk.
     * Looks up the file path from templates.config.json using the template ID.
     * @param templateId The ID of the template (e.g., 'telegram-intelligent')
     */
    private async loadTemplateFromDisk(templateId: string): Promise<any> {
        try {
            // 1. Load config to find the file path
            const config = await this.getAvailableTemplates();
            let templateFile = '';

            // Search in all categories
            for (const category in config.templates) {
                const found = config.templates[category].find((t: any) => t.id === templateId);
                if (found) {
                    templateFile = found.file;
                    break;
                }
            }

            if (!templateFile) {
                // Fallback: try using ID as filename if not found in config (legacy support)
                templateFile = `${templateId}.json`;
                this.logger.warn(`Template ID '${templateId}' not found in config, trying fallback filename: ${templateFile}`);
            }

            const filePath = this.resolveTemplatePath(templateFile);
            this.logger.debug(`Loading template from: ${filePath}`);
            const content = await readFile(filePath, 'utf-8');
            return JSON.parse(content);
        } catch (error) {
            this.logger.error(`Failed to load template '${templateId}': ${error.message}`);
            throw new Error(`Template '${templateId}' not found`);
        }
    }

    /**
     * Replaces {{VARIABLES}} in the template with actual values.
     * @param template The template object
     * @param variables Key-value map of variables
     */
    /**
     * Replaces {{VARIABLES}} in the template with actual values.
     * @param template The template object
     * @param variables Key-value map of variables
     */
    private replaceVariables(template: any, variables: Record<string, any>): any {
        let json = JSON.stringify(template);

        // Pre-process variables: if GOOGLE_SHEET_ID is an object with sheetName, sync it to SHEET_NAME
        // This handles cases where WorkflowsService might pass the full result object
        if (variables.GOOGLE_SHEET_ID && typeof variables.GOOGLE_SHEET_ID === 'object' && 'sheetName' in variables.GOOGLE_SHEET_ID) {
            const resultObj = variables.GOOGLE_SHEET_ID as any;
            if (resultObj.sheetName) {
                this.logger.log(`Syncing SHEET_NAME from GOOGLE_SHEET_ID object: ${resultObj.sheetName}`);
                variables.SHEET_NAME = resultObj.sheetName;
            }
        }

        for (const [key, value] of Object.entries(variables)) {
            // Ensure value is a string or primitive we can safely inject
            let stringValue = String(value);

            // If the value is an object (and not null)
            if (typeof value === 'object' && value !== null) {
                // Check if it's the specific sheet result object (defensive programming)
                if ('spreadsheetId' in value) {
                    stringValue = String((value as any).spreadsheetId);
                } else {
                    // Otherwise stringify it completely to avoid [object Object]
                    stringValue = JSON.stringify(value);
                }
            }

            // Special handling for IDs that might be objects like { id: '...' } by mistake, though unlikely here.

            const regex = new RegExp(`{{${key}}}`, 'g');
            json = json.replace(regex, stringValue);
        }

        try {
            return JSON.parse(json);
        } catch (e) {
            this.logger.error(`Failed to parse workflow JSON after variable replacement: ${e.message}`);
            // Fallback: detailed logging to debug
            this.logger.debug(`Broken JSON snippet: ${json.substring(0, 500)}...`);
            throw new Error('Failed to generate valid workflow JSON');
        }
    }

    private isWorkflowShape(candidate: any): boolean {
        return (
            !!candidate &&
            typeof candidate === 'object' &&
            !Array.isArray(candidate) &&
            Array.isArray(candidate.nodes)
        );
    }

    private resolveAiWorkflowPayload(payload: any): Record<string, any> | null {
        if (!payload) {
            return null;
        }

        if (typeof payload === 'string') {
            try {
                const parsed = JSON.parse(payload);
                return this.resolveAiWorkflowPayload(parsed);
            } catch {
                return null;
            }
        }

        if (typeof payload !== 'object' || Array.isArray(payload)) {
            return null;
        }

        const firstLevelCandidates: any[] = [
            payload,
            payload.workflow,
            payload.n8nWorkflowJson,
            payload.data?.workflow,
        ];

        for (const candidate of firstLevelCandidates) {
            if (this.isWorkflowShape(candidate)) {
                return candidate as Record<string, any>;
            }
        }

        for (const candidate of firstLevelCandidates) {
            if (typeof candidate === 'string') {
                try {
                    const parsed = JSON.parse(candidate);
                    if (this.isWorkflowShape(parsed)) {
                        return parsed as Record<string, any>;
                    }
                } catch {
                    // ignore malformed nested JSON strings
                }
            }
        }

        for (const candidate of firstLevelCandidates) {
            if (candidate && typeof candidate === 'object' && this.isWorkflowShape(candidate.workflow)) {
                return candidate.workflow as Record<string, any>;
            }
        }

        for (const candidate of firstLevelCandidates) {
            if (candidate && typeof candidate === 'object' && typeof candidate.workflow === 'string') {
                try {
                    const parsed = JSON.parse(candidate.workflow);
                    if (this.isWorkflowShape(parsed)) {
                        return parsed as Record<string, any>;
                    }
                } catch {
                    // ignore malformed nested workflow string
                }
            }
        }

        return null;
    }

    private summarizeWorkflowForLogs(workflow: Record<string, any>): {
        nodeCount: number;
        connectionKeys: number;
        minX: number;
        maxX: number;
        minY: number;
        maxY: number;
    } {
        const nodes = Array.isArray(workflow?.nodes) ? workflow.nodes : [];
        const coords = nodes
            .map((node: any) => {
                const pos = node?.position;
                if (!Array.isArray(pos) || pos.length < 2) return null;
                const x = Number(pos[0]);
                const y = Number(pos[1]);
                if (!Number.isFinite(x) || !Number.isFinite(y)) return null;
                return { x, y };
            })
            .filter((item): item is { x: number; y: number } => !!item);

        const xs = coords.map((c) => c.x);
        const ys = coords.map((c) => c.y);

        return {
            nodeCount: nodes.length,
            connectionKeys:
                workflow?.connections && typeof workflow.connections === 'object'
                    ? Object.keys(workflow.connections).length
                    : 0,
            minX: xs.length ? Math.min(...xs) : 0,
            maxX: xs.length ? Math.max(...xs) : 0,
            minY: ys.length ? Math.min(...ys) : 0,
            maxY: ys.length ? Math.max(...ys) : 0,
        };
    }

    private sanitizeWorkflowForStorage(workflow: any): Record<string, any> {
        if (!workflow || typeof workflow !== 'object' || Array.isArray(workflow)) {
            return {
                name: `Workflow-${Date.now()}`,
                nodes: [],
                connections: {},
                settings: {},
            };
        }

        const safe: Record<string, any> = {
            name: typeof workflow.name === 'string' && workflow.name.trim().length > 0
                ? workflow.name
                : `Workflow-${Date.now()}`,
            nodes: Array.isArray(workflow.nodes) ? workflow.nodes : [],
            connections:
                workflow.connections && typeof workflow.connections === 'object' && !Array.isArray(workflow.connections)
                    ? workflow.connections
                    : {},
            settings:
                workflow.settings && typeof workflow.settings === 'object' && !Array.isArray(workflow.settings)
                    ? workflow.settings
                    : {},
        };

        return safe;
    }

    private async sleep(ms: number): Promise<void> {
        await new Promise((resolve) => setTimeout(resolve, ms));
    }

    private async getWorkflowWithRetry(
        n8nWorkflowId: string,
        expectedNodeCount: number,
    ): Promise<any> {
        const maxAttempts = expectedNodeCount > 0 ? 6 : 1;
        let lastWorkflow: any = null;

        for (let attempt = 1; attempt <= maxAttempts; attempt++) {
            try {
                const workflow = await this.getWorkflow(n8nWorkflowId);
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

                this.logger.warn(
                    `Workflow ${n8nWorkflowId} fetched without nodes on attempt ${attempt}/${maxAttempts}; retrying...`,
                );
            } catch (error: any) {
                if (attempt === maxAttempts) {
                    throw error;
                }
                this.logger.warn(
                    `Retrying workflow fetch ${n8nWorkflowId} after error on attempt ${attempt}/${maxAttempts}: ${error?.message || error}`,
                );
            }

            await this.sleep(Math.min(1200, 250 * attempt));
        }

        return lastWorkflow;
    }

    /**
     * Creates a Telegram API credential in n8n.
     * @param botToken The Telegram Bot Token from @BotFather
     * @param name Label for this credential in n8n
     * @returns The credential ID created in n8n
     */
    async createTelegramCredential(botToken: string, name: string): Promise<string> {
        if (!this.n8nApiKey) {
            this.logger.warn('N8N_API_KEY not set — cannot create credential');
            return 'mock-credential-id';
        }

        try {
            const response = await axios.post(
                `${this.n8nUrl}/credentials`,
                {
                    name: `Telegram - ${name} - ${Date.now()}`,
                    type: 'telegramApi',
                    data: {
                        accessToken: botToken,
                    },
                },
                { headers: this.headers },
            );

            const credentialId = response.data.id;
            this.logger.log(`Telegram credential created in n8n: ${credentialId}`);
            return credentialId;
        } catch (error) {
            this.logger.error('Failed to create Telegram credential in n8n', error?.message);
            throw error;
        }
    }

    /**
     * Creates a native Groq API credential in n8n.
     */
    async createGroqCredential(): Promise<string> {
        const groqKey = this.configService.get<string>('GROQ_API_KEY');
        if (!this.n8nApiKey || !groqKey) {
            this.logger.warn('N8N_API_KEY or GROQ_API_KEY not set — cannot create credential');
            return 'mock-groq-cred-id';
        }

        try {
            const response = await axios.post(
                `${this.n8nUrl}/credentials`,
                {
                    name: `Groq Api - ${Date.now()}`,
                    type: 'groqApi',
                    data: {
                        apiKey: groqKey,
                    },
                },
                { headers: this.headers },
            );

            const credentialId = response.data.id;
            this.logger.log(`Groq credential created in n8n: ${credentialId}`);
            return credentialId;
        } catch (error) {
            this.logger.error('Failed to create Groq credential in n8n', error?.message);
            return 'failed-groq-cred-id';
        }
    }

    /**
     * Creates a Pinecone API credential in n8n.
     */
    async createPineconeCredential(): Promise<string> {
        const pineconeKey = this.configService.get<string>('PINECONE_API_KEY');
        if (!this.n8nApiKey || !pineconeKey) {
            this.logger.warn('N8N_API_KEY or PINECONE_API_KEY not set — cannot create Pinecone credential');
            return 'mock-pinecone-cred-id';
        }

        try {
            const response = await axios.post(
                `${this.n8nUrl}/credentials`,
                {
                    name: `Pinecone Api - ${Date.now()}`,
                    type: 'pineconeApi',
                    data: {
                        apiKey: pineconeKey,
                    },
                },
                { headers: this.headers },
            );

            const credentialId = response.data.id;
            this.logger.log(`Pinecone credential created in n8n: ${credentialId}`);
            return credentialId;
        } catch (error) {
            this.logger.error('Failed to create Pinecone credential in n8n', error?.message);
            return 'failed-pinecone-cred-id';
        }
    }

    /**
     * Creates a Google Gemini (PaLM) API credential in n8n.
     * Used by LangChain nodes: lmChatGoogleGemini, embeddingsGoogleGemini
     * Note: n8n's googlePalmApi credential type requires `host` in addition to `apiKey`.
     */
    async createGeminiCredential(): Promise<string> {
        const geminiKey = this.configService.get<string>('GEMINI_API_KEY');
        if (!this.n8nApiKey || !geminiKey) {
            this.logger.warn('N8N_API_KEY or GEMINI_API_KEY not set — cannot create Gemini credential');
            return 'mock-gemini-cred-id';
        }

        try {
            const response = await axios.post(
                `${this.n8nUrl}/credentials`,
                {
                    name: `Google Gemini - ${Date.now()}`,
                    type: 'googlePalmApi',
                    data: {
                        apiKey: geminiKey,
                        host: 'https://generativelanguage.googleapis.com',
                    },
                },
                { headers: this.headers },
            );

            const credentialId = response.data.id;
            this.logger.log(`Gemini credential created in n8n: ${credentialId}`);
            return credentialId;
        } catch (error) {
            this.logger.error('Failed to create Gemini credential in n8n', error?.response?.data || error?.message);
            return 'failed-gemini-cred-id';
        }
    }

    /**
     * Creates an HTTP Basic Auth credential in n8n for Twilio API.
     * @param accountSid Twilio Account SID (used as username)
     * @param authToken Twilio Auth Token (used as password)
     * @param name Label for this credential in n8n
     * @returns The credential ID created in n8n
     */
    async createTwilioCredential(accountSid: string, authToken: string, name: string): Promise<string> {
        if (!this.n8nApiKey) {
            this.logger.warn('N8N_API_KEY not set — cannot create Twilio credential');
            return 'mock-twilio-cred-id';
        }

        try {
            const response = await axios.post(
                `${this.n8nUrl}/credentials`,
                {
                    name: `Twilio - ${name} - ${Date.now()}`,
                    type: 'httpBasicAuth',
                    data: {
                        user: accountSid,
                        password: authToken,
                    },
                },
                { headers: this.headers },
            );

            const credentialId = response.data.id;
            this.logger.log(`Twilio credential created in n8n: ${credentialId}`);
            return credentialId;
        } catch (error) {
            this.logger.error('Failed to create Twilio credential in n8n', error?.message);
            throw error;
        }
    }

    /**
     * Generates an n8n workflow JSON by loading a template and replacing variables.
     */
    async generateWorkflow(templateId: string, config: any): Promise<Record<string, any>> {
        this.logger.log(`Generating workflow from template "${templateId}"`);

        // 1. Load template
        const template = await this.loadTemplateFromDisk(templateId);

        // 2. Build variables map
        // We expect config to contain all necessary keys, but we can add defaults here
        const variables = {
            ...config,
            // Ensure some defaults if not present
            WEBHOOK_ID: config.WEBHOOK_ID || randomUUID(),
        };

        // 3. Replace
        const workflow = this.replaceVariables(template, variables);

        // Ensure workflow has a name (append template suffix for clarity)
        if (config.BOT_NAME) {
            const templateSuffix = this.getTemplateSuffix(templateId);
            workflow.name = `${config.BOT_NAME}${templateSuffix}`;
        }

        // Ensure workflow has settings
        if (!workflow.settings) {
            workflow.settings = { executionOrder: 'v1' };
        }

        return workflow;
    }

    /**
     * Returns a display suffix for workflow name based on the template ID.
     * @param templateId Template identifier
     */
    private getTemplateSuffix(templateId: string): string {
        const suffixMap: Record<string, string> = {
            'telegram-lead-collector': ' - Lead Collector',
            'telegram-faq': ' - FAQ Bot',
            'telegram-appointment': ' - Appointment Booking',
            'telegram-commands': ' - Command Bot',
            'telegram-intelligent': ' - AI Assistant',
            'whatsapp-lead-collector': ' - WA Lead Collector',
            'whatsapp-faq': ' - WA FAQ Bot',
            'whatsapp-appointment': ' - WA Appointment',
            'whatsapp-commands': ' - WA Command Bot',
            'whatsapp-intelligent': ' - WA AI Assistant',
            'discord-lead-collector': ' - Discord Lead Collector',
            'discord-faq': ' - Discord FAQ Bot',
            'discord-appointment': ' - Discord Appointment',
            'discord-commands': ' - Discord Command Bot',
            'discord-intelligent': ' - Discord AI Assistant',
        };
        return suffixMap[templateId] || '';
    }

    /**
     * Deploys a workflow to the n8n instance and activates it.
     * @param workflowJson The complete n8n workflow JSON
     * @param stripCredentials If true, remove node credentials before deploy (for restore/migration only)
     * @returns Object with the n8n workflow ID and active status
     */
    async deployWorkflow(
        workflowJson: Record<string, any>,
        autoActivate = true,
        stripCredentials = false,
    ): Promise<{ id: string; active: boolean }> {
        if (!this.n8nApiKey) {
            this.logger.warn('N8N_API_KEY not set — skipping deployment');
            return { id: 'mock-n8n-id', active: false };
        }

        try {
            this.logger.debug(`Deploying workflow JSON for "${workflowJson.name}"`);

            // STRICT WHITELIST: n8n API only accepts these exact fields
            // Any other fields will cause: "request/body must NOT have additional properties"
            const workflowPayload: Record<string, any> = {};
            
            const ALLOWED_FIELDS = ['name', 'nodes', 'connections', 'settings', 'staticData'];
            
            for (const field of ALLOWED_FIELDS) {
                if (field in workflowJson && workflowJson[field] !== undefined) {
                    workflowPayload[field] = workflowJson[field];
                }
            }

            // Strip stale credential IDs from restored JSON when explicitly requested.
            // Those IDs are instance-specific and often invalid after n8n data reset.
            if (stripCredentials && Array.isArray(workflowPayload.nodes)) {
                workflowPayload.nodes = workflowPayload.nodes.map((node: any) => {
                    if (node && typeof node === 'object' && 'credentials' in node) {
                        const { credentials, ...rest } = node;
                        return rest;
                    }
                    return node;
                });
            }
            
            // Ensure REQUIRED fields always exist
            if (!workflowPayload.name) {
                workflowPayload.name = `Workflow-${Date.now()}`;
            }
            if (!workflowPayload.nodes) {
                workflowPayload.nodes = [];
            }
            if (!workflowPayload.connections) {
                workflowPayload.connections = {};
            }
            const sanitizedSettings = this.sanitizeWorkflowSettings(workflowPayload.settings);
            workflowPayload.settings = sanitizedSettings || {};
            
            this.logger.debug(`Deploying with ONLY these fields: ${Object.keys(workflowPayload).join(', ')}`);

            const createRes = await axios.post(
                `${this.n8nUrl}/workflows`,
                workflowPayload,
                { headers: this.headers },
            );
            const workflowId = createRes.data.id;
            this.logger.log(`Workflow created in n8n: ${workflowId}`);

            // 2. Activate it (optional for manual/empty workflows)
            if (autoActivate) {
                await axios.post(
                    `${this.n8nUrl}/workflows/${workflowId}/activate`,
                    {},
                    { headers: this.headers },
                );
                this.logger.log(`Workflow ${workflowId} activated`);
            }

            return { id: workflowId, active: autoActivate };
        } catch (error) {
            this.logger.error(`Failed to deploy/activate workflow: ${error?.message}`);
            if (error?.response?.data) {
                this.logger.error(`N8n Error Details: ${JSON.stringify(error.response.data)}`);
            }
            throw error;
        }
    }

    /**
     * Full pipeline: create credential → generate JSON → deploy & activate.
     * Supports Telegram (native) and WhatsApp (Twilio) platforms.
     * @param botName Name of the bot
     * @param prompt AI system prompt
     * @param telegramToken Telegram Bot Token (empty for WhatsApp)
     * @param templateId Template ID (e.g. 'telegram-intelligent' or 'whatsapp-intelligent')
     * @param metadata Platform-specific metadata
     */
    async createAndDeploy(
        botName: string,
        prompt: string,
        telegramToken: string,
        templateId: string = 'telegram-intelligent',
        metadata: Record<string, any> = {}
    ): Promise<{ n8nWorkflowId: string; n8nActive: boolean; n8nCredentialId: string; n8nWorkflowJson: any }> {

        const isManual = templateId === 'manual';
        const isWhatsApp = templateId.startsWith('whatsapp-');
        const isDiscord = templateId.startsWith('discord-');

        // Step 1: Create platform credential
        let platformCredId: string = '';
        if (isManual) {
            platformCredId = 'manual-no-credential';
        } else if (isWhatsApp) {
            const twilioSid = metadata.twilioAccountSid || metadata.TWILIO_ACCOUNT_SID;
            const twilioAuth = metadata.twilioAuthToken || metadata.TWILIO_AUTH_TOKEN;
            if (!twilioSid || !twilioAuth) {
                throw new Error('Twilio Account SID and Auth Token are required for WhatsApp workflows');
            }
            platformCredId = await this.createTwilioCredential(twilioSid, twilioAuth, botName);
        } else if (isDiscord) {
            platformCredId = metadata.DISCORD_CREDENTIAL_ID || '';
        } else {
            platformCredId = await this.createTelegramCredential(telegramToken, botName);
        }

        // Step 2: Create Groq credential (used by both platforms)
        const groqCredId = isManual ? '' : await this.createGroqCredential();

        // Step 3: Create Pinecone + Gemini credentials if it's a RAG template
        const isRag = !isManual && templateId.includes('rag-agent');
        let pineconeCredId = '';
        let geminiCredId = '';
        if (isRag) {
            pineconeCredId = await this.createPineconeCredential();
            geminiCredId = await this.createGeminiCredential();
        }

        // Helper function to safely escape strings that will be injected directly inside JSON string quotes
        const escapeJson = (str: string) => String(str || '')
            .replace(/\\/g, '\\\\')
            .replace(/\n/g, '\\\\n')
            .replace(/"/g, '\\"');

        const commands = metadata.commands || [
            { command: '/ping', description: 'Test the bot', response: 'Pong!' },
            { command: '/hello', description: 'Greeting', response: 'Hello there!' }
        ];

        const config: Record<string, any> = {
            ...metadata,
            BOT_NAME: escapeJson(botName),
            BOT_NAME_DISPLAY: escapeJson(botName),
            // Double escape newlines for n8n JSON parsing
            SYSTEM_PROMPT: escapeJson(prompt),
            GROQ_CREDENTIAL_ID: groqCredId,
            GOOGLE_SHEETS_CREDENTIAL_ID: metadata.googleSheetsCredId || metadata.googleSheetsCredentialsId || '',
            GOOGLE_CALENDAR_CREDENTIAL_ID: metadata.GOOGLE_CALENDAR_CREDENTIAL_ID || metadata.googleCalendarCredId || metadata.googleSheetsCredId || '',
            GMAIL_CREDENTIAL_ID: metadata.gmailCredId || metadata.googleSheetsCredId || '',
            AI_MODEL: 'llama-3.3-70b-versatile',
            WEBHOOK_ID: metadata.WEBHOOK_ID || randomUUID(),
            COMMANDS_JSON: escapeJson(JSON.stringify(commands)),
            FALLBACK_MESSAGE: escapeJson(metadata.fallbackMessage || metadata.FALLBACK_MESSAGE || "Désolé, je n'ai pas trouvé de réponse. Un agent va vous répondre."),
            LEAD_EMAIL_RECIPIENT: metadata.ADMIN_EMAIL || metadata.recipient || metadata.LEAD_EMAIL_RECIPIENT || 'admin@example.com',
            SLOT_DURATION: metadata.SLOT_DURATION || metadata.slotDuration || 60,
            WORK_START_HOUR: metadata.WORK_START_HOUR || metadata.workStartHour || 9,
            WORK_END_HOUR: metadata.WORK_END_HOUR || metadata.workEndHour || 18,
            NOTIFICATION_EMAIL: metadata.NOTIFICATION_EMAIL || metadata.notificationEmail || metadata.ADMIN_EMAIL || 'admin@example.com',
            GOOGLE_CALENDAR_ID: metadata.GOOGLE_CALENDAR_ID || metadata.googleCalendarId || 'primary',
            PUBLIC_KEY: metadata.PUBLIC_KEY || metadata.discordPublicKey || '',
            PINECONE_CREDENTIAL_ID: pineconeCredId,
            PINECONE_INDEX: this.configService.get<string>('PINECONE_INDEX') ||
                this.configService.get<string>('PINECONE_INDEX_NAME') ||
                'knowledge-bases',
            PINECONE_NAMESPACE: `kb_${metadata.WEBHOOK_ID || randomUUID()}`,
            GEMINI_CREDENTIAL_ID: geminiCredId,
        };

        // Platform-specific variables
        if (isManual) {
            config.PLATFORM = 'manual';
        } else if (isWhatsApp) {
            config.TWILIO_CREDENTIAL_ID = platformCredId;
            config.TWILIO_ACCOUNT_SID = metadata.twilioAccountSid || metadata.TWILIO_ACCOUNT_SID;
            config.WHATSAPP_NUMBER = metadata.whatsappNumber || metadata.WHATSAPP_NUMBER || '';
            config.PLATFORM = 'whatsapp';
        } else if (isDiscord) {
            config.BOT_TOKEN = metadata.BOT_TOKEN || telegramToken;
            config.APPLICATION_ID = metadata.APPLICATION_ID || metadata.applicationId || '';
            config.DISCORD_CREDENTIAL_ID = platformCredId;
            config.PLATFORM = 'discord';
        } else {
            config.BOT_TOKEN = telegramToken;
            config.TELEGRAM_CREDENTIAL_ID = platformCredId;
            config.PLATFORM = 'telegram';
        }

        // Step 4: Generate or Use AI-Generated workflow JSON
        let workflowJson: any;
        const resolvedAiWorkflow = this.resolveAiWorkflowPayload(metadata.aiGeneratedWorkflow);

        if (isManual && metadata.aiGeneratedWorkflow) {
            if (!resolvedAiWorkflow) {
                throw new Error('Invalid aiGeneratedWorkflow payload: expected workflow with nodes/connections');
            }
            if (!Array.isArray(resolvedAiWorkflow.nodes) || resolvedAiWorkflow.nodes.length === 0) {
                throw new Error('Invalid aiGeneratedWorkflow payload: workflow has no nodes');
            }
            const inputSummary = this.summarizeWorkflowForLogs(resolvedAiWorkflow);
            this.logger.log(`AI workflow payload resolved (manual mode): ${JSON.stringify(inputSummary)}`);
            this.logger.log('Using AI-generated workflow JSON in manual mode');
            workflowJson = this.replaceVariables(resolvedAiWorkflow, config);
            workflowJson.name = workflowJson.name || botName;
            workflowJson.settings = workflowJson.settings || { executionOrder: 'v1' };
        } else if (isManual) {
            workflowJson = {
                name: botName,
                nodes: [],
                connections: {},
                settings: { executionOrder: 'v1' },
            };
        } else if (metadata.aiGeneratedWorkflow) {
            if (!resolvedAiWorkflow) {
                throw new Error('Invalid aiGeneratedWorkflow payload: expected workflow with nodes/connections');
            }
            if (!Array.isArray(resolvedAiWorkflow.nodes) || resolvedAiWorkflow.nodes.length === 0) {
                throw new Error('Invalid aiGeneratedWorkflow payload: workflow has no nodes');
            }
            const inputSummary = this.summarizeWorkflowForLogs(resolvedAiWorkflow);
            this.logger.log(`AI workflow payload resolved (template mode): ${JSON.stringify(inputSummary)}`);
            this.logger.log('Using AI-generated workflow JSON from RAG');
            workflowJson = this.replaceVariables(resolvedAiWorkflow, config);
        } else {
            workflowJson = await this.generateWorkflow(templateId, config);
        }

        const generatedSummary = this.summarizeWorkflowForLogs(workflowJson);
        this.logger.log(`Workflow before n8n deploy: ${JSON.stringify(generatedSummary)}`);

        // Step 5: Deploy & activate
        const { id, active } = await this.deployWorkflow(workflowJson, !isManual);


        // Step 6: Fetch the full deployed workflow JSON for storage in DB
        let fullN8nJson = workflowJson;
        try {
            const expectedNodeCount = Array.isArray(workflowJson?.nodes) ? workflowJson.nodes.length : 0;
            fullN8nJson = await this.getWorkflowWithRetry(id, expectedNodeCount);

            const fetchedNodeCount = Array.isArray(fullN8nJson?.nodes) ? fullN8nJson.nodes.length : 0;
            if (expectedNodeCount > 0 && fetchedNodeCount === 0) {
                this.logger.warn(
                    `Workflow ${id} fetched empty after create (expected ~${expectedNodeCount} nodes). Re-applying workflow payload...`,
                );
                await this.updateWorkflow(id, workflowJson);
                await this.sleep(450);
                fullN8nJson = await this.getWorkflowWithRetry(id, expectedNodeCount);
            }

            const fetchedSummary = this.summarizeWorkflowForLogs(fullN8nJson);
            this.logger.log(`Workflow fetched from n8n after deploy: ${JSON.stringify(fetchedSummary)}`);
        } catch {
            this.logger.warn(`Could not fetch full workflow JSON for ${id}, using generated instead`);
        }

        const sanitizedForStorage = this.sanitizeWorkflowForStorage(fullN8nJson);

        return {
            n8nWorkflowId: id,
            n8nActive: active,
            n8nCredentialId: platformCredId,
            n8nWorkflowJson: sanitizedForStorage,
        };
    }

    /**
     * Lists all workflows in n8n.
     */
    async listWorkflows(): Promise<any[]> {
        try {
            const res = await axios.get(`${this.n8nUrl}/workflows`, { headers: this.headers });
            return res.data?.data || res.data || [];
        } catch (error) {
            this.logger.error(`Failed to list n8n workflows: ${error?.message}`);
            return [];
        }
    }

    /**
     * Fetches a single workflow by its n8n ID.
     */
    async getWorkflow(n8nWorkflowId: string): Promise<any> {
        try {
            const res = await axios.get(`${this.n8nUrl}/workflows/${n8nWorkflowId}`, { headers: this.headers });
            return res.data;
        } catch (error) {
            this.logger.error(`Failed to get n8n workflow ${n8nWorkflowId}: ${error?.message}`);
            throw error;
        }
    }

    /**
     * Updates an existing workflow in n8n.
     */
    async updateWorkflow(n8nWorkflowId: string, workflowJson: any): Promise<any> {
        try {
            // Build minimal safe payload - only include fields n8n accepts in PUT requests
            const safePayload: any = {
                name: workflowJson.name,
                nodes: [],
                connections: {},
            };

            // Clean and validate nodes
            if (workflowJson.nodes && Array.isArray(workflowJson.nodes)) {
                safePayload.nodes = workflowJson.nodes.map((node: any) => {
                    const cleanNode: any = {
                        id: node.id,
                        name: node.name,
                        type: node.type,
                        typeVersion: node.typeVersion || 1,
                        position: node.position || [0, 0],
                        parameters: node.parameters || {},
                    };
                    
                    // Only include these optional fields if they exist
                    if (node.credentials) cleanNode.credentials = node.credentials;
                    if (typeof node.disabled === 'boolean') cleanNode.disabled = node.disabled;
                    if (node.webhookId) cleanNode.webhookId = node.webhookId;
                    
                    return cleanNode;
                });
            }

            // Clean connections: only include valid connection structures
            if (workflowJson.connections && typeof workflowJson.connections === 'object') {
                for (const nodeName in workflowJson.connections) {
                    const conn = workflowJson.connections[nodeName];
                    if (conn && typeof conn === 'object') {
                        safePayload.connections[nodeName] = {};
                        
                        // Only include 'main' type (skip 'error' and other types)
                        if (Array.isArray(conn.main)) {
                            safePayload.connections[nodeName].main = conn.main;
                        }
                    }
                }
            }

            // Only add sanitized settings keys accepted by n8n
            const sanitizedSettings = this.sanitizeWorkflowSettings(workflowJson.settings);
            if (sanitizedSettings) {
                safePayload.settings = sanitizedSettings;
            }
            
            this.logger.debug(`Sending payload to n8n: ${JSON.stringify(safePayload).substring(0, 500)}...`);

            const res = await axios.put(
                `${this.n8nUrl}/workflows/${n8nWorkflowId}`,
                safePayload,
                { headers: this.headers },
            );
            return res.data;
        } catch (error: any) {
            const errorDetails = {
                message: error?.message,
                status: error?.response?.status,
                statusText: error?.response?.statusText,
                data: error?.response?.data,
            };
            this.logger.error(`Failed to update n8n workflow ${n8nWorkflowId}: ${JSON.stringify(errorDetails)}`);
            throw error;
        }
    }

    /**
     * Deletes a workflow from n8n.
     */
    async deleteWorkflow(n8nWorkflowId: string): Promise<void> {
        try {
            await axios.delete(`${this.n8nUrl}/workflows/${n8nWorkflowId}`, { headers: this.headers });
            this.logger.log(`Workflow ${n8nWorkflowId} deleted from n8n`);
        } catch (error) {
            this.logger.error(`Failed to delete n8n workflow ${n8nWorkflowId}: ${error?.message}`);
            // Don't throw if it's already 404
            if (error?.response?.status !== 404) throw error;
        }
    }

    /**
     * Activates a workflow in n8n.
     */
    async activateWorkflow(n8nWorkflowId: string): Promise<any> {
        try {
            const res = await axios.post(
                `${this.n8nUrl}/workflows/${n8nWorkflowId}/activate`,
                {},
                { headers: this.headers },
            );
            this.logger.log(`Workflow ${n8nWorkflowId} activated`);
            return res.data;
        } catch (error) {
            this.logger.error(`Failed to activate workflow ${n8nWorkflowId}: ${error?.message}`);
            throw error;
        }
    }

    /**
     * Deactivates a workflow in n8n.
     */
    async deactivateWorkflow(n8nWorkflowId: string): Promise<any> {
        try {
            const res = await axios.post(
                `${this.n8nUrl}/workflows/${n8nWorkflowId}/deactivate`,
                {},
                { headers: this.headers },
            );
            this.logger.log(`Workflow ${n8nWorkflowId} deactivated`);
            return res.data;
        } catch (error) {
            this.logger.error(`Failed to deactivate workflow ${n8nWorkflowId}: ${error?.message}`);
            throw error;
        }
    }

    /**
     * Gets execution history for a workflow from n8n.
     */
    async getExecutions(n8nWorkflowId: string, limit = 20): Promise<any> {
        try {
            const res = await axios.get(`${this.n8nUrl}/executions`, {
                headers: this.headers,
                params: {
                    workflowId: n8nWorkflowId,
                    limit,
                    includeData: false,
                },
            });
            const executions = res.data?.data || res.data || [];

            // Compute summary stats
            const total = executions.length;
            const success = executions.filter((e: any) => e.status === 'success' || e.finished === true).length;
            const failed = executions.filter((e: any) => e.status === 'error' || e.status === 'failed').length;
            const running = executions.filter((e: any) => e.status === 'running' || e.status === 'waiting' || e.status === 'new').length;

            return {
                executions,
                stats: { total, success, failed, running },
            };
        } catch (error) {
            this.logger.error(`Failed to get executions for ${n8nWorkflowId}: ${error?.message}`);
            return { executions: [], stats: { total: 0, success: 0, failed: 0, running: 0 } };
        }
    }

    /**
     * Lists specific credentials by their IDs.
     * Since global GET /credentials is not supported in n8n v1 API (405).
     */
    async listCredentialsByIds(ids: string[]): Promise<any[]> {
        const results = [];
        for (const id of ids) {
            try {
                if (!id) continue;
                const cred = await this.getCredential(id);
                results.push(cred);
            } catch (error) {
                this.logger.warn(`Failed to fetch credential ${id}: ${error.message}`);
                // Don't add to results but continue
            }
        }
        return results;
    }

    /**
     * Fetches a single credential by its n8n ID.
     */
    async getCredential(credentialId: string): Promise<any> {
        try {
            const res = await axios.get(`${this.n8nUrl}/credentials/${credentialId}`, { headers: this.headers });
            return res.data;
        } catch (error) {
            this.logger.error(`Failed to get n8n credential ${credentialId}: ${error?.message}`);
            throw error;
        }
    }

    /**
     * Lists all credentials stored in n8n.
     * @deprecated n8n v1 REST API (public) does not support global GET /credentials (returns 405).
     * Used only as fallback or if specifically enabled in n8n settings.
     */
    async listCredentials(): Promise<any[]> {
        try {
            const res = await axios.get(`${this.n8nUrl}/credentials`, {
                headers: this.headers,
                params: { limit: 100 }
            });
            return res.data?.data || res.data || [];
        } catch (error) {
            this.logger.error(`Failed to list n8n credentials: ${error?.message}`);
            // Return empty instead of throwing to avoid crashing UI
            return [];
        }
    }

    /**
     * Deletes a credential from n8n.
     */
    async deleteCredential(credentialId: string): Promise<void> {
        try {
            await axios.delete(`${this.n8nUrl}/credentials/${credentialId}`, { headers: this.headers });
            this.logger.log(`Credential ${credentialId} deleted from n8n`);
        } catch (error) {
            this.logger.error(`Failed to delete n8n credential ${credentialId}: ${error?.message}`);
            if (error?.response?.status !== 404) throw error;
        }
    }
}
