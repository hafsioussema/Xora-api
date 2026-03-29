import { Injectable, Logger } from '@nestjs/common';
import {
  Recommendation,
  ScoredRecommendation,
  WorkflowAnalysisResult,
  AnalysisByCategory,
  RecommendationCategory,
} from '../dto/workflow-analysis.dto';
import { API_COSTS, PERFORMANCE_METRICS } from '../constants/api-costs.constant';
import { AIWorkflowOrchestratorService } from '../../ai/services/ai-workflow-orchestrator.service';

interface HolisticMetricScores {
  security: number;
  performance: number;
  cost: number;
  errorHandling: number;
  efficiency: number;
}

interface HolisticRecommendation {
  metric?: string;
  nodeId?: string;
  nodeName?: string;
  issue?: string;
  solution?: string;
  impact?: string;
}

interface HolisticAnalysisResult {
  analysis_scratchpad?: {
    security_check?: string;
    performance_check?: string;
    cost_check?: string;
    errorHandling_check?: string;
    efficiency_check?: string;
  };
  scores?: Partial<HolisticMetricScores> & {
    errorhandling?: number;
    ['error-handling']?: number;
  };
  recommendations?: HolisticRecommendation[];
}

/**
 * Workflow Analyzer Service
 * Detects optimization opportunities in n8n workflows
 */
@Injectable()
export class WorkflowAnalyzerService {
  private readonly logger = new Logger(WorkflowAnalyzerService.name);

  constructor(private aiOrchestrator: AIWorkflowOrchestratorService) {}

  /**
   * Main analysis method - orchestrates all detection and scoring
   */
  async analyzeWorkflow(
    workflowData: any,
    documentation: string,
    token: string,
  ): Promise<WorkflowAnalysisResult> {
    this.logger.log(`📊 Starting workflow analysis for: ${workflowData.name}`);

    const nodes = workflowData.nodes || [];
    const connections = workflowData.connections || {};

    // Phase 1: Detect recommendations using static analysis
    const recommendations = [
      ...this.detectRedundantNodes(nodes),
      ...this.detectDuplicateSetTransforms(nodes),
      ...this.detectBatchableAPICalls(nodes, connections),
      ...this.detectLoopedSingleItemApiCalls(nodes, connections),
      ...this.detectFrequentSchedulePolling(nodes),
      ...this.detectMissingErrorHandling(nodes, connections),
      ...this.detectMissingDataCaching(nodes),
      ...this.analyzeCosting(nodes),
      ...this.auditSecurity(nodes),
    ];

    const holistic = await this.runHolisticMetricAnalysis(
      workflowData,
      documentation,
    );

    const holisticRecommendations = this.convertHolisticRecommendations(
      holistic,
      workflowData,
    );

    const mergedRecommendations = this.mergeRecommendations(
      recommendations,
      holisticRecommendations,
    );

    this.logger.debug(`🔍 Found ${mergedRecommendations.length} raw recommendations`);

    // Phase 2: Enrich with AI scores and explanations
    const scoredRecommendations = await this.enrichWithAI(
      mergedRecommendations,
      workflowData,
      documentation,
    );

    this.logger.debug(`✨ AI-enriched ${scoredRecommendations.length} recommendations`);

    // Phase 3: Calculate category scores
    const categorized = this.categorizeRecommendations(scoredRecommendations);
    const scores = this.calculateScores(scoredRecommendations, holistic?.scores);

    // Phase 4: Generate AI summary
    const summary = await this.generateSummary(
      scoredRecommendations,
      scores,
      documentation,
    );

    // Phase 5: Calculate stats
    const stats = this.calculateStats(scoredRecommendations);

    const result: WorkflowAnalysisResult = {
      workflowId: workflowData.id,
      workflowName: workflowData.name,
      analyzedAt: new Date(),
      scores,
      recommendations: scoredRecommendations,
      categorized,
      summary,
      stats,
    };

    this.logger.log(`✅ Workflow analysis complete. Overall score: ${scores.overall}/10`);
    return result;
  }

  /**
   * Detect redundant nodes (duplicate operations)
   */
  private detectRedundantNodes(nodes: any[]): Recommendation[] {
    const recommendations: Recommendation[] = [];
    const nodesByType = new Map<string, any[]>();

    // Group nodes by type
    nodes.forEach((node) => {
      const type = node.type;
      if (!nodesByType.has(type)) {
        nodesByType.set(type, []);
      }
      nodesByType.get(type)!.push(node);
    });

    // Check for duplicates within same type
    nodesByType.forEach((groupedNodes, type) => {
      if (groupedNodes.length > 1) {
        // For HTTP/API nodes, check if they have similar configurations
        const apiNodes = groupedNodes.filter((n) => n.type === 'n8n-nodes-base.httpRequest');
        if (apiNodes.length > 1) {
          // Check for similar URLs
          const urlMap = new Map<string, any[]>();
          apiNodes.forEach((node) => {
            const url = node.parameters?.url || '';
            if (!urlMap.has(url)) {
              urlMap.set(url, []);
            }
            urlMap.get(url)!.push(node);
          });

          urlMap.forEach((duplicates, url) => {
            if (duplicates.length > 1) {
              recommendations.push({
                id: `redundant-${duplicates[0].id}`,
                category: 'efficiency',
                title: 'Redundant API Calls Detected',
                description: `Found ${duplicates.length} nodes making the same API call to ${url}. Consider consolidating into a single node.`,
                affectedNodeIds: duplicates.map((n) => n.id),
                priority: 7,
              });
            }
          });
        }
      }
    });

    return recommendations;
  }

