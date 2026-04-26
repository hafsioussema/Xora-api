import { Injectable, Logger, HttpException, HttpStatus } from '@nestjs/common';
import { ConfigService } from '@nestjs/config';
import { GoogleGenerativeAI } from '@google/generative-ai';
import Groq from 'groq-sdk';
import OpenAI from 'openai';
import Anthropic from '@anthropic-ai/sdk';
import axios from 'axios';
import { createHash } from 'crypto';
import { DocEmbedderService } from '../../scraping/services/doc-embedder.service';
import { WorkflowEmbedderService } from '../../scraping/services/workflow-embedder.service';
import { InjectModel } from '@nestjs/mongoose';
import { Model } from 'mongoose';
import { ScrapedWorkflow } from '../../scraping/schemas/scraped-workflow.schema';
import { AiProvider } from '../dto/generate-workflow.dto';

/**
 * Unified AI Workflow Generation Result
 * Shared interface for both creation and editing operations
 */
export interface AIWorkflowResult {
    workflow: Record<string, any>;
    explanation: string;
    mode?: 'apply' | 'suggest'; // Only for editing mode
    suggestion?: string; // Only for editing mode (when mode === 'suggest')
    references?: any[]; // Only for creation mode
    suggestedName?: string; // Only for creation mode
}

export interface AICreationPromptContext {
    systemPrompt: string;
    references: any[];
    docs: any[];
}

export interface AIProviderGenerationConfig {
    provider: AiProvider;
    model: string;
    apiKey: string;
}

export interface AIProviderModelItem {
    id: string;
    displayName: string;
}

type GenerateWorkflowOptions = {
    platform?: string;
    integrations?: string[];
    category?: string;
    topK?: number;
    forceApply?: boolean;
    providerConfig?: AIProviderGenerationConfig;
};

/**
 * AIWorkflowOrchestratorService
 *
 * Unified service for both AI workflow creation and editing.
 * Uses Gemini 2.5 Flash with configurable prompts to generate or modify workflows.
 * Handles RAG retrieval, Groq fallback, and JSON parsing.
 */
@Injectable()
export class AIWorkflowOrchestratorService {
    private readonly logger = new Logger(AIWorkflowOrchestratorService.name);
    private gemini: GoogleGenerativeAI;
    private groq: Groq;
    private readonly githubModelsCache = new Map<string, { expiresAt: number; value: { models: AIProviderModelItem[]; defaultModel?: string } }>();
    private readonly githubModelsInFlight = new Map<string, Promise<{ models: AIProviderModelItem[]; defaultModel?: string }>>();

    constructor(
        private configService: ConfigService,
        private docEmbedderService: DocEmbedderService,
        private embedderService: WorkflowEmbedderService,
        @InjectModel(ScrapedWorkflow.name)
        private scrapedWorkflowModel: Model<ScrapedWorkflow>,
    ) {
        const geminiKey = this.configService.get<string>('GEMINI_API_KEY');
        if (geminiKey) {
            this.gemini = new GoogleGenerativeAI(geminiKey);
        }

        const groqKey = this.configService.get<string>('GROQ_API_KEY');
        if (groqKey) {
            this.groq = new Groq({ apiKey: groqKey });
        }
    }

    /**
     * Generate workflow with AI using a configurable prompt
     * Used by both creation and editing flows
     *
     * @param userPrompt The user's natural language request
     * @param mode 'create' for new workflows, 'edit' for modifying existing workflows
     * @param context Additional context (for editing, this includes the existing workflow)
     * @param options RAG search options (used in both 'create' and 'edit' modes)
     */
    async generateWorkflow(
        userPrompt: string,
        mode: 'create' | 'edit' = 'create',
        context?: any,
        options?: GenerateWorkflowOptions,
    ): Promise<AIWorkflowResult> {
        this.logger.log(
            `🤖 AI workflow ${mode} request: "${userPrompt.substring(0, 80)}..."`,
        );

        try {
            // Step 1: Retrieve RAG context for BOTH creation and editing
            // Editing benefits from similar workflows and documentation too
            this.logger.log(`🔍 Retrieving RAG context for ${mode} mode...`);
            const ragContext = await this.retrieveRAGContext(userPrompt, options);

            // Step 2: Build system and user prompts based on mode
            let systemPrompt: string;
            let finalUserPrompt: string;

            if (mode === 'create') {
                // For creation, use reference workflows and documentation
                systemPrompt = this.buildCreationSystemPrompt(
                    ragContext.workflows,
                    ragContext.docs,
                    options,
                );
                finalUserPrompt = this.buildUserPrompt(userPrompt, options);
            } else {
                // For editing, ALSO use reference workflows and documentation in system prompt
                // Then add the current workflow as context in user prompt
                systemPrompt = this.buildEditingSystemPrompt(
                    options?.forceApply ?? false,
                    ragContext.docs, // Include documentation for editing too
                );
                finalUserPrompt = this.buildEditingUserPrompt(userPrompt, context);
            }

            // Step 3: Call AI (Gemini primary, Groq fallback)
            this.logger.log('🤖 Generating workflow with AI...');
            let generated: any;

            if (options?.providerConfig) {
                this.logger.log(
                    `Using BYOK provider: ${options.providerConfig.provider} (${options.providerConfig.model})`,
                );
                generated = await this.callByokProvider(
                    systemPrompt,
                    finalUserPrompt,
                    options.providerConfig,
                );
            } else if (this.gemini) {
                this.logger.log('Using Gemini (2.5-flash) primary...');
                try {
                    generated = await this.callGemini(systemPrompt, finalUserPrompt);
                } catch (error) {
                    if (this.groq) {
                        this.logger.warn(
                            `Gemini primary failed, falling back to Groq: ${error.message}`,
                        );
                        generated = await this.callGroq(systemPrompt, finalUserPrompt);
                    } else {
                        throw error;
                    }
                }
            } else if (this.groq) {
                this.logger.log('Using Groq (Llama-3.3-70b) as primary fallback...');
                generated = await this.callGroq(systemPrompt, finalUserPrompt);
            } else {
                throw new Error('No AI provider (Gemini or Groq) is configured');
            }

            // Step 4: Process result based on mode
            if (mode === 'create') {
                const sanitized = this.sanitizeWorkflow(generated.workflow);
                const suggestedName = this.deriveSuggestedName(userPrompt, sanitized);

                return {
                    workflow: sanitized,
                    explanation: generated.explanation,
                    references: ragContext.workflows,
                    suggestedName,
                };
            } else {
                // Editing mode: preserve mode and suggestion fields
                return {
                    workflow: generated.workflow,
                    explanation: generated.message || generated.explanation || 'Workflow updated.',
                    mode: generated.mode,
                    suggestion: generated.suggestion,
                };
            }
        } catch (error) {
            this.logger.error(
                `AI ${mode} failed: ${error.message}`,
            );
            throw error;
        }
    }

