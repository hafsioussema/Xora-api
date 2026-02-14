import { Injectable, Logger } from '@nestjs/common';
import { ConfigService } from '@nestjs/config';
import { GroqProvider } from '../adapters/ai/groq.provider';
import axios from 'axios';
import { readFile } from 'fs/promises';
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
     * Returns available workflow templates from the templates.config.json file.
     * Used by the frontend to display template selection UI.
     */
    async getAvailableTemplates(): Promise<any> {
        try {
            const configPath = join(__dirname, '../../n8n_templates/metadata', 'templates.config.json');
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

            const filePath = join(__dirname, '../../n8n_templates', templateFile);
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

        return workflow;
    }

    /**
     * Deploys a workflow to the n8n instance and activates it.
     * @param workflowJson The complete n8n workflow JSON
     * @returns Object with the n8n workflow ID and active status
     */
    async deployWorkflow(workflowJson: Record<string, any>): Promise<{ id: string; active: boolean }> {
        if (!this.n8nApiKey) {
            this.logger.warn('N8N_API_KEY not set — skipping deployment');
            return { id: 'mock-n8n-id', active: false };
        }

        try {
            this.logger.debug(`Deploying workflow JSON for "${workflowJson.name}"`);

            // 1. Create the workflow
            const workflowPayload = { ...workflowJson };
            // Remove readonly or problematic fields not accepted by n8n create API
            delete (workflowPayload as any).id;
            delete (workflowPayload as any).createdAt;
            delete (workflowPayload as any).updatedAt;
            delete (workflowPayload as any).triggerCount;
            delete (workflowPayload as any).active;
            delete (workflowPayload as any).tags;
            delete (workflowPayload as any).staticData;
            delete (workflowPayload as any).pinData;
            delete (workflowPayload as any).meta;

            const createRes = await axios.post(
                `${this.n8nUrl}/workflows`,
                workflowPayload,
                { headers: this.headers },
            );
            const workflowId = createRes.data.id;
            this.logger.log(`Workflow created in n8n: ${workflowId}`);

            // 2. Activate it
            await axios.post(
                `${this.n8nUrl}/workflows/${workflowId}/activate`,
                {},
                { headers: this.headers },
            );
            this.logger.log(`Workflow ${workflowId} activated`);

            return { id: workflowId, active: true };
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
     * @param botName Name of the bot
     * @param prompt AI system prompt
     * @param telegramToken Telegram Bot Token
     * @param templateId Optional template ID (default: telegram/intelligent-assistant)
     */
    async createAndDeploy(
        botName: string,
        prompt: string,
        telegramToken: string,
        templateId: string = 'telegram/intelligent-assistant',
        metadata: Record<string, any> = {}
    ): Promise<{ n8nWorkflowId: string; n8nActive: boolean; n8nCredentialId: string }> {

        // Step 1: Create Telegram credential
        const telegramCredId = await this.createTelegramCredential(telegramToken, botName);

        // Step 2: Create Groq credential
        const groqCredId = await this.createGroqCredential();

        // Step 3: Prepare config for template
        const commands = metadata.commands || [
            { command: '/ping', description: 'Test the bot', response: 'Pong!' },
            { command: '/hello', description: 'Greeting', response: 'Hello there!' }
        ];

        const config = {
            ...metadata,
            BOT_NAME: botName,
            BOT_TOKEN: telegramToken,
            // Double escape newlines for n8n JSON parsing: \n -> \\n -> \\\\n
            SYSTEM_PROMPT: prompt
                .replace(/\\/g, '\\\\')
                .replace(/\n/g, '\\\\n')
                .replace(/"/g, '\\"'),
            TELEGRAM_CREDENTIAL_ID: telegramCredId,
            GROQ_CREDENTIAL_ID: groqCredId,
            GOOGLE_SHEETS_CREDENTIAL_ID: metadata.googleSheetsCredId || metadata.googleSheetsCredentialsId || '',
            GOOGLE_CALENDAR_CREDENTIAL_ID: metadata.googleSheetsCredId || '', // Same OAuth cred
            GMAIL_CREDENTIAL_ID: metadata.googleSheetsCredId || '', // Same OAuth cred
            AI_MODEL: 'llama-3.3-70b-versatile',
            WEBHOOK_ID: randomUUID(),
            // Serialize commands and escape for JSON string injection
            COMMANDS_JSON: JSON.stringify(commands)
                .replace(/\\/g, '\\\\') // Escape backslashes first
                .replace(/"/g, '\\"'),  // Escape quotes
            FALLBACK_MESSAGE: metadata.fallbackMessage || metadata.FALLBACK_MESSAGE || "Désolé, je n'ai pas trouvé de réponse. Un agent va vous répondre.",
        };

        // Step 4: Generate the workflow JSON
        const workflowJson = await this.generateWorkflow(templateId, config);

        // Step 5: Deploy & activate
        const { id, active } = await this.deployWorkflow(workflowJson);

        return {
            n8nWorkflowId: id,
            n8nActive: active,
            n8nCredentialId: telegramCredId,
        };
    }
}