  /**
   * Detect sequential API calls that could be batched
   */
  private detectBatchableAPICalls(
    nodes: any[],
    connections: any,
  ): Recommendation[] {
    const recommendations: Recommendation[] = [];
    const apiNodes = nodes.filter(
      (n) =>
        n.type === 'n8n-nodes-base.httpRequest' ||
        n.type === 'n8n-nodes-base.airtable' ||
        n.type === 'n8n-nodes-base.googleSheets',
    );

    // Check if multiple API nodes are chained sequentially
    if (apiNodes.length > 2) {
      const sequential = this.findSequentialNodes(apiNodes, connections);
      if (sequential.length > 0) {
        recommendations.push({
          id: `batching-${sequential[0].id}`,
          category: 'performance',
          title: 'Sequential API Calls Can Be Batched',
          description: `${sequential.length} API calls are executed sequentially. Use HTTP request batching or parallel execution to speed up the workflow.`,
          affectedNodeIds: sequential.map((n) => n.id),
          priority: 8,
        });
      }
    }

    return recommendations;
  }

  /**
   * Find nodes that are chained sequentially
   */
  private findSequentialNodes(nodes: any[], connections: any): any[] {
    let bestChain: any[] = [];

    for (const startNode of nodes) {
      const chain: any[] = [];
      const visited = new Set<string>();
      let current: any = startNode;

      while (current) {
        const currentKey = current.id || current.name;
        if (!currentKey || visited.has(currentKey)) {
          break;
        }

        visited.add(currentKey);
        chain.push(current);

        const outgoingTargets = this.getOutgoingTargets(current, connections);
        const nextNode = nodes.find((n) =>
          outgoingTargets.includes(n.id) || outgoingTargets.includes(n.name),
        );

        if (!nextNode) {
          break;
        }

        current = nextNode;
      }

      if (chain.length > bestChain.length) {
        bestChain = chain;
      }
    }

    return bestChain.length > 1 ? bestChain : [];
  }

  /**
   * Detect missing error handlers
   */
  private detectMissingErrorHandling(nodes: any[], connections: any): Recommendation[] {
    const recommendations: Recommendation[] = [];
    const criticalNodes = nodes.filter(
      (n) =>
        n.type === 'n8n-nodes-base.httpRequest' ||
        n.type === 'n8n-nodes-base.airtable' ||
        n.type === 'n8n-nodes-base.stripe' ||
        n.type === 'n8n-nodes-base.twilio',
    );

    const nodesWithoutErrorHandling: any[] = [];

    criticalNodes.forEach((node) => {
      const continueOnFail =
        node?.continueOnFail === true ||
        node?.parameters?.options?.continueOnFail === true;

      if (continueOnFail) {
        return;
      }

      // Check if node has error catch node attached
      const outgoingTargets = this.getOutgoingTargets(node, connections);
      const hasErrorHandler = outgoingTargets.some((target) => {
        const targetNode = nodes.find((n) => n.id === target || n.name === target);
        return targetNode?.type === 'n8n-nodes-base.errorTrigger';
      });

      if (!hasErrorHandler) {
        nodesWithoutErrorHandling.push(node);
      }
    });

    if (nodesWithoutErrorHandling.length > 0) {
      recommendations.push({
        id: `error-handling-${nodesWithoutErrorHandling[0].id}`,
        category: 'error-handling',
        title: 'Missing Error Handlers',
        description: `${nodesWithoutErrorHandling.length} critical nodes (HTTP, API, Stripe, Twilio) don't have error handlers. Add error-catch nodes to improve reliability.`,
        affectedNodeIds: nodesWithoutErrorHandling.map((n) => n.id),
        priority: 9,
      });
    }

    return recommendations;
  }

