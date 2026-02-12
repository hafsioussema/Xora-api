import { Injectable, Logger } from '@nestjs/common';
import { ConfigService } from '@nestjs/config';
import { GroqProvider } from '../adapters/ai/groq.provider';
import axios from 'axios';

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
                    name: `Telegram - ${name}`,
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
     * Generates an n8n workflow JSON based on the user-provided template (LangChain Agent).
     * Structure: Trigger -> Agent -> Response.
     * Agent is connected to: Memory + Groq Model.
     */
    generateWorkflowJson(botName: string, prompt: string, telegramCredId: string, groqCredId: string): Record<string, any> {
        this.logger.log(`Generating n8n workflow JSON (LangChain Template) for "${botName}"`);

        // Escape prompt for JSON safely if needed, though n8n handles expressions usually.
        // We will pass the prompt as the "text" input to the agent or as a system message?
        // The template has "text": "={{ $json.message.text }}" in Agent parameters.
        // Where does the SYSTEM PROMPT go?
        // The template provided doesn't show a specific "system message" field in the AI Agent node parameters.
        // Standard LangChain Agent node has "System Message" or "Instructions".
        // In the provided JSON, "parameters" for "AI Agent" has "promptType": "define".
        // But "text" is the *Input*.
        // If "promptType" is "define", there should be a "text" field for the system prompt?
        // Wait, the template says: `"text": "={{ $json.message.text }}"`. This is the User Input.
        // It seems the template provided might be missing the custom system prompt configuration or uses default.
        // However, I will inject the `prompt` as a System Message if the node supports it.
        // The type `@n8n/n8n-nodes-langchain.agent` usually has `options: { systemMessage: "..." }`.
        // I'll add `systemMessage` to options.

        return {
            name: botName,
            nodes: [
                {
                    parameters: {
                        updates: ['message'],
                        additionalFields: {},
                    },
                    id: 'telegram-trigger', // standardized ID
                    name: 'Telegram Trigger',
                    type: 'n8n-nodes-base.telegramTrigger',
                    typeVersion: 1.1,
                    position: [-544, -32],
                    webhookId: '92725fff-d1e5-4e11-98cf-16bfc9a4fed1', // n8n generates this on import usually
                    credentials: {
                        telegramApi: {
                            id: telegramCredId,
                            name: `Telegram - ${botName}`,
                        },
                    },
                },
                {
                    parameters: {
                        chatId: '={{ $("Telegram Trigger").item.json.message.chat.id }}',
                        text: '={{ $json.output }}',
                        additionalFields: {
                            appendAttribution: false,
                        },
                    },
                    id: 'telegram-response',
                    name: 'Telegram Response',
                    type: 'n8n-nodes-base.telegram',
                    typeVersion: 1.2,
                    position: [16, -32],
                    credentials: {
                        telegramApi: {
                            id: telegramCredId,
                            name: `Telegram - ${botName}`,
                        },
                    },
                },
                {
                    parameters: {
                        promptType: 'define',
                        text: '={{ $json.message.text }}',
                        options: {
                            systemMessage: prompt, // Injecting the system prompt here
                        },
                    },
                    type: '@n8n/n8n-nodes-langchain.agent',
                    typeVersion: 3.1,
                    position: [-320, -32],
                    id: 'ai-agent',
                    name: 'AI Agent',
                },
                {
                    parameters: {
                        sessionIdType: 'customKey',
                        sessionKey: '={{ $json.message.from.id }}',
                    },
                    type: '@n8n/n8n-nodes-langchain.memoryBufferWindow',
                    typeVersion: 1.3,
                    position: [-320, 176],
                    id: 'simple-memory',
                    name: 'Simple Memory',
                },
                {
                    parameters: {
                        model: 'llama-3.3-70b-versatile', // As per template
                        options: {},
                    },
                    type: '@n8n/n8n-nodes-langchain.lmChatGroq',
                    typeVersion: 1,
                    position: [-464, 176],
                    id: 'groq-chat-model',
                    name: 'Groq Chat Model',
                    credentials: {
                        groqApi: {
                            id: groqCredId,
                            name: 'Groq account',
                        },
                    },
                },
            ],
            connections: {
                'Telegram Trigger': {
                    main: [
                        [
                            {
                                node: 'AI Agent',
                                type: 'main',
                                index: 0,
                            },
                        ],
                    ],
                },
                'AI Agent': {
                    main: [
                        [
                            {
                                node: 'Telegram Response',
                                type: 'main',
                                index: 0,
                            },
                        ],
                    ],
                },
                'Simple Memory': {
                    ai_memory: [
                        [
                            {
                                node: 'AI Agent',
                                type: 'ai_memory',
                                index: 0,
                            },
                        ],
                    ],
                },
                'Groq Chat Model': {
                    ai_languageModel: [
                        [
                            {
                                node: 'AI Agent',
                                type: 'ai_languageModel',
                                index: 0,
                            },
                        ],
                    ],
                },
            },
            settings: {
                executionOrder: 'v1',
            },
        };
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
            this.logger.debug(`Deploying workflow JSON: ${JSON.stringify(workflowJson)}`);

            // 1. Create the workflow
            const createRes = await axios.post(
                `${this.n8nUrl}/workflows`,
                workflowJson,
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
     */
    async createAndDeploy(botName: string, prompt: string, telegramToken: string): Promise<{ n8nWorkflowId: string; n8nActive: boolean; n8nCredentialId: string }> {
        // Step 1: Create Telegram credential
        const telegramCredId = await this.createTelegramCredential(telegramToken, botName);

        // Step 2: Create Groq credential
        const groqCredId = await this.createGroqCredential();

        // Step 3: Generate the workflow JSON
        const workflowJson = this.generateWorkflowJson(botName, prompt, telegramCredId, groqCredId);

        // Step 4: Deploy & activate
        const { id, active } = await this.deployWorkflow(workflowJson);

        return {
            n8nWorkflowId: id,
            n8nActive: active,
            n8nCredentialId: telegramCredId,
        };
    }
}