    /**
     * Build a creation-ready system prompt enriched with RAG context.
     * Used by image/sketch generation flow so it shares the same n8n syntax guidance.
     */
    async buildCreationPromptWithRAG(
        prompt: string,
        options?: {
            platform?: string;
            integrations?: string[];
            category?: string;
            topK?: number;
        },
    ): Promise<AICreationPromptContext> {
        const ragContext = await this.retrieveRAGContext(prompt, options);
        const systemPrompt = this.buildCreationSystemPrompt(
            ragContext.workflows,
            ragContext.docs,
            options,
        );

        return {
            systemPrompt,
            references: ragContext.workflows,
            docs: ragContext.docs,
        };
    }

    async listProviderModels(
        provider: AiProvider,
        apiKey: string,
    ): Promise<{ models: AIProviderModelItem[]; defaultModel?: string }> {
        switch (provider) {
            case AiProvider.GEMINI:
                return this.listGeminiModels(apiKey);
            case AiProvider.OPENAI:
                return this.listOpenAIModels(apiKey);
            case AiProvider.ANTHROPIC:
                return this.listAnthropicModels(apiKey);
            case AiProvider.GITHUB:
                return this.listGitHubModels(apiKey);
            default:
                throw new Error(`Unsupported provider: ${provider}`);
        }
    }

    private async callByokProvider(
        systemPrompt: string,
        userPrompt: string,
        config: AIProviderGenerationConfig,
    ): Promise<any> {
        switch (config.provider) {
            case AiProvider.GEMINI:
                return this.callGeminiByok(systemPrompt, userPrompt, config.model, config.apiKey);
            case AiProvider.OPENAI:
                return this.callOpenAiByok(systemPrompt, userPrompt, config.model, config.apiKey);
            case AiProvider.ANTHROPIC:
                return this.callAnthropicByok(systemPrompt, userPrompt, config.model, config.apiKey);
            case AiProvider.GITHUB:
                return this.callGitHubByok(systemPrompt, userPrompt, config.model, config.apiKey);
            default:
                throw new Error(`Unsupported provider: ${config.provider}`);
        }
    }

    private async callGeminiByok(
        systemPrompt: string,
        userPrompt: string,
        modelId: string,
        apiKey: string,
    ): Promise<any> {
        const gemini = new GoogleGenerativeAI(apiKey);

        const model = gemini.getGenerativeModel({
            model: modelId,
            generationConfig: {
                temperature: 0.2,
                topP: 0.8,
                maxOutputTokens: 8192,
                responseMimeType: 'application/json',
            },
        });

        const prompt = `${systemPrompt}\n\n${userPrompt}\n\nResponse (JSON format):`;
        const result = await model.generateContent(prompt);
        const content = result.response.text();

        if (!content) {
            throw new Error('Empty response from Gemini');
        }

        const cleaned = content.replace(/```json\n?|```/g, '').trim();
        const parsed = JSON.parse(cleaned);
        return this.normalizeAIResponse(parsed);
    }

    private async callOpenAiByok(
        systemPrompt: string,
        userPrompt: string,
        modelId: string,
        apiKey: string,
    ): Promise<any> {
        const openai = new OpenAI({ apiKey });

        const completion = await openai.chat.completions.create({
            model: modelId,
            messages: [
                { role: 'system', content: systemPrompt },
                { role: 'user', content: userPrompt },
            ],
            temperature: 0.2,
            max_tokens: 8192,
            response_format: { type: 'json_object' },
        });

        const content = completion.choices?.[0]?.message?.content;
        if (!content || typeof content !== 'string') {
            throw new Error('Empty response from OpenAI');
        }

        const cleaned = content.replace(/```json\n?|```/g, '').trim();
        const parsed = JSON.parse(cleaned);
        return this.normalizeAIResponse(parsed);
    }

    private async callAnthropicByok(
        systemPrompt: string,
        userPrompt: string,
        modelId: string,
        apiKey: string,
    ): Promise<any> {
        const anthropic = new Anthropic({ apiKey });

        const message = await anthropic.messages.create({
            model: modelId,
            max_tokens: 4096,
            temperature: 0.2,
            system: `${systemPrompt}\n\nReturn only strict JSON with no markdown or prose.`,
            messages: [
                {
                    role: 'user',
                    content: `${userPrompt}\n\nResponse (JSON format):`,
                },
            ],
        });

        const textBlocks = (message.content || []).filter((block: any) => block?.type === 'text');
        const content = textBlocks.map((block: any) => block.text || '').join('\n').trim();

        if (!content) {
            throw new Error('Empty response from Anthropic');
        }

        const cleaned = content.replace(/```json\n?|```/g, '').trim();
        const parsed = JSON.parse(cleaned);
        return this.normalizeAIResponse(parsed);
    }