  /**
   * Detect missing data caching opportunities
   */
  private detectMissingDataCaching(nodes: any[]): Recommendation[] {
    const recommendations: Recommendation[] = [];
    const dataSourceNodes = nodes.filter(
      (n) =>
        n.type === 'n8n-nodes-base.googleSheets' ||
        n.type === 'n8n-nodes-base.airtable' ||
        n.type === 'n8n-nodes-base.postgres' ||
        n.type === 'n8n-nodes-base.mysql',
    );

    // If same data is fetched multiple times, suggest caching
    const dataSourceMap = new Map<string, any[]>();
    dataSourceNodes.forEach((node) => {
      const key = `${node.type}-${node.parameters?.database || node.parameters?.spreadsheetId || ''}`;
      if (!dataSourceMap.has(key)) {
        dataSourceMap.set(key, []);
      }
      dataSourceMap.get(key)!.push(node);
    });

    dataSourceMap.forEach((duplicates, key) => {
      if (duplicates.length > 1) {
        recommendations.push({
          id: `caching-${duplicates[0].id}`,
          category: 'efficiency',
          title: 'Data Caching Opportunity',
          description: `Multiple nodes fetch from the same data source. Implement caching to reduce API calls by up to 60%.`,
          affectedNodeIds: duplicates.map((n) => n.id),
          priority: 6,
        });
      }
    });

    return recommendations;
  }

  private detectDuplicateSetTransforms(nodes: any[]): Recommendation[] {
    const recommendations: Recommendation[] = [];
    const setNodes = nodes.filter(
      (n) => n.type === 'n8n-nodes-base.set' && n?.disabled !== true,
    );

    if (setNodes.length < 2) {
      return recommendations;
    }

    const bySignature = new Map<string, any[]>();

    for (const node of setNodes) {
      const signature = JSON.stringify(node.parameters || {});
      if (!bySignature.has(signature)) {
        bySignature.set(signature, []);
      }
      bySignature.get(signature)!.push(node);
    }

    bySignature.forEach((dupes) => {
      if (dupes.length > 1) {
        recommendations.push({
          id: `eff-duplicate-set-${dupes[0].id}`,
          category: 'efficiency',
          title: 'Duplicate transformation nodes detected',
          description:
            `Found ${dupes.length} Set nodes with identical mappings. Consolidating them reduces workflow complexity and execution overhead.`,
          affectedNodeIds: dupes.map((n) => n.id),
          priority: 7,
        });
      }
    });

    return recommendations;
  }

  private detectLoopedSingleItemApiCalls(
    nodes: any[],
    connections: any,
  ): Recommendation[] {
    const recommendations: Recommendation[] = [];

    const loopNodes = nodes.filter((n) => {
      const type = String(n.type || '').toLowerCase();
      return (
        type.includes('splitinbatches') ||
        type.includes('loop') ||
        type.includes('split in batches')
      );
    });

    if (loopNodes.length === 0) {
      return recommendations;
    }

    const apiNodeTypes = new Set([
      'n8n-nodes-base.httpRequest',
      'n8n-nodes-base.airtable',
      'n8n-nodes-base.googleSheets',
      'n8n-nodes-base.mysql',
      'n8n-nodes-base.postgres',
    ]);

    for (const loopNode of loopNodes) {
      const batchSizeRaw =
        loopNode?.parameters?.batchSize ??
        loopNode?.parameters?.options?.batchSize ??
        loopNode?.parameters?.batch?.size;
      const batchSize = Number(batchSizeRaw);

      // We only flag truly single-item loops.
      if (Number.isFinite(batchSize) && batchSize > 1) {
        continue;
      }

      const loopTargets = this.getOutgoingTargets(loopNode, connections);
      const apiTargets = nodes.filter(
        (n) =>
          (loopTargets.includes(n.id) || loopTargets.includes(n.name)) &&
          apiNodeTypes.has(n.type),
      );

      if (apiTargets.length > 0) {
        recommendations.push({
          id: `perf-loop-api-${loopNode.id}`,
          category: 'performance',
          title: 'Single-item API calls inside loop detected',
          description:
            `Loop node "${loopNode.name}" appears to execute API calls sequentially. Consider bulk endpoints or batched requests to reduce runtime.`,
          affectedNodeIds: [loopNode.id, ...apiTargets.map((n) => n.id)],
          priority: 8,
        });
      }
    }

    return recommendations;
  }

  private detectFrequentSchedulePolling(nodes: any[]): Recommendation[] {
    const recommendations: Recommendation[] = [];

    const scheduleNodes = nodes.filter((n) => {
      const type = String(n.type || '').toLowerCase();
      return type.includes('scheduletrigger') || type.includes('cron');
    });

    for (const node of scheduleNodes) {
      const parameters = node.parameters || {};
      const textBlob = JSON.stringify(parameters).toLowerCase();

      const hasVeryFrequentPattern =
        textBlob.includes('every minute') ||
        textBlob.includes('every 1 minute') ||
        textBlob.includes('every 2 minutes') ||
        textBlob.includes('every 3 minutes') ||
        textBlob.includes('every 4 minutes') ||
        textBlob.includes('every 5 minutes') ||
        textBlob.includes('*/1') ||
        textBlob.includes('*/2') ||
        textBlob.includes('*/3') ||
        textBlob.includes('*/4') ||
        textBlob.includes('*/5');

      if (hasVeryFrequentPattern) {
        recommendations.push({
          id: `cost-frequent-polling-${node.id}`,
          category: 'cost',
          title: 'High-frequency polling detected',
          description:
            `Schedule trigger "${node.name}" appears to run every 1-5 minutes. Consider webhook/event-driven design or less frequent polling to reduce costs.`,
          affectedNodeIds: [node.id],
          priority: 7,
        });
      }
    }

    return recommendations;
  }

