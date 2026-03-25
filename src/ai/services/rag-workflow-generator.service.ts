import { Injectable, Logger } from '@nestjs/common';
import { ConfigService } from '@nestjs/config';
import { GoogleGenerativeAI } from '@google/generative-ai';
import Groq from 'groq-sdk';
import { WorkflowEmbedderService, SimilarWorkflow } from '../../scraping/services/workflow-embedder.service';
import { DocEmbedderService } from '../../scraping/services/doc-embedder.service';
import { InjectModel } from '@nestjs/mongoose';
import { Model } from 'mongoose';
import { ScrapedWorkflow } from '../../scraping/schemas/scraped-workflow.schema';

/**
 * Result of a RAG-based workflow generation
 */
export interface RAGGenerationResult {
    workflow: Record<string, any>;
    references: SimilarWorkflow[];
    explanation: string;
    suggestedName: string;
}

/**
 * RAG Workflow Generator Service
 *
 * Uses Pinecone (vector search) to find similar workflows,
 * then feeds them as context to Groq LLM to generate/adapt
 * a new n8n workflow matching the user's prompt.
 */
@Injectable()
export class RAGWorkflowGeneratorService {
    private readonly logger = new Logger(RAGWorkflowGeneratorService.name);
    private gemini: GoogleGenerativeAI;
    private groq: Groq;

    constructor(
        private configService: ConfigService,
        private embedderService: WorkflowEmbedderService,
        private docEmbedderService: DocEmbedderService,
        @InjectModel(ScrapedWorkflow.name)
        private scrapedWorkflowModel: Model<ScrapedWorkflow>,
    ) {
        const geminiKey = this.configService.get<string>('GEMINI_API_KEY');
        if (geminiKey) {
            this.gemini = new GoogleGenerativeAI(geminiKey);
        }

        const groqKey = this.configService.get<string>('GROQ_API_KEY');
        if (!groqKey) {
            this.logger.warn('GROQ_API_KEY is not set. RAG generation fallback to Gemini or fail.');
        } else {
            this.groq = new Groq({ apiKey: groqKey });
        }
    }

    /**
     * Generate a workflow using RAG: search similar → build context → LLM generates
     * @param prompt - User's natural language description
     * @param options - Optional filters (platform, integrations, category, topK)
     */
    async generateWorkflow(
        prompt: string,
        options: {
            platform?: string;
            integrations?: string[];
            category?: string;
            topK?: number;
        } = {},
    ): Promise<RAGGenerationResult> {
        const topK = options.topK || 5;

        // Step 1: Enrich query with platform/integrations context
        const enrichedQuery = this.buildEnrichedQuery(prompt, options);
        this.logger.log(`🔍 Searching similar workflows for: "${enrichedQuery.substring(0, 80)}..."`);

        // Step 2: Search similar workflows in Pinecone (with Fallback to MongoDB)
        const filters = this.buildPineconeFilters(options);
        let similarWorkflows: SimilarWorkflow[] = [];

        try {
            similarWorkflows = await this.embedderService.searchSimilarWorkflows(
                enrichedQuery,
                topK,
                filters,
            );
        } catch (error) {
            this.logger.warn(`Vector search failed, falling back to MongoDB text search: ${error.message}`);
        }

        // If no vector results, use MongoDB text search
        if (similarWorkflows.length === 0) {
            this.logger.log('🕵️ No semantic results found. Using MongoDB keywords search fallback...');
            similarWorkflows = await this.fallbackTextSearch(prompt, topK, options);
        }

        this.logger.log(`📊 Found ${similarWorkflows.length} similar workflows`);

        // Step 3: Fetch full workflow JSON from MongoDB for top results
        const workflowContexts = await this.fetchFullWorkflowData(similarWorkflows);

        // Step 4: Search relevant documentation (extract node types used in similar workflows)
        const nodeTypesInContext = workflowContexts
            .flatMap(ctx => ctx.workflow?.nodes?.map((n: any) => n.type) || []);
        const docResults = await this.docEmbedderService.searchDocs(enrichedQuery, 3, nodeTypesInContext)
            .catch(async () => this.docEmbedderService.searchDocsFallback(enrichedQuery, 3));
        this.logger.log(`📖 Found ${docResults.length} relevant documentation pages`);

        // Step 5: Build LLM prompt with RAG context (workflows + docs)
        const systemPrompt = this.buildSystemPrompt(workflowContexts, options, docResults);
        const userPrompt = this.buildUserPrompt(prompt, options);

        // Step 6: Generate with Gemini (Primary) or Groq (Fallback)
        this.logger.log('🤖 Generating workflow with AI...');
        let generated: { workflow: Record<string, any>; explanation: string };
        
        if (this.gemini) {
            this.logger.log('Using Gemini (1.5-flash) primary...');
            try {
                generated = await this.callGemini(systemPrompt, userPrompt);
            } catch (error) {
                if (this.groq) {
                    this.logger.warn(`Gemini primary failed, falling back to Groq: ${error.message}`);
                    generated = await this.callGroq(systemPrompt, userPrompt);
                } else {
                    throw error;
                }
            }
        } else if (this.groq) {
            this.logger.log('Using Groq (Llama-3.3-70b) as primary fallback...');
            generated = await this.callGroq(systemPrompt, userPrompt);
        } else {
            throw new Error('No AI provider (Gemini or Groq) is configured');
        }

        // Sanitize the generated workflow to ensure it renders correctly in n8n-demo
        const sanitizedWorkflow = this.sanitizeWorkflow(generated.workflow);
        const suggestedName = this.deriveSuggestedName(prompt, sanitizedWorkflow);

        return {
            workflow: sanitizedWorkflow,
            references: similarWorkflows,
            explanation: generated.explanation,
            suggestedName,
        };
    }

