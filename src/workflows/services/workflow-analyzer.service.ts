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
      ...this.detectBatchableAPICalls(nodes, connections),
      ...this.detectMissingErrorHandling(nodes, connections),
      ...this.detectMissingDataCaching(nodes),
      ...this.analyzeCosting(nodes),
      ...this.auditSecurity(nodes),
    ];

    this.logger.debug(`🔍 Found ${recommendations.length} raw recommendations`);

    // Phase 2: Enrich with AI scores and explanations
    const scoredRecommendations = await this.enrichWithAI(
      recommendations,
      workflowData,
      documentation,
    );

    this.logger.debug(`✨ AI-enriched ${scoredRecommendations.length} recommendations`);

    // Phase 3: Calculate category scores
    const categorized = this.categorizeRecommendations(scoredRecommendations);
    const scores = this.calculateScores(scoredRecommendations);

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
    const sequential: any[] = [];
    let current = nodes[0];

    while (current) {
      sequential.push(current);
      // Check if this node connects to another in our list
      const nextNode = nodes.find((n) =>
        connections[current.id]?.some((conn: any) => conn.node === n.id),
      );
      if (!nextNode) break;
      current = nextNode;
    }

    return sequential.length > 1 ? sequential : [];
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
      // Check if node has error catch node attached
      const hasErrorHandler = connections[node.id]?.some(
        (conn: any) =>
          nodes.find((n) => n.id === conn.node)?.type === 'n8n-nodes-base.errorTrigger',
      );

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

    nodes.forEach((node) => {
      // Check for hardcoded values in parameters
      const parameters = node.parameters || {};
      Object.keys(parameters).forEach((key) => {
        const value = parameters[key];

        // Check for exposed API keys or tokens
        if (
          typeof value === 'string' &&
          (key.toLowerCase().includes('key') ||
            key.toLowerCase().includes('token') ||
            key.toLowerCase().includes('password') ||
            key.toLowerCase().includes('secret'))
        ) {
          if (value && value.length > 10) {
            recommendations.push({
              id: `security-hardcoded-${node.id}`,
              category: 'security',
              title: 'Hardcoded Credentials Detected',
              description: `Node "${node.name}" contains hardcoded credentials. Move to environment variables or use n8n credentials manager.`,
              affectedNodeIds: [node.id],
              priority: 10,
            });
          }
        }
      });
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

Return a JSON array with enriched recommendations. Include: impactScore, effortScore, whyThisHelps, estimatedSavings for each.`;

      const enrichedText = await this.aiOrchestrator.generateWithRAG(prompt, documentation);
      const enrichedList = JSON.parse(enrichedText);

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
  private calculateScores(recommendations: ScoredRecommendation[]) {
    const categories: RecommendationCategory[] = [
      'security',
      'performance',
      'cost',
      'error-handling',
      'efficiency',
    ];

    const scores: any = {};

    categories.forEach((cat) => {
      const catRecs = recommendations.filter((r) => r.category === cat);
      if (catRecs.length === 0) {
        scores[cat.replace('-', '')] = 10; // No issues = perfect score
      } else {
        const avgScore =
          catRecs.reduce((sum, r) => sum + (10 - r.impactScore), 0) / catRecs.length;
        scores[cat.replace('-', '')] = Math.max(0, Math.min(10, Math.round(avgScore)));
      }
    });

    // Overall = average of all categories
    const allScores = Object.values(scores) as number[];
    scores.overall = Math.round(
      allScores.reduce((a, b) => a + b, 0) / allScores.length,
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