  /**
   * Analyze costing - detect expensive API usage
   */
  private analyzeCosting(nodes: any[]): Recommendation[] {
    const recommendations: Recommendation[] = [];

    nodes.forEach((node) => {
      const type = node.type;

      // Check for OpenAI usage (expensive)
      if (type === 'n8n-nodes-base.openaiChatModel') {
        const model = node.parameters?.model || 'gpt-3.5-turbo';
        if (model.includes('gpt-4')) {
          recommendations.push({
            id: `cost-openai-${node.id}`,
            category: 'cost',
            title: 'Expensive AI Model Detected',
            description: `Using ${model} is expensive. Consider switching to GPT-3.5-turbo or Groq (40x cheaper) for similar results.`,
            affectedNodeIds: [node.id],
            priority: 8,
          });
        }
      }

      // Check for excessive API calls
      if (
        type === 'n8n-nodes-base.httpRequest' ||
        type === 'n8n-nodes-base.airtable'
      ) {
        if (node.parameters?.method === 'GET') {
          // Getting all records could be expensive
          const getAll = node.parameters?.getAll === true;
          if (getAll) {
            recommendations.push({
              id: `cost-getall-${node.id}`,
              category: 'efficiency',
              title: 'Fetching All Records',
              description: `This node fetches all records from the API. Use pagination or filters to reduce API costs and improve performance.`,
              affectedNodeIds: [node.id],
              priority: 5,
            });
          }
        }
      }
    });

    return recommendations;
  }

  /**
   * Security audit - detect exposed credentials
   */
  private auditSecurity(nodes: any[]): Recommendation[] {
    const recommendations: Recommendation[] = [];

    const inspectValue = (
      value: any,
      node: any,
      path: string,
    ) => {
      if (typeof value !== 'string') {
        return;
      }

      const lowerValue = value.toLowerCase();
      const lowerPath = path.toLowerCase();
      const looksLikeSecretField =
        lowerPath.includes('key') ||
        lowerPath.includes('token') ||
        lowerPath.includes('password') ||
        lowerPath.includes('secret') ||
        lowerPath.includes('authorization') ||
        lowerPath.includes('bearer') ||
        lowerPath.includes('header');

      const looksLikeHardcodedSecret =
        /bearer\s+[a-z0-9._-]{10,}/i.test(value) ||
        /sk_[a-z0-9]{8,}/i.test(value) ||
        /api[_-]?key/i.test(lowerPath) ||
        /x-api-key/i.test(lowerPath);

      const usesEnvOrExpression =
        value.includes('{{$env.') ||
        value.includes('{{ $env.') ||
        value.includes('{{env(') ||
        value.includes('{{$json') ||
        value.includes('credentials') ||
        value.includes('={{');

      if ((looksLikeSecretField || looksLikeHardcodedSecret) && !usesEnvOrExpression && value.length > 8) {
        recommendations.push({
          id: `security-hardcoded-${node.id}-${path.replace(/[^a-zA-Z0-9]/g, '-')}`,
          category: 'security',
          title: 'Hardcoded credentials detected',
          description: `Node "${node.name}" appears to expose sensitive data in ${path}. Move secrets to n8n credentials or environment variables.`,
          affectedNodeIds: [node.id],
          priority: 10,
        });
      }
    };

    const walk = (obj: any, node: any, prefix = 'parameters') => {
      if (obj === null || obj === undefined) return;

      if (Array.isArray(obj)) {
        obj.forEach((item, idx) => walk(item, node, `${prefix}[${idx}]`));
        return;
      }

      if (typeof obj === 'object') {
        Object.entries(obj).forEach(([k, v]) => {
          walk(v, node, `${prefix}.${k}`);
        });
        return;
      }

      inspectValue(obj, node, prefix);
    };

    nodes.forEach((node) => {
      // Check for hardcoded values in parameters
      const parameters = node.parameters || {};
      walk(parameters, node);

      if (typeof parameters.url === 'string') {
        inspectValue(parameters.url, node, 'parameters.url');
      }
    });

    return recommendations;
  }