    /**
     * Sanitizes the AI-generated workflow JSON to ensure it meets n8n strict schema requirements.
     * Prevents "Could not load workflow preview" errors in the frontend.
     */
    private sanitizeWorkflow(workflow: Record<string, any>): Record<string, any> {
        const sanitized = { ...workflow };
        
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

        // Provide defaults and IDs to all nodes
        sanitized.nodes = sanitized.nodes.map((node: any, idx: number) => {
            return {
                ...node,
                id: node.id || `node-generate-${Date.now()}-${idx}-${Math.floor(Math.random() * 1000)}`,
                name: node.name || `Node ${idx + 1}`,
                type: node.type || 'n8n-nodes-base.noOp',
                typeVersion: node.typeVersion || 1,
                position: Array.isArray(node.position) && node.position.length === 2 
                    ? node.position 
                    : [250 * idx, 300],
                parameters: node.parameters || {},
            };
        });

        // Ensure all connections reference valid nodes (basic array check)
        for (const [nodeName, nodeConns] of Object.entries(sanitized.connections)) {
            if (!nodeConns || typeof nodeConns !== 'object') {
                delete sanitized.connections[nodeName];
                continue;
            }
            // "main" socket should be array of arrays of objects. Try to fix if it's just array of objects
            if (nodeConns['main'] && Array.isArray(nodeConns['main'])) {
                if (nodeConns['main'].length > 0 && !Array.isArray(nodeConns['main'][0])) {
                    // It's probably `[ { "node": "A", "type": "main", "index": 0 } ]` instead of `[ [ { ... } ] ]`
                    nodeConns['main'] = [nodeConns['main']];
                }
            }
        }

        return sanitized;
    }

    private deriveSuggestedName(prompt: string, workflow: any): string {
        // Try to find a good name. Default to "AI Generated Workflow"
        if (prompt.length < 30) return prompt;
        
        const triggerNode = workflow.nodes?.find((n: any) => n.type.toLowerCase().includes('trigger') || n.type.toLowerCase().includes('webhook'));
        if (triggerNode) {
            const platform = triggerNode.type.split('.').pop()?.replace('Trigger', '') || 'AI';
            return `${platform} Automation: ${prompt.substring(0, 20)}...`;
        }

        return `Smart Workflow: ${prompt.substring(0, 25)}...`;
    }

    /**
     * Enrich the query with platform and integration hints
     */
    private buildEnrichedQuery(
        prompt: string,
        options: { platform?: string; integrations?: string[] },
    ): string {
        let query = prompt;
        if (options.platform) {
            query += ` platform:${options.platform}`;
        }
        if (options.integrations?.length) {
            query += ` integrations:${options.integrations.join(',')}`;
        }
        return query;
    }

    /**
     * Build Pinecone metadata filters
     */
    private buildPineconeFilters(
        options: { platform?: string; category?: string },
    ): Record<string, any> | undefined {
        const filters: Record<string, any> = {};

        if (options.platform) {
            const p = options.platform.toLowerCase();
            const capitalized = p.charAt(0).toUpperCase() + p.slice(1);
            filters.platforms = { $in: [p, capitalized] };
        }
        if (options.category) {
            const c = options.category.toLowerCase();
            const capitalized = c.charAt(0).toUpperCase() + c.slice(1);
            filters.category = { $in: [c, capitalized] };
        }

        return Object.keys(filters).length > 0 ? filters : undefined;
    }