    private async listGeminiModels(apiKey: string): Promise<{ models: AIProviderModelItem[]; defaultModel?: string }> {
        const response = await axios.get('https://generativelanguage.googleapis.com/v1beta/models', {
            params: { key: apiKey },
        });

        const rawModels = Array.isArray(response.data?.models) ? response.data.models : [];
        const models = rawModels
            .map((item: any) => {
                const id = (item?.name || '').toString().replace(/^models\//, '');
                const displayName = (item?.displayName || id).toString();
                const methods = Array.isArray(item?.supportedGenerationMethods)
                    ? item.supportedGenerationMethods
                    : [];
                const canGenerate = methods.includes('generateContent') || methods.includes('generateMessage');
                return { id, displayName, canGenerate };
            })
            .filter((item: any) => {
                const lower = item.id.toLowerCase();
                return item.id && item.canGenerate && !lower.includes('embedding') && !lower.includes('aqa');
            })
            .map(({ id, displayName }: any) => ({ id, displayName }))
            .sort((a: AIProviderModelItem, b: AIProviderModelItem) => a.id.localeCompare(b.id));

        return {
            models,
            defaultModel:
                models.find((m) => m.id === 'gemini-2.5-flash')?.id ||
                models.find((m) => m.id.includes('gemini-2.5-flash'))?.id ||
                models[0]?.id,
        };
    }

    private async listOpenAIModels(apiKey: string): Promise<{ models: AIProviderModelItem[]; defaultModel?: string }> {
        const openai = new OpenAI({ apiKey });
        const response = await openai.models.list();
        const rawModels = Array.isArray((response as any)?.data) ? (response as any).data : [];

        const models = rawModels
            .map((item: any) => {
                const id = (item?.id || '').toString();
                return { id, displayName: id };
            })
            .filter((item: AIProviderModelItem) => {
                const lower = item.id.toLowerCase();
                return (
                    item.id &&
                    (lower.startsWith('gpt') || lower.startsWith('o1') || lower.startsWith('o3') || lower.startsWith('o4')) &&
                    !lower.includes('audio') &&
                    !lower.includes('embedding') &&
                    !lower.includes('moderation') &&
                    !lower.includes('dall')
                );
            })
            .sort((a: AIProviderModelItem, b: AIProviderModelItem) => a.id.localeCompare(b.id));

        return {
            models,
            defaultModel:
                models.find((m) => m.id === 'gpt-4.1-mini')?.id ||
                models.find((m) => m.id === 'gpt-4o-mini')?.id ||
                models[0]?.id,
        };
    }

    private async listAnthropicModels(apiKey: string): Promise<{ models: AIProviderModelItem[]; defaultModel?: string }> {
        const response = await axios.get('https://api.anthropic.com/v1/models', {
            headers: {
                'x-api-key': apiKey,
                'anthropic-version': '2023-06-01',
            },
        });

        const rawModels = Array.isArray(response.data?.data) ? response.data.data : [];
        const models = rawModels
            .map((item: any) => {
                const id = (item?.id || '').toString();
                const displayName = (item?.display_name || id).toString();
                return { id, displayName };
            })
            .filter((item: AIProviderModelItem) => item.id.toLowerCase().includes('claude'))
            .sort((a: AIProviderModelItem, b: AIProviderModelItem) => a.id.localeCompare(b.id));

        return {
            models,
            defaultModel:
                models.find((m) => m.id.includes('claude-3-5-sonnet'))?.id ||
                models.find((m) => m.id.includes('sonnet'))?.id ||
                models[0]?.id,
        };
    }

    private async listGitHubModels(apiKey: string): Promise<{ models: AIProviderModelItem[]; defaultModel?: string }> {
        const cacheKey = this.getGitHubCacheKey(apiKey);
        const now = Date.now();
        const cached = this.githubModelsCache.get(cacheKey);
        if (cached && cached.expiresAt > now) {
            this.logger.log(`Using cached GitHub model availability (${cached.value.models.length} models)`);
            return cached.value;
        }

        const inFlight = this.githubModelsInFlight.get(cacheKey);
        if (inFlight) {
            return inFlight;
        }

        const loadPromise = this.loadGitHubAvailableModels(apiKey)
            .then((result) => {
                this.githubModelsCache.set(cacheKey, {
                    expiresAt: Date.now() + (10 * 60 * 1000),
                    value: result,
                });
                return result;
            })
            .finally(() => {
                this.githubModelsInFlight.delete(cacheKey);
            });

        this.githubModelsInFlight.set(cacheKey, loadPromise);
        return loadPromise;
    }

    private async loadGitHubAvailableModels(apiKey: string): Promise<{ models: AIProviderModelItem[]; defaultModel?: string }> {
        const response = await axios.get('https://models.github.ai/catalog/models', {
            headers: {
                Authorization: `Bearer ${apiKey}`,
                Accept: 'application/vnd.github+json',
                'X-GitHub-Api-Version': '2026-03-10',
            },
        });

        const rawModels = Array.isArray(response.data) ? response.data : [];
        const catalogModels = rawModels
            .map((item: any) => {
                const id = (item?.id || '').toString();
                const name = (item?.name || id).toString();
                const displayName = `${name} (${id})`;
                const inputModalities = Array.isArray(item?.supported_input_modalities)
                    ? item.supported_input_modalities.map((v: any) => String(v).toLowerCase())
                    : [];
                const outputModalities = Array.isArray(item?.supported_output_modalities)
                    ? item.supported_output_modalities.map((v: any) => String(v).toLowerCase())
                    : [];

                return { id, displayName, inputModalities, outputModalities };
            })
            .filter((item: any) => {
                const lower = item.id.toLowerCase();
                const supportsTextInput = item.inputModalities.length === 0 || item.inputModalities.includes('text');
                const supportsTextOutput = item.outputModalities.length === 0 || item.outputModalities.includes('text');
                return item.id
                    && supportsTextInput
                    && supportsTextOutput
                    && !lower.includes('embedding')
                    && !lower.includes('moderation');
            })
            .sort((a: any, b: any) => a.id.localeCompare(b.id));

        this.logger.log(`GitHub catalog returned ${catalogModels.length} text-capable candidate models. Validating availability...`);

        const available: AIProviderModelItem[] = [];
        let unavailableCount = 0;

        for (const model of catalogModels) {
            const probe = await this.probeGitHubModelAvailability(apiKey, model.id);
            if (probe.available) {
                available.push({
                    id: model.id,
                    displayName: model.displayName,
                });
            } else {
                unavailableCount += 1;
                this.logger.warn(`GitHub model filtered out: ${model.id} (${probe.reason || 'unavailable'})`);
            }

            // Small gap to reduce burst-based throttling while probing all models
            await this.sleep(60);
        }

        this.logger.log(
            `GitHub model validation complete: ${available.length} available / ${catalogModels.length} total (${unavailableCount} filtered)`,
        );

        if (available.length === 0) {
            throw new HttpException(
                {
                    statusCode: HttpStatus.TOO_MANY_REQUESTS,
                    code: 'NO_GITHUB_MODELS_AVAILABLE_NOW',
                    message: 'No GitHub models are currently available for this account.',
                    detail: 'All catalog models are currently unavailable for your account/tier or are rate-limited. Please retry later.',
                    retryAfter: '60s',
                },
                HttpStatus.TOO_MANY_REQUESTS,
            );
        }

        return {
            models: available,
            defaultModel:
                available.find((m) => m.id === 'openai/gpt-4.1-mini')?.id ||
                available.find((m) => m.id === 'openai/gpt-4.1')?.id ||
                available[0]?.id,
        };
    }

    private async probeGitHubModelAvailability(
        apiKey: string,
        modelId: string,
    ): Promise<{ available: boolean; reason?: string }> {
        const endpoint = 'https://models.github.ai/inference/chat/completions';
        const headers = {
            Authorization: `Bearer ${apiKey}`,
            Accept: 'application/vnd.github+json',
            'X-GitHub-Api-Version': '2026-03-10',
            'Content-Type': 'application/json',
        };

        const basePayload = {
            model: modelId,
            messages: [
                { role: 'system', content: 'You output compact JSON only.' },
                { role: 'user', content: 'Return exactly this JSON object: {"ok":true}.' },
            ],
            response_format: { type: 'json_object' as const },
        };

        const payloadCandidates: Array<Record<string, any>> = [
            { ...basePayload, max_completion_tokens: 12 },
            { ...basePayload, max_tokens: 12 },
            { ...basePayload },
        ];

        for (let i = 0; i < payloadCandidates.length; i++) {
            const payload = payloadCandidates[i];
            try {
                await axios.post(endpoint, payload, { headers });
                return { available: true };
            } catch (error: any) {
                const status = Number(error?.response?.status || 0);
                const providerMessage = String(
                    error?.response?.data?.error?.message ||
                    error?.response?.data?.message ||
                    error?.message ||
                    '',
                );

                if (status === 401) {
                    throw error;
                }

                const isParamCompatibilityIssue =
                    status === 400
                    && /unsupported parameter|unsupported value|does not support|not supported|unknown parameter|unrecognized request argument|invalid value|invalid parameter/i.test(
                        providerMessage,
                    );

                if (isParamCompatibilityIssue && i < payloadCandidates.length - 1) {
                    continue;
                }

                if (
                    status === 429
                    || status === 403
                    || status === 404
                    || status === 422
                    || /rate limit|quota|not available|not allowed|forbidden|access denied|insufficient permissions/i.test(providerMessage)
                ) {
                    return { available: false, reason: providerMessage || `status-${status}` };
                }

                return { available: false, reason: providerMessage || `status-${status || 'unknown'}` };
            }
        }

        return { available: false, reason: 'Probe failed' };
    }

    private async callGitHubByok(
        systemPrompt: string,
        userPrompt: string,
        modelId: string,
        apiKey: string,
    ): Promise<any> {
        const endpoint = 'https://models.github.ai/inference/chat/completions';
        const headers = {
            Authorization: `Bearer ${apiKey}`,
            Accept: 'application/vnd.github+json',
            'X-GitHub-Api-Version': '2026-03-10',
            'Content-Type': 'application/json',
        };

        const basePayload = {
            model: modelId,
            messages: [
                { role: 'system', content: systemPrompt },
                { role: 'user', content: userPrompt },
            ],
            response_format: { type: 'json_object' as const },
        };

        const payloadCandidates: Array<Record<string, any>> = [
            { ...basePayload, max_completion_tokens: 4096 },
            { ...basePayload, max_tokens: 4096 },
            { ...basePayload },
        ];

        let response: any = null;
        let lastError: any = null;

        for (let i = 0; i < payloadCandidates.length; i++) {
            const payload = payloadCandidates[i];
            try {
                response = await axios.post(endpoint, payload, { headers });
                break;
            } catch (error: any) {
                lastError = error;
                const providerMessage = String(
                    error?.response?.data?.error?.message ||
                    error?.response?.data?.message ||
                    error?.message ||
                    '',
                );

                const shouldRetry =
                    error?.response?.status === 400
                    && /unsupported parameter|unsupported value|does not support|not supported|unknown parameter|unrecognized request argument|invalid value|invalid parameter/i.test(
                        providerMessage,
                    )
                    && i < payloadCandidates.length - 1;

                if (shouldRetry) {
                    this.logger.warn(
                        `GitHub model request retry (${i + 1}/${payloadCandidates.length}) due to parameter compatibility: ${providerMessage}`,
                    );
                    continue;
                }

                throw error;
            }
        }

        if (!response) {
            throw lastError || new Error('GitHub model request failed');
        }

        const content = response.data?.choices?.[0]?.message?.content;
        if (!content || typeof content !== 'string') {
            throw new Error('Empty response from GitHub Models');
        }

        const cleaned = content.replace(/```json\n?|```/g, '').trim();
        const parsed = JSON.parse(cleaned);
        return this.normalizeAIResponse(parsed);
    }

    private getGitHubCacheKey(apiKey: string): string {
        return createHash('sha256').update(apiKey).digest('hex').slice(0, 24);
    }

    private async sleep(ms: number): Promise<void> {
        await new Promise((resolve) => setTimeout(resolve, ms));
    }

    /**
     * Retrieve RAG context for workflow creation
     */
    private async retrieveRAGContext(
        prompt: string,
        options?: {
            platform?: string;
            integrations?: string[];
            category?: string;
            topK?: number;
        },
    ): Promise<{ workflows: any[]; docs: any[] }> {
        const topK = options?.topK || 5;

        // Enrich query with platform/integrations
        const enrichedQuery = this.buildEnrichedQuery(prompt, options);
        this.logger.log(`🔍 Searching similar workflows for: "${enrichedQuery.substring(0, 80)}..."`);

        // Search similar workflows
        const filters = this.buildPineconeFilters(options);
        let similarWorkflows: any[] = [];

        try {
            similarWorkflows = await this.embedderService.searchSimilarWorkflows(
                enrichedQuery,
                topK,
                filters,
            );
        } catch (error) {
            this.logger.warn(`Vector search failed, falling back to MongoDB text search: ${error.message}`);
        }

        if (similarWorkflows.length === 0) {
            this.logger.log('🕵️ No semantic results found. Using MongoDB keywords search fallback...');
            similarWorkflows = await this.fallbackTextSearch(prompt, topK, options);
        }

        this.logger.log(`📊 Found ${similarWorkflows.length} similar workflows`);

        // Fetch full workflow data
        const workflowContexts = await this.fetchFullWorkflowData(similarWorkflows);

        // Search documentation
        const nodeTypesInContext = workflowContexts.flatMap(
            ctx => ctx.workflow?.nodes?.map((n: any) => n.type) || [],
        );
        const docResults = await this.docEmbedderService
            .searchDocs(enrichedQuery, 3, nodeTypesInContext)
            .catch(async () => this.docEmbedderService.searchDocsFallback(enrichedQuery, 3));

        this.logger.log(`📖 Found ${docResults.length} relevant documentation pages`);

        return {
            workflows: similarWorkflows,
            docs: docResults,
        };
    }

    /**
     * Build system prompt for CREATION mode
     */
    private buildCreationSystemPrompt(
        workflows: any[],
        docs: any[],
        options?: { platform?: string },
    ): string {
        let systemPrompt = `You are an expert n8n workflow generator. Your task is to create valid n8n workflow JSON based on user requirements.

## Rules
1. Return a JSON object with two keys: "workflow" (the n8n workflow JSON) and "explanation" (a brief explanation of what the workflow does).
2. The workflow JSON MUST follow the standard n8n structure with a "nodes" array and a "connections" object.
3. Each node must have: "id", "name", "type", "typeVersion", "position", and "parameters".
4. Use realistic node types (see list below).
5. Position nodes logically on a grid (increment x by 250 for each step).
6. Return ONLY the JSON object, no markdown formatting.
7. ## CRITICAL: Connections MUST be non-empty. You MUST connect the nodes together using the "connections" object.

## CRITICAL: Trigger Node Types
The FIRST node in the workflow MUST be a TRIGGER node. Use the correct type:
- Telegram bot: "n8n-nodes-base.telegramTrigger" (NOT "n8n-nodes-base.telegram")
- WhatsApp/HTTP webhook: "n8n-nodes-base.webhook"
- Schedule/Cron: "n8n-nodes-base.scheduleTrigger"
- Email: "n8n-nodes-base.emailReadImap"
- Discord: "n8n-nodes-base.discordTrigger"
- Manual/Custom: "n8n-nodes-base.manualTrigger"

Common action nodes: "n8n-nodes-base.httpRequest", "n8n-nodes-base.telegram" (for sending messages), "n8n-nodes-base.googleSheets", "n8n-nodes-base.openAi", "n8n-nodes-base.code", "n8n-nodes-base.if"

## CRITICAL: Connections Format
Connections MUST use this EXACT n8n format:
\`\`\`json
"connections": {
  "Node A": {
    "main": [
      [{ "node": "Node B", "type": "main", "index": 0 }]
    ]
  }
}
\`\`\`
IMPORTANT: "main" is an array of arrays. Each inner array contains objects with "node" (target name), "type" ("main"), and "index" (0). NEVER use plain strings like "main": ["Node B"].`;

        if (options?.platform) {
            systemPrompt += `\n\n## Target Platform
The workflow should be built for: ${options.platform}`;
        }

        if (docs.length > 0) {
            systemPrompt += `\n\n## Official n8n Documentation
Use the following documentation to ensure correct node configuration and parameter names:\n`;
            for (const doc of docs) {
                systemPrompt += `\n### ${doc.title} (${doc.url})
${doc.content}\n`;
            }
        }

        if (workflows.length > 0) {
            systemPrompt += `\n\n## Reference Workflows (for inspiration)
Below are similar existing workflows. Use them as structural inspiration but adapt to the user's specific needs.\n`;

            for (const wf of workflows) {
                const trimmed = this.trimWorkflowForContext(wf.workflow);
                systemPrompt += `\n### "${wf.title}" (similarity: ${(wf.score * 100).toFixed(0)}%)
\`\`\`json
${JSON.stringify(trimmed, null, 2).substring(0, 2000)}
\`\`\`\n`;
            }
        }

        return systemPrompt;
    }

    /**
     * Build system prompt for EDITING mode (now with RAG documentation)
     */
    private buildEditingSystemPrompt(forceApply: boolean, docs: any[] = []): string {
        let systemPrompt = `You are an expert n8n workflow editing assistant.

TASK:
- User provides a natural language instruction to edit an existing n8n workflow.
- Decide if the request should be applied directly or if it should first return a suggestion requiring confirmation.

RULES:
1) Return strict JSON only.
2) JSON format:
{
  "mode": "apply" | "suggest",
  "message": "short user-friendly message",
  "suggestion": "optional suggestion text",
  "workflow": { ...full n8n workflow json when mode=apply ... }
}
3) If FORCE_APPLY is true, you MUST return mode=apply.
4) Preserve workflow integrity: keep valid nodes, connections, settings.
5) For performance vague requests (e.g. "too slow"), prefer mode=suggest unless FORCE_APPLY is true.
6) IMPORTANT: In connections, use node IDs (from node.id) as keys, NOT node names!

FORCE_APPLY: ${forceApply ? 'true' : 'false'}`;

        // Add documentation context for editing too
        if (docs.length > 0) {
            systemPrompt += `\n\n## Official n8n Documentation
Use the following documentation to ensure correct node configuration and parameter names:\n`;
            for (const doc of docs) {
                systemPrompt += `\n### ${doc.title} (${doc.url})
${doc.content}\n`;
            }
        }

        return systemPrompt;
    }

    /**
     * Build user prompt for EDITING mode
     */
    private buildEditingUserPrompt(instruction: string, currentWorkflow: any): string {
        // Trim the workflow to avoid exceeding token limits in edit mode
        const trimmedWorkflow = this.trimWorkflowForContext(currentWorkflow);
        
        return `USER INSTRUCTION:
${instruction}

CURRENT WORKFLOW JSON:
${JSON.stringify(trimmedWorkflow)}`;
    }

    /**
     * Call Gemini LLM
     */
    private async callGemini(
        systemPrompt: string,
        userPrompt: string,
    ): Promise<any> {
        if (!this.gemini) {
            throw new Error('Gemini API key not configured');
        }

        try {
            const model = this.gemini.getGenerativeModel({
                model: 'gemini-2.5-flash',
                generationConfig: {
                    temperature: 0.2,
                    topP: 0.8,
                    maxOutputTokens: 8192,
                    responseMimeType: 'application/json',
                },
            });

            const prompt = `${systemPrompt}\n\n${userPrompt}\n\nResponse (JSON format):`;
            const result = await model.generateContent(prompt);
            const content = result.response.text();

            if (!content) {
                throw new Error('Empty response from Gemini');
            }

            const cleaned = content.replace(/```json\n?|```/g, '').trim();
            const parsed = JSON.parse(cleaned);

            return this.normalizeAIResponse(parsed);
        } catch (error) {
            this.logger.warn(`Gemini generation failed: ${error.message}`);
            throw error;
        }
    }

    /**
     * Call Groq LLM (fallback)
     */
    private async callGroq(
        systemPrompt: string,
        userPrompt: string,
    ): Promise<any> {
        try {
            const completion = await this.groq.chat.completions.create({
                messages: [
                    { role: 'system', content: systemPrompt },
                    { role: 'user', content: userPrompt },
                ],
                model: 'llama-3.3-70b-versatile',
                temperature: 0.2,
                max_tokens: 8192,
                response_format: { type: 'json_object' },
            });

            const content = completion.choices[0]?.message?.content;
            if (!content) {
                throw new Error('Empty response from Groq');
            }

            const parsed = JSON.parse(content);
            return this.normalizeAIResponse(parsed);
        } catch (error) {
            this.logger.error(`Groq generation failed: ${error.message}`);
            throw error;
        }
    }

    /**
     * Normalize AI response to handle different formats
     */
    private normalizeAIResponse(parsed: any): any {
        try {
            // Handle editing mode response (has mode field)
            if (parsed.mode && (parsed.mode === 'apply' || parsed.mode === 'suggest')) {
                // For editing: may or may not have workflow yet
                return {
                    workflow: parsed.workflow || null,
                    explanation: parsed.explanation || parsed.message || 'Operation completed.',
                    message: parsed.message || parsed.explanation,
                    mode: parsed.mode,
                    suggestion: parsed.suggestion,
                };
            }

            // Handle creation mode response
            if (parsed.workflow && typeof parsed.workflow === 'object' && !Array.isArray(parsed.workflow)) {
                // Validate it has nodes and connections
                if (Array.isArray(parsed.workflow.nodes) && typeof parsed.workflow.connections === 'object') {
                    return {
                        workflow: parsed.workflow,
                        explanation: parsed.explanation || 'Workflow generated successfully.',
                        message: parsed.message,
                        mode: parsed.mode,
                        suggestion: parsed.suggestion,
                    };
                }
            }

            // Handle if response IS the workflow itself (has nodes)
            if (Array.isArray(parsed.nodes) && typeof parsed.connections === 'object') {
                return {
                    workflow: parsed,
                    explanation: parsed.explanation || 'Workflow generated successfully.',
                    message: parsed.message || 'Workflow generated successfully.',
                    mode: parsed.mode,
                    suggestion: parsed.suggestion,
                };
            }

            this.logger.warn('Unexpected AI response format', { parsed });
            throw new Error('Response does not contain a valid workflow structure');
        } catch (error) {
            this.logger.error(`Failed to normalize AI response: ${error.message}`);
            throw error;
        }
    }

    /**
     * Sanitize workflow to meet n8n schema requirements
     */
    private sanitizeWorkflow(workflow: Record<string, any>): Record<string, any> {
        if (!workflow || typeof workflow !== 'object') {
            this.logger.warn('Received non-object workflow for sanitization', { workflow });
            return { nodes: [], connections: {} };
        }

        const sanitized = { ...workflow };

        const fallbackPosition = (idx: number): [number, number] => {
            const column = idx % 4;
            const row = Math.floor(idx / 4);
            return [220 + column * 320, 220 + row * 220];
        };

        const normalizePosition = (position: unknown, idx: number): [number, number] => {
            const fallback = fallbackPosition(idx);
            if (!Array.isArray(position) || position.length < 2) {
                return fallback;
            }

            const x = Number(position[0]);
            const y = Number(position[1]);
            if (!Number.isFinite(x) || !Number.isFinite(y)) {
                return fallback;
            }

            if (Math.abs(x) > 20000 || Math.abs(y) > 20000) {
                return fallback;
            }

            return [Math.round(x), Math.round(y)];
        };

        // Ensure nodes is an array
        if (!Array.isArray(sanitized.nodes)) {
            sanitized.nodes = [];
            this.logger.warn('AI generated missing or invalid "nodes" array.');
        }

        // Ensure connections is an object
        if (!sanitized.connections || Array.isArray(sanitized.connections) || typeof sanitized.connections !== 'object') {
            sanitized.connections = {};
            this.logger.warn('AI generated missing or invalid "connections" object.');
        }

        // Safely map nodes with error handling
        try {
            sanitized.nodes = sanitized.nodes.map((node: any, idx: number) => {
                if (typeof node !== 'object' || node === null) {
                    this.logger.warn(`Node ${idx} is not a valid object:`, node);
                    node = {};
                }

                const normalizedPosition = normalizePosition(node.position, idx);

                return {
                    ...node,
                    id: node.id || `node-generate-${Date.now()}-${idx}-${Math.floor(Math.random() * 1000)}`,
                    name: node.name || `Node ${idx + 1}`,
                    type: node.type || 'n8n-nodes-base.noOp',
                    typeVersion: node.typeVersion || 1,
                    position: normalizedPosition,
                    parameters: typeof node.parameters === 'object' && node.parameters !== null ? node.parameters : {},
                };
            });

            if (sanitized.nodes.length > 0) {
                const xs = sanitized.nodes.map((n: any) => Number(n.position?.[0]) || 0);
                const ys = sanitized.nodes.map((n: any) => Number(n.position?.[1]) || 0);
                const minX = Math.min(...xs);
                const maxX = Math.max(...xs);
                const minY = Math.min(...ys);
                const maxY = Math.max(...ys);

                if (minX < 120 || minY < 120 || maxX > 5000 || maxY > 5000) {
                    const offsetX = 180 - minX;
                    const offsetY = 180 - minY;

                    sanitized.nodes = sanitized.nodes.map((node: any) => {
                        const x = Number(node.position?.[0]) || 0;
                        const y = Number(node.position?.[1]) || 0;
                        return {
                            ...node,
                            position: [Math.round(x + offsetX), Math.round(y + offsetY)],
                        };
                    });

                    this.logger.log(
                        `Normalized AI workflow coordinates for visibility (minX=${minX}, maxX=${maxX}, minY=${minY}, maxY=${maxY})`,
                    );
                }
            }
        } catch (error) {
            this.logger.error(`Error sanitizing nodes: ${error.message}`);
            sanitized.nodes = [];
        }

        // Safely process connections
        try {
            const sanitizedConns: any = {};
            for (const [nodeName, nodeConns] of Object.entries(sanitized.connections)) {
                if (!nodeConns || typeof nodeConns !== 'object') {
                    continue;
                }
                if (nodeConns['main'] && Array.isArray(nodeConns['main'])) {
                    if (nodeConns['main'].length > 0 && !Array.isArray(nodeConns['main'][0])) {
                        nodeConns['main'] = [nodeConns['main']];
                    }
                }
                sanitizedConns[nodeName] = nodeConns;
            }
            sanitized.connections = sanitizedConns;
        } catch (error) {
            this.logger.error(`Error sanitizing connections: ${error.message}`);
            sanitized.connections = {};
        }

        return sanitized;
    }

    /**
     * Derive suggested name from prompt and workflow
     */
    private deriveSuggestedName(prompt: string, workflow: any): string {
        if (prompt.length < 30) return prompt;

        const triggerNode = workflow.nodes?.find(
            (n: any) =>
                n.type.toLowerCase().includes('trigger') ||
                n.type.toLowerCase().includes('webhook'),
        );
        if (triggerNode) {
            const platform = triggerNode.type.split('.').pop()?.replace('Trigger', '') || 'AI';
            return `${platform} Automation: ${prompt.substring(0, 20)}...`;
        }

        return `Smart Workflow: ${prompt.substring(0, 25)}...`;
    }

    /**
     * Build enriched query with platform/integrations hints
     */
    private buildEnrichedQuery(
        prompt: string,
        options?: { platform?: string; integrations?: string[] },
    ): string {
        let query = prompt;
        if (options?.platform) {
            query += ` platform:${options.platform}`;
        }
        if (options?.integrations?.length) {
            query += ` integrations:${options.integrations.join(',')}`;
        }
        return query;
    }

    /**
     * Build Pinecone metadata filters
     */
    private buildPineconeFilters(
        options?: { platform?: string; category?: string },
    ): Record<string, any> | undefined {
        const filters: Record<string, any> = {};

        if (options?.platform) {
            const p = options.platform.toLowerCase();
            const capitalized = p.charAt(0).toUpperCase() + p.slice(1);
            filters.platforms = { $in: [p, capitalized] };
        }
        if (options?.category) {
            const c = options.category.toLowerCase();
            const capitalized = c.charAt(0).toUpperCase() + c.slice(1);
            filters.category = { $in: [c, capitalized] };
        }

        return Object.keys(filters).length > 0 ? filters : undefined;
    }

    /**
     * Fetch full workflow data from MongoDB
     */
    private async fetchFullWorkflowData(
        similarWorkflows: any[],
    ): Promise<Array<{ title: string; workflow: Record<string, any>; score: number }>> {
        const contexts: Array<{ title: string; workflow: Record<string, any>; score: number }> = [];

        for (const sw of similarWorkflows.slice(0, 3)) {
            try {
                const doc = await this.scrapedWorkflowModel.findOne({
                    $or: [{ url: sw.url }, { title: sw.title }],
                });

                if (doc?.workflowJson) {
                    contexts.push({
                        title: sw.title,
                        workflow: doc.workflowJson,
                        score: sw.score,
                    });
                }
            } catch (error) {
                this.logger.debug(`Could not fetch full workflow for ${sw.title}: ${error.message}`);
            }
        }

        return contexts;
    }

    /**
     * Fallback to MongoDB text search
     */
    private async fallbackTextSearch(
        prompt: string,
        topK: number,
        options?: { platform?: string; integrations?: string[]; category?: string },
    ): Promise<any[]> {
        const query: any = {
            $text: { $search: prompt },
        };

        if (options?.platform) {
            query.platforms = { $regex: new RegExp(`^${options.platform}$`, 'i') };
        }

        if (options?.category) {
            query.category = { $regex: new RegExp(`^${options.category}$`, 'i') };
        }

        try {
            const results = await this.scrapedWorkflowModel
                .find(query, { score: { $meta: 'textScore' } })
                .sort({ score: { $meta: 'textScore' } })
                .limit(topK)
                .exec();

            return results.map(doc => ({
                id: doc.id,
                score: (doc as any)._doc.score || 0.5,
                title: doc.title,
                description: doc.description || '',
                category: doc.category || '',
                integrations: doc.integrations || [],
                platforms: doc.platforms || [],
                url: doc.url,
            }));
        } catch (error) {
            this.logger.error(`Fallback search failed: ${error.message}`);
            return [];
        }
    }

    /**
     * Trim workflow for context
     */
    private trimWorkflowForContext(workflow: Record<string, any>): Record<string, any> {
        if (!workflow) return {};

        const trimmed: Record<string, any> = {};

        if (workflow.nodes) {
            trimmed.nodes = workflow.nodes.map((node: any) => ({
                name: node.name,
                type: node.type,
                typeVersion: node.typeVersion,
                position: node.position,
                parameters: this.trimParameters(node.parameters),
            }));
        }

        if (workflow.connections) {
            trimmed.connections = workflow.connections;
        }

        return trimmed;
    }

    /**
     * Trim node parameters to essential keys
     */
    private trimParameters(params: Record<string, any>): Record<string, any> {
        if (!params) return {};

        const trimmed: Record<string, any> = {};
        const essentialKeys = [
            'operation', 'resource', 'chatId', 'text', 'url',
            'method', 'authentication', 'mode', 'model',
        ];

        for (const key of essentialKeys) {
            if (params[key] !== undefined) {
                trimmed[key] = params[key];
            }
        }

        return trimmed;
    }

    /**
     * Build user prompt
     */
    private buildUserPrompt(
        prompt: string,
        options?: { platform?: string; integrations?: string[] },
    ): string {
        let userPrompt = `Create an n8n workflow for: ${prompt}`;

        if (options?.platform) {
            userPrompt += `\nPlatform: ${options.platform}`;
        }
        if (options?.integrations?.length) {
            userPrompt += `\nRequired integrations: ${options.integrations.join(', ')}`;
        }

        return userPrompt;
    }

    /**
     * Generate text with RAG context (for analysis, recommendations, etc.)
     * Used by workflow analyzer and other non-workflow generation tasks
     */
    async generateWithRAG(prompt: string, ragContext: string): Promise<string> {
        try {
            this.logger.debug('🧠 Generating with RAG context...');

            const systemPrompt = `You are an expert n8n workflow optimization AI. 
You have deep knowledge of workflow best practices, optimization techniques, and n8n capabilities.
Analyze the provided context and provide detailed, actionable insights.`;

            const fullPrompt = `${systemPrompt}

Context:
${ragContext}

User Request:
${prompt}

Provide a detailed, structured response.`;

            // Try Gemini first
            if (this.gemini) {
                try {
                    const model = this.gemini.getGenerativeModel({ model: 'gemini-2.5-flash' });
                    const result = await model.generateContent(fullPrompt);
                    const response = result.response;
                    const text = response.text();
                    this.logger.debug('✅ Successfully generated with Gemini');
                    return text;
                } catch (geminiError) {
                    this.logger.warn(`Gemini failed: ${geminiError.message}, falling back to Groq`);
                }
            }

            // Fallback to Groq
            if (this.groq) {
                const message = await this.groq.chat.completions.create({
                    model: 'llama-3.3-70b-versatile',
                    max_tokens: 2048,
                    messages: [
                        {
                            role: 'user',
                            content: fullPrompt,
                        },
                    ],
                });
                const text = message.choices[0]?.message?.content || '';
                this.logger.debug('✅ Successfully generated with Groq');
                return text;
            }

            throw new Error('No AI service available (Gemini or Groq)');
        } catch (error) {
            this.logger.error(`Failed to generate with RAG: ${error.message}`);
            throw error;
        }
    }
}