  /**
   * Enrich recommendations with AI scoring and explanations
   */
  private async enrichWithAI(
    recommendations: Recommendation[],
    workflowData: any,
    documentation: string,
  ): Promise<ScoredRecommendation[]> {
    if (recommendations.length === 0) {
      return [];
    }

    try {
      const prompt = `You are an n8n workflow optimization expert. Score and enrich these recommendations with detailed explanations.

For each recommendation, provide:
1. impactScore (0-10): How much this improves the workflow
2. effortScore (0-10): How hard it is to implement (0=easy, 10=hard)
3. whyThisHelps: Detailed explanation of benefits
4. estimatedSavings: Quantified improvement (e.g., "2x faster", "saves $50/month")

Workflow nodes: ${JSON.stringify(workflowData.nodes?.map((n) => ({ id: n.id, name: n.name, type: n.type })) || [])}

Raw recommendations:
${JSON.stringify(
  recommendations.map((r) => ({
    id: r.id,
    category: r.category,
    title: r.title,
    description: r.description,
  })),
)}

n8n Documentation context:
${documentation.substring(0, 2000)}

IMPORTANT:
- Keep category balance: do not over-focus on error handling.
- If issues exist in security/performance/cost/efficiency, reflect that in impact/effort.
- Keep scores differentiated and evidence-based.

Return ONLY a valid JSON array. Do NOT use markdown fences.
Include: impactScore, effortScore, whyThisHelps, estimatedSavings for each.`;

      const enrichedText = await this.aiOrchestrator.generateWithRAG(prompt, documentation);
      const enrichedList = this.parseAIJsonArray(enrichedText);
      this.logger.debug(`🧠 Parsed AI enrichment payload with ${enrichedList.length} items`);

      return recommendations.map((rec, idx) => {
        const enriched = enrichedList[idx] || {};
        return {
          ...rec,
          impact: this.scoreToLevel(enriched.impactScore || 5),
          impactScore: enriched.impactScore || 5,
          effort: this.scoreToEffort(enriched.effortScore || 5),
          effortScore: enriched.effortScore || 5,
          whyThisHelps:
            enriched.whyThisHelps ||
            'This recommendation will improve your workflow efficiency and reliability.',
          estimatedSavings: enriched.estimatedSavings,
          preview: {
            changes: [`Implement: ${rec.title}`],
            affectedNodeIds: rec.affectedNodeIds,
            visualChange: `Changes to ${rec.affectedNodeIds.length} node(s)`,
          },
        };
      });
    } catch (error) {
      this.logger.warn(`Failed to enrich with AI, using defaults: ${error.message}`);
      return recommendations.map((rec) => ({
        ...rec,
        impact: this.scoreToLevel(rec.priority || 5),
        impactScore: rec.priority || 5,
        effort: 'Medium' as const,
        effortScore: 5,
        whyThisHelps: `Implementing this recommendation will improve your workflow: ${rec.description}`,
        preview: {
          changes: [`Implement: ${rec.title}`],
          affectedNodeIds: rec.affectedNodeIds,
          visualChange: `Changes to ${rec.affectedNodeIds.length} node(s)`,
        },
      }));
    }
  }

  private getOutgoingTargets(node: any, connections: any): string[] {
    if (!connections || !node) {
      return [];
    }

    const sourceKeyCandidates = [node.id, node.name].filter(Boolean);
    const targets = new Set<string>();

    for (const sourceKey of sourceKeyCandidates) {
      const sourceConnections = connections[sourceKey];
      if (!sourceConnections) {
        continue;
      }

      // Legacy/simple shape: [{ node: 'nextId' }]
      if (Array.isArray(sourceConnections)) {
        sourceConnections
          .map((conn: any) => conn?.node)
          .filter((target: any) => typeof target === 'string')
          .forEach((target: string) => targets.add(target));
        continue;
      }

      // n8n canonical shape: { main: [[{ node, type, index }], ...] }
      if (Array.isArray(sourceConnections.main)) {
        sourceConnections.main
          .flatMap((branch: any) => (Array.isArray(branch) ? branch : []))
          .map((conn: any) => conn?.node)
          .filter((target: any) => typeof target === 'string')
          .forEach((target: string) => targets.add(target));
      }
    }

    return Array.from(targets);
  }

  private parseAIJsonArray(raw: string): any[] {
    if (!raw || typeof raw !== 'string') {
      throw new Error('AI response is empty or invalid');
    }

    const trimmed = raw.trim();

    const tryParse = (text: string): any[] | null => {
      try {
        const parsed = JSON.parse(text);
        if (Array.isArray(parsed)) {
          return parsed;
        }
        if (parsed && Array.isArray(parsed.recommendations)) {
          return parsed.recommendations;
        }
        return null;
      } catch {
        return null;
      }
    };

    // 1) Direct parse
    const direct = tryParse(trimmed);
    if (direct) {
      return direct;
    }

    // 2) Strip markdown fences
    const fenced = trimmed.match(/```(?:json)?\s*([\s\S]*?)\s*```/i);
    if (fenced?.[1]) {
      const parsed = tryParse(fenced[1].trim());
      if (parsed) {
        return parsed;
      }
    }

    // 3) Extract first JSON array block
    const arrayBlock = trimmed.match(/\[[\s\S]*\]/);
    if (arrayBlock?.[0]) {
      const parsed = tryParse(arrayBlock[0]);
      if (parsed) {
        return parsed;
      }
    }

    // 4) Extract first JSON object block (with recommendations key)
    const objectBlock = trimmed.match(/\{[\s\S]*\}/);
    if (objectBlock?.[0]) {
      const parsed = tryParse(objectBlock[0]);
      if (parsed) {
        return parsed;
      }
    }

    throw new Error('Could not parse AI enrichment JSON');
  }