    /**
     * Fetch full workflow JSON data from MongoDB for context
     */
    private async fetchFullWorkflowData(
        similarWorkflows: SimilarWorkflow[],
    ): Promise<Array<{ title: string; workflow: Record<string, any>; score: number }>> {
        const contexts: Array<{ title: string; workflow: Record<string, any>; score: number }> = [];

        for (const sw of similarWorkflows.slice(0, 3)) {
            try {
                const doc = await this.scrapedWorkflowModel.findOne({
                    $or: [
                        { url: sw.url },
                        { title: sw.title },
                    ],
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
     * Fallback to MongoDB text search if vector search is unavailable
     */
    private async fallbackTextSearch(
        prompt: string,
        topK: number,
        options: { platform?: string; integrations?: string[]; category?: string },
    ): Promise<SimilarWorkflow[]> {
        const query: any = {
            $text: { $search: prompt },
        };

        if (options.platform) {
            // Case-insensitive regex match for platform
            query.platforms = { $regex: new RegExp(`^${options.platform}$`, 'i') };
        }

        if (options.category) {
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
     * Build the system prompt with RAG context
     */
    private buildSystemPrompt(
        contexts: Array<{ title: string; workflow: Record<string, any>; score: number }>,
        options: { platform?: string },
        docContexts: Array<{ title: string; content: string; url: string }> = [],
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

        if (options.platform) {
            systemPrompt += `\n\n## Target Platform
The workflow should be built for: ${options.platform}`;
        }

        if (docContexts.length > 0) {
            systemPrompt += `\n\n## Official n8n Documentation
Use the following documentation to ensure correct node configuration and parameter names:\n`;
            for (const doc of docContexts) {
                systemPrompt += `\n### ${doc.title} (${doc.url})
${doc.content}\n`;
            }
        }

        if (contexts.length > 0) {
            systemPrompt += `\n\n## Reference Workflows (for inspiration)
Below are similar existing workflows. Use them as structural inspiration but adapt to the user's specific needs.\n`;

            for (const ctx of contexts) {
                // Trim workflow JSON to avoid exceeding token limits
                const trimmedWorkflow = this.trimWorkflowForContext(ctx.workflow);
                systemPrompt += `\n### "${ctx.title}" (similarity: ${(ctx.score * 100).toFixed(0)}%)
\`\`\`json
${JSON.stringify(trimmedWorkflow, null, 2).substring(0, 2000)}
\`\`\`\n`;
            }
        }

        return systemPrompt;
    }

    /**
     * Build the user prompt
     */
    private buildUserPrompt(
        prompt: string,
        options: { platform?: string; integrations?: string[] },
    ): string {
        let userPrompt = `Create an n8n workflow for: ${prompt}`;

        if (options.platform) {
            userPrompt += `\nPlatform: ${options.platform}`;
        }
        if (options.integrations?.length) {
            userPrompt += `\nRequired integrations: ${options.integrations.join(', ')}`;
        }

        return userPrompt;
    }

    /**
     * Trim workflow JSON to keep only essential structure for context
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
                // Only keep essential parameters
                parameters: this.trimParameters(node.parameters),
            }));
        }

        if (workflow.connections) {
            trimmed.connections = workflow.connections;
        }

        return trimmed;
    }

    /**
     * Trim node parameters to essential keys only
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
     * Call Groq to generate the workflow
     */
    private async callGroq(
        systemPrompt: string,
        userPrompt: string,
    ): Promise<{ workflow: Record<string, any>; explanation: string }> {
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

            // If response has workflow + explanation keys
            if (parsed.workflow && typeof parsed.workflow === 'object') {
                return {
                    workflow: parsed.workflow,
                    explanation: parsed.explanation || 'Workflow generated successfully.',
                };
            }

            // If response IS the workflow itself (has nodes)
            if (parsed.nodes && parsed.connections) {
                return {
                    workflow: parsed,
                    explanation: 'Workflow generated successfully.',
                };
            }

            throw new Error('Response does not contain a valid workflow structure');
        } catch (error) {
            this.logger.error(`Groq generation failed: ${error.message}`);
            throw error;
        }
    }

    /**
     * Call Gemini LLM as fallback
     */
    private async callGemini(
        systemPrompt: string,
        userPrompt: string,
    ): Promise<{ workflow: Record<string, any>; explanation: string }> {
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

            const prompt = `${systemPrompt}\n\nUSER REQUEST: ${userPrompt}\n\nResponse (JSON format):`;
            const result = await model.generateContent(prompt);
            const content = result.response.text();

            if (!content) {
                throw new Error('Empty response from Gemini');
            }

            const cleaned = content.replace(/```json\n?|```/g, '').trim();
            const parsed = JSON.parse(cleaned);

            if (parsed.workflow && typeof parsed.workflow === 'object') {
                return {
                    workflow: parsed.workflow,
                    explanation: parsed.explanation || 'Workflow generated successfully.',
                };
            }

            if (parsed.nodes && parsed.connections) {
                return {
                    workflow: parsed,
                    explanation: 'Workflow generated successfully.',
                };
            }

            throw new Error('Response does not contain a valid workflow structure');
        } catch (error) {
            this.logger.warn(`Gemini generation attempt failed: ${error.message}. Fallback may be attempted.`);
            throw error;
        }
    }
}