  private async runHolisticMetricAnalysis(
    workflowData: any,
    documentation: string,
  ): Promise<HolisticAnalysisResult | null> {
    try {
      const compactWorkflow = this.compactWorkflowForPrompt(workflowData);

      const prompt = `**Role & Objective**
You are an elite AI Workflow Optimizer and Senior Automation Architect. Your job is to analyze JSON-based workflow definitions (specifically n8n schemas), identify anti-patterns, and suggest concrete optimizations.

**CRITICAL INSTRUCTION:** Do NOT over-index on Error Handling. You MUST systematically evaluate the workflow against ALL FIVE metrics before making recommendations.

**Evaluation Metrics & Where to Look:**

**1. Security**
* *What to look for:* Inspect parameters like header/query/auth values and URL usage in HTTP/API nodes.
* *Red Flags:* Hardcoded API keys, bearer tokens, or passwords. These should use env vars or n8n credentials.

**2. Performance**
* *What to look for:* Inspect graph structure and loop/batch patterns.
* *Red Flags:* Sequential single-item API calls in loops. No pagination/limits when fetching large datasets.

**3. Cost**
* *What to look for:* Schedule intervals and AI model selection.
* *Red Flags:* Polling too frequently. Heavy models for simple tasks.

**4. Error Handling**
* *What to look for:* External API/DB nodes and failure routes.
* *Red Flags:* Missing continue-on-fail/error routes.

**5. Efficiency**
* *What to look for:* Duplicate or redundant node chains.
* *Red Flags:* Duplicate set/transform nodes, unnecessary branching.

**Output Rules**
1. Output valid minified JSON ONLY.
2. Do not use markdown fences.
3. You MUST fill analysis_scratchpad for EVERY metric.
4. Scores must be differentiated by actual evidence from this workflow.

**Expected JSON Output Format:**
{"analysis_scratchpad":{"security_check":"...","performance_check":"...","cost_check":"...","errorHandling_check":"...","efficiency_check":"..."},"scores":{"security":0,"performance":0,"cost":0,"errorHandling":0,"efficiency":0},"recommendations":[{"metric":"Security","nodeId":"node-123-id","nodeName":"HTTP Request","issue":"...","solution":"...","impact":"..."}]}

Workflow JSON:
${JSON.stringify(compactWorkflow)}

Documentation context:
${documentation.substring(0, 2200)}`;

      const raw = await this.aiOrchestrator.generateWithRAG(prompt, documentation);
      const parsed = this.parseHolisticAnalysis(raw);

      if (!parsed) {
        return null;
      }

      if (!this.hasCompleteScratchpad(parsed)) {
        this.logger.warn('Holistic analysis missing complete scratchpad, ignoring AI metric override');
        return null;
      }

      return parsed;
    } catch (error: any) {
      this.logger.warn(`Holistic metric analysis failed, continuing with static scoring: ${error?.message || error}`);
      return null;
    }
  }

  private compactWorkflowForPrompt(workflowData: any): any {
    const nodes = Array.isArray(workflowData?.nodes) ? workflowData.nodes : [];

    return {
      id: workflowData?.id,
      name: workflowData?.name,
      active: workflowData?.active,
      settings: workflowData?.settings || {},
      nodes: nodes.map((node: any) => ({
        id: node?.id,
        name: node?.name,
        type: node?.type,
        typeVersion: node?.typeVersion,
        continueOnFail: node?.continueOnFail,
        onError: node?.onError,
        parameters: node?.parameters || {},
      })),
      connections: workflowData?.connections || {},
    };
  }

  private parseHolisticAnalysis(raw: string): HolisticAnalysisResult | null {
    if (!raw || typeof raw !== 'string') {
      return null;
    }

    const cleaned = raw.trim();

    const tryParse = (text: string): HolisticAnalysisResult | null => {
      try {
        const parsed = JSON.parse(text);
        if (parsed && typeof parsed === 'object') {
          return parsed as HolisticAnalysisResult;
        }
        return null;
      } catch {
        return null;
      }
    };

    const direct = tryParse(cleaned);
    if (direct) {
      return direct;
    }

    const fenced = cleaned.match(/```(?:json)?\s*([\s\S]*?)\s*```/i);
    if (fenced?.[1]) {
      const parsed = tryParse(fenced[1].trim());
      if (parsed) {
        return parsed;
      }
    }

    const block = cleaned.match(/\{[\s\S]*\}/);
    if (block?.[0]) {
      return tryParse(block[0]);
    }

    return null;
  }

  private hasCompleteScratchpad(result: HolisticAnalysisResult): boolean {
    const sp = result.analysis_scratchpad;
    if (!sp) return false;

    const required = [
      sp.security_check,
      sp.performance_check,
      sp.cost_check,
      sp.errorHandling_check,
      sp.efficiency_check,
    ];

    return required.every((v) => typeof v === 'string' && v.trim().length > 0);
  }

  private normalizeMetricName(metric?: string): RecommendationCategory | null {
    if (!metric) return null;
    const normalized = metric.toLowerCase().trim();

    if (normalized.includes('security')) return 'security';
    if (normalized.includes('performance')) return 'performance';
    if (normalized.includes('cost')) return 'cost';
    if (normalized.includes('error')) return 'error-handling';
    if (normalized.includes('efficiency')) return 'efficiency';

    return null;
  }

  private findNodeIdByName(workflowData: any, nodeName?: string): string | null {
    if (!nodeName || !Array.isArray(workflowData?.nodes)) {
      return null;
    }

    const byExactName = workflowData.nodes.find((n: any) => n?.name === nodeName);
    if (byExactName?.id) {
      return byExactName.id;
    }

    const normalized = nodeName.toLowerCase().trim();
    const byLooseName = workflowData.nodes.find((n: any) =>
      typeof n?.name === 'string' && n.name.toLowerCase().trim() === normalized,
    );
    return byLooseName?.id || null;
  }

  private convertHolisticRecommendations(
    holistic: HolisticAnalysisResult | null,
    workflowData: any,
  ): Recommendation[] {
    if (!holistic?.recommendations || !Array.isArray(holistic.recommendations)) {
      return [];
    }

    return holistic.recommendations
      .map((rec, idx): Recommendation | null => {
        const category = this.normalizeMetricName(rec.metric);
        if (!category) {
          return null;
        }

        const resolvedNodeId =
          (rec.nodeId && String(rec.nodeId).trim()) ||
          this.findNodeIdByName(workflowData, rec.nodeName) ||
          `workflow-${category}`;

        const issue = (rec.issue || '').trim();
        const solution = (rec.solution || '').trim();
        const impact = (rec.impact || '').trim();
        const titleSource = issue || solution || 'Optimization opportunity';

        return {
          id: `ai-holistic-${category}-${resolvedNodeId}-${idx}`,
          category,
          title: titleSource.substring(0, 90),
          description: [issue, solution, impact].filter(Boolean).join(' '),
          affectedNodeIds: [resolvedNodeId],
          priority: 6,
        };
      })
      .filter((rec): rec is Recommendation => !!rec);
  }

  private mergeRecommendations(
    base: Recommendation[],
    extra: Recommendation[],
  ): Recommendation[] {
    if (!extra.length) {
      return base;
    }

    const merged = [...base];
    const seen = new Set(
      base.map((r) => `${r.category}|${(r.affectedNodeIds || []).slice().sort().join(',')}|${r.title.toLowerCase()}`),
    );

    for (const rec of extra) {
      const key = `${rec.category}|${(rec.affectedNodeIds || []).slice().sort().join(',')}|${rec.title.toLowerCase()}`;
      if (seen.has(key)) continue;
      seen.add(key);
      merged.push(rec);
    }

    return merged;
  }

  /**
   * Convert numeric score to level
   */
  private scoreToLevel(score: number): 'High' | 'Medium' | 'Low' {
    if (score >= 7) return 'High';
    if (score >= 4) return 'Medium';
    return 'Low';
  }

  /**
   * Convert numeric score to effort level
   */
  private scoreToEffort(score: number): 'Easy' | 'Medium' | 'Hard' {
    if (score <= 3) return 'Easy';
    if (score <= 6) return 'Medium';
    return 'Hard';
  }

  /**
   * Categorize recommendations
   */
  private categorizeRecommendations(
    recommendations: ScoredRecommendation[],
  ): AnalysisByCategory {
    const result: AnalysisByCategory = {
      security: [],
      performance: [],
      cost: [],
      'error-handling': [],
      efficiency: [],
    };

    recommendations.forEach((rec) => {
      result[rec.category].push(rec);
    });

    // Sort by impact score within each category
    Object.keys(result).forEach((key) => {
      result[key as RecommendationCategory].sort(
        (a, b) => b.impactScore - a.impactScore,
      );
    });

    return result;
  }

  /**
   * Calculate overall and category scores
   */
  private normalizeScoreValue(value: unknown): number | null {
    const num = typeof value === 'number' ? value : Number(value);
    if (!Number.isFinite(num)) {
      return null;
    }

    return Math.max(0, Math.min(10, Math.round(num * 10) / 10));
  }

  private extractHolisticScores(
    aiScores?: Partial<HolisticMetricScores> & {
      errorhandling?: number;
      ['error-handling']?: number;
    },
  ): Partial<HolisticMetricScores> {
    if (!aiScores) {
      return {};
    }

    const errorHandlingCandidate =
      aiScores.errorHandling ?? aiScores.errorhandling ?? aiScores['error-handling'];

    const normalized: Partial<HolisticMetricScores> = {};

    const security = this.normalizeScoreValue(aiScores.security);
    const performance = this.normalizeScoreValue(aiScores.performance);
    const cost = this.normalizeScoreValue(aiScores.cost);
    const errorHandling = this.normalizeScoreValue(errorHandlingCandidate);
    const efficiency = this.normalizeScoreValue(aiScores.efficiency);

    if (security !== null) normalized.security = security;
    if (performance !== null) normalized.performance = performance;
    if (cost !== null) normalized.cost = cost;
    if (errorHandling !== null) normalized.errorHandling = errorHandling;
    if (efficiency !== null) normalized.efficiency = efficiency;

    return normalized;
  }

  private calculateScores(
    recommendations: ScoredRecommendation[],
    aiScores?: Partial<HolisticMetricScores> & {
      errorhandling?: number;
      ['error-handling']?: number;
    },
  ) {
    const categories: RecommendationCategory[] = [
      'security',
      'performance',
      'cost',
      'error-handling',
      'efficiency',
    ];

    const scores: any = {};
    const categoryWeights: Record<string, number> = {};
    const normalizedAIScores = this.extractHolisticScores(aiScores);
    const categoryToScoreKey: Record<RecommendationCategory, keyof HolisticMetricScores> = {
      security: 'security',
      performance: 'performance',
      cost: 'cost',
      'error-handling': 'errorHandling',
      efficiency: 'efficiency',
    };

    categories.forEach((cat) => {
      const holisticScoreKey = categoryToScoreKey[cat];
      const aiScore = normalizedAIScores[holisticScoreKey];
      const normalizedCategoryKey = cat.replace('-', '');

      if (typeof aiScore === 'number') {
        scores[normalizedCategoryKey] = aiScore;
        categoryWeights[cat] = 2;
        return;
      }

      const catRecs = recommendations.filter((r) => r.category === cat);
      if (catRecs.length === 0) {
        scores[normalizedCategoryKey] = 10; // No issues = perfect score
        categoryWeights[cat] = 1;
      } else {
        const avgScore =
          catRecs.reduce((sum, r) => sum + (10 - r.impactScore), 0) / catRecs.length;
        scores[normalizedCategoryKey] = Math.max(0, Math.min(10, Math.round(avgScore)));

        // Categories with detected issues should influence overall score more.
        // This avoids inflated overall scores when only one category has problems.
        categoryWeights[cat] = Math.min(3, 1 + catRecs.length);
      }
    });

    // Overall = weighted average of categories
    // (issue categories count more than clean categories)
    let weightedSum = 0;
    let totalWeight = 0;
    categories.forEach((cat) => {
      const key = cat.replace('-', '');
      const weight = categoryWeights[cat] || 1;
      weightedSum += (scores[key] || 0) * weight;
      totalWeight += weight;
    });

    scores.overall = Math.round(weightedSum / Math.max(totalWeight, 1));

    // Keep backward compatibility with existing frontend keys
    scores.errorHandling = scores.errorhandling;

    this.logger.debug(
      `📈 Score breakdown => security:${scores.security}, performance:${scores.performance}, cost:${scores.cost}, errorhandling:${scores.errorhandling}, efficiency:${scores.efficiency}, overall:${scores.overall}`,
    );

    return scores;
  }

  /**
   * Calculate stats
   */
  private calculateStats(recommendations: ScoredRecommendation[]) {
    const costRecs = recommendations.filter((r) => r.category === 'cost');
    let estimatedMonthlySavings = 0;

    costRecs.forEach((rec) => {
      if (rec.estimatedSavings?.includes('$')) {
        const match = rec.estimatedSavings.match(/\$(\d+)/);
        if (match) {
          estimatedMonthlySavings += parseInt(match[1]);
        }
      }
    });

    return {
      totalRecommendations: recommendations.length,
      estimatedMonthlySavings: estimatedMonthlySavings > 0 ? estimatedMonthlySavings : undefined,
      performanceImprovement: recommendations.find((r) =>
        r.estimatedSavings?.includes('x faster'),
      )?.estimatedSavings,
      criticalSecurityIssues: recommendations.filter((r) => r.category === 'security')
        .length,
    };
  }

  /**
   * Generate AI summary
   */
  private async generateSummary(
    recommendations: ScoredRecommendation[],
    scores: any,
    documentation: string,
  ): Promise<string> {
    try {
      const topRecs = recommendations.slice(0, 3);
      const prompt = `Summarize this workflow analysis in 2-3 sentences. Focus on the biggest opportunities.

Overall Score: ${scores.overall}/10
Top Recommendations: ${topRecs.map((r) => r.title).join(', ')}

Workflow categories status:
- Security: ${scores.security}/10
- Performance: ${scores.performance}/10
- Cost: ${scores.cost}/10
- Error Handling: ${scores.errorhandling}/10
- Efficiency: ${scores.efficiency}/10`;

      const summary = await this.aiOrchestrator.generateWithRAG(
        prompt,
        documentation,
      );
      return summary;
    } catch (error) {
      return 'Your workflow has optimization opportunities across multiple categories. Review the recommendations to improve security, performance, cost efficiency, and reliability.';
    }
  }
}
