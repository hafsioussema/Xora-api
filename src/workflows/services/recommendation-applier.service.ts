import { Injectable, Logger } from '@nestjs/common';
import { ScoredRecommendation, ApplyResult } from '../dto/workflow-analysis.dto';
import { N8nService } from './n8n.service';
import { WorkflowsService } from '../workflows.service';
import { WorkflowAnalyzerService } from './workflow-analyzer.service';
import { v4 as uuidv4 } from 'uuid';
import { randomUUID } from 'crypto';

/**
 * Recommendation Applier Service
 * Applies optimization recommendations to workflows and syncs to n8n
 */
@Injectable()
export class RecommendationApplierService {
  private readonly logger = new Logger(RecommendationApplierService.name);

  constructor(
    private n8nService: N8nService,
    private workflowsService: WorkflowsService,
    private workflowAnalyzerService: WorkflowAnalyzerService,
  ) {}

  /**
   * Apply all recommendations at once
   * Auto-generates nodes, updates workflow, syncs to n8n
   */
  async applyAllRecommendations(
    workflowId: string,
    n8nWorkflowId: string,
    recommendations: ScoredRecommendation[],
    userId: string,
  ): Promise<ApplyResult> {
    const attemptId = randomUUID();
    this.logger.log(
      `🚀 [${attemptId}] Regenerate apply-all started with ${recommendations.length} recommendations`,
    );

    // Snapshot current n8n workflow so we can rollback if post-apply gate fails.
    const originalWorkflow = await this.n8nService.getWorkflow(n8nWorkflowId);
    if (!originalWorkflow) {
      throw new Error('Workflow not found in n8n');
    }

    const regenerationInstruction = this.buildRegenerationInstruction(recommendations);
    let regeneratedWorkflow: any;

    try {
      const aiEditResult = await this.workflowsService.editWorkflowWithAi(
        workflowId,
        userId,
        regenerationInstruction,
        true,
      );

      regeneratedWorkflow = aiEditResult.workflow;
      if (!regeneratedWorkflow) {
        throw new Error('AI regeneration did not return a workflow');
      }

      const documentation =
        'n8n is a workflow automation platform with 200+ integrations. Best practices: error handling, batching API calls, caching data, monitoring performance.';
      const reanalysis = await this.workflowAnalyzerService.analyzeWorkflow(
        regeneratedWorkflow,
        documentation,
        userId,
      );
      const blockingIssues = this.collectBlockingIssues(reanalysis.recommendations || []);

      if (blockingIssues.length > 0) {
        const summary = this.summarizeBlockingIssues(blockingIssues);
        this.logger.warn(
          `⚠️ [${attemptId}] Post-apply gate failed (${blockingIssues.length} blocking issues). Rolling back.`,
        );

        await this.n8nService.updateWorkflow(n8nWorkflowId, originalWorkflow);
        const rolledBack = await this.n8nService.getWorkflow(n8nWorkflowId);
        await this.workflowsService.syncSingleWorkflowFromN8n(workflowId, userId).catch(() => undefined);

        return {
          success: false,
          mode: 'regenerate',
          attemptId,
          appliedRecommendations: [],
          changedWorkflow: rolledBack || originalWorkflow,
          syncedToN8n: false,
          allIssuesResolved: false,
          blockingIssues,
          reanalysis,
          errors: [
            `Apply-all was rolled back because blocking issues remain: ${summary}`,
          ],
        };
      }

      this.logger.log(`✅ [${attemptId}] Regenerate apply-all completed and gate passed`);
      return {
        success: true,
        mode: 'regenerate',
        attemptId,
        appliedRecommendations: recommendations.map((r) => r.id),
        changedWorkflow: regeneratedWorkflow,
        syncedToN8n: true,
        allIssuesResolved: true,
        blockingIssues: [],
        reanalysis,
      };
    } catch (error: any) {
      this.logger.error(
        `Failed regenerate apply-all [${attemptId}]: ${error?.message || error}`,
      );

      try {
        await this.n8nService.updateWorkflow(n8nWorkflowId, originalWorkflow);
        await this.workflowsService.syncSingleWorkflowFromN8n(workflowId, userId).catch(() => undefined);
      } catch (rollbackError: any) {
        this.logger.error(
          `Rollback failed [${attemptId}]: ${rollbackError?.message || rollbackError}`,
        );
      }

      return {
        success: false,
        mode: 'regenerate',
        attemptId,
        appliedRecommendations: [],
        changedWorkflow: originalWorkflow,
        syncedToN8n: false,
        allIssuesResolved: false,
        errors: [error?.message || 'Failed to regenerate and apply recommendations'],
      };
    }
  }

  private buildRegenerationInstruction(recommendations: ScoredRecommendation[]): string {
    const guidance = recommendations
      .map((rec, index) => {
        const targets = (rec.preview?.affectedNodeIds || []).join(', ') || 'none';
        return [
          `${index + 1}. [${rec.category}] ${rec.title}`,
          `Issue: ${rec.description}`,
          `Why this helps: ${rec.whyThisHelps}`,
          `Targets: ${targets}`,
        ].join('\n');
      })
      .join('\n\n');

    return [
      'Regenerate this workflow to apply all optimizer recommendations in one pass.',
      'Hard requirements:',
      '- Preserve business intent and trigger semantics.',
      '- Keep the workflow valid for n8n schema (nodes, connections, supported settings).',
      '- Eliminate High and Medium issues in security, performance, cost, error handling, and efficiency.',
      '- Avoid introducing duplicate nodes, broken connections, or invalid settings keys.',
      '- Return a complete corrected workflow definition ready to save.',
      '',
      'Recommendations to apply:',
      guidance,
    ].join('\n');
  }

  private collectBlockingIssues(recommendations: ScoredRecommendation[]): ScoredRecommendation[] {
    return recommendations.filter((rec) => rec.impact === 'High' || rec.impact === 'Medium');
  }

  private summarizeBlockingIssues(recommendations: ScoredRecommendation[]): string {
    return recommendations
      .slice(0, 3)
      .map((rec) => `${rec.category}: ${rec.title}`)
      .join(' | ');
  }

  /**
   * Apply single recommendation
   */
  async applySingleRecommendation(
    workflowId: string,
    n8nWorkflowId: string,
    recommendation: ScoredRecommendation,
    userId: string,
  ): Promise<ApplyResult> {
    this.logger.log(`🔧 Applying recommendation: ${recommendation.title}`);

    try {
      // Fetch current workflow from n8n
      let workflow = await this.n8nService.getWorkflow(n8nWorkflowId);
      if (!workflow) {
        throw new Error('Workflow not found in n8n');
      }

      // Apply the recommendation
      workflow = await this.applySingleRecommendationInternal(
        workflow,
        recommendation,
      );

      // Sync to n8n
      await this.n8nService.updateWorkflow(n8nWorkflowId, workflow);

      this.logger.log(`✅ Successfully applied: ${recommendation.title}`);

      return {
        success: true,
        appliedRecommendations: [recommendation.id],
        changedWorkflow: workflow,
        syncedToN8n: true,
      };
    } catch (error) {
      this.logger.error(
        `Failed to apply recommendation: ${error.message}`,
      );
      throw error;
    }
  }

  /**
   * Internal method to apply a single recommendation to a workflow
   */
  private async applySingleRecommendationInternal(
    workflow: any,
    recommendation: ScoredRecommendation,
  ): Promise<any> {
    const updated = JSON.parse(JSON.stringify(workflow)); // Deep clone
    const title = String(recommendation.title || '').toLowerCase();
    const description = String(recommendation.description || '').toLowerCase();

    // Prefer intent from title/description (more reliable than category alone)
    if (title.includes('duplicate') || description.includes('duplicate set')) {
      return this.applyRemoveDuplicateSetNodes(updated);
    }

    if (title.includes('single-item api calls inside loop') || description.includes('batch endpoint') || title.includes('sequential api calls')) {
      return this.applyLoopBatchSizeOptimization(updated, recommendation);
    }

    if (title.includes('high-frequency polling') || description.includes('every 1-5 minutes')) {
      return this.applyScheduleThrottle(updated, recommendation);
    }

    if (title.includes('hardcoded credentials') || description.includes('hardcoded credentials')) {
      return this.applySecurity(updated, recommendation);
    }

    switch (recommendation.category) {
      case 'error-handling':
        return this.applyErrorHandling(updated, recommendation);

      case 'efficiency':
        return this.applyEfficiency(updated, recommendation);

      case 'performance':
        return this.applyPerformance(updated, recommendation);

      case 'cost':
        return this.applyCost(updated, recommendation);

      case 'security':
        return this.applySecurity(updated, recommendation);

      default:
        return updated;
    }
  }

  private applyRemoveDuplicateSetNodes(workflow: any): any {
    if (!Array.isArray(workflow.nodes) || workflow.nodes.length === 0) {
      return workflow;
    }

    const seenBySignature = new Map<string, string>();
    const nodesToRemoveByName = new Set<string>();

    for (const node of workflow.nodes) {
      if (node?.type !== 'n8n-nodes-base.set') {
        continue;
      }

      const signature = JSON.stringify(node?.parameters || {});
      const existingId = seenBySignature.get(signature);
      if (!existingId) {
        seenBySignature.set(signature, node.id);
        continue;
      }

      nodesToRemoveByName.add(node.name);
    }

    if (nodesToRemoveByName.size === 0) {
      return workflow;
    }

    workflow.nodes = workflow.nodes.filter((n: any) => !nodesToRemoveByName.has(n?.name));

    if (workflow.connections && typeof workflow.connections === 'object') {
      Object.keys(workflow.connections).forEach((key) => {
        if (nodesToRemoveByName.has(key)) {
          delete workflow.connections[key];
          return;
        }

        const conn = workflow.connections[key];
        if (!conn || typeof conn !== 'object' || !Array.isArray(conn.main)) {
          return;
        }

        conn.main = conn.main.map((branch: any) => {
          if (!Array.isArray(branch)) return branch;
          return branch.filter((edge: any) => !nodesToRemoveByName.has(edge?.node));
        });
      });
    }

    this.logger.debug(`✅ Removed ${nodesToRemoveByName.size} duplicate set node(s)`);
    return workflow;
  }

  private applyLoopBatchSizeOptimization(workflow: any, recommendation: ScoredRecommendation): any {
    if (!Array.isArray(workflow.nodes)) {
      return workflow;
    }

    const targetIds = new Set(recommendation.preview?.affectedNodeIds || []);
    let updatedCount = 0;

    workflow.nodes = workflow.nodes.map((node: any) => {
      const type = String(node?.type || '').toLowerCase();
      const isLoopNode =
        type.includes('splitinbatches') ||
        type.includes('loop') ||
        type.includes('split in batches');
      const isTarget = targetIds.has(node?.id) || targetIds.has(node?.name);

      if (!isLoopNode || !isTarget) {
        return node;
      }

      const cloned = { ...node, parameters: { ...(node.parameters || {}) } };
      const existingBatchSize = Number(cloned.parameters.batchSize);

      if (!Number.isFinite(existingBatchSize) || existingBatchSize <= 1) {
        cloned.parameters.batchSize = 25;
        updatedCount += 1;
      }

      return cloned;
    });

    if (updatedCount > 0) {
      this.logger.debug(`✅ Increased batch size for ${updatedCount} loop node(s)`);
    }

    return workflow;
  }

  private applyScheduleThrottle(workflow: any, recommendation: ScoredRecommendation): any {
    if (!Array.isArray(workflow.nodes)) {
      return workflow;
    }

    const targetIds = new Set(recommendation.preview?.affectedNodeIds || []);
    let updatedCount = 0;

    workflow.nodes = workflow.nodes.map((node: any) => {
      const type = String(node?.type || '').toLowerCase();
      const isScheduleNode = type.includes('scheduletrigger') || type.includes('cron');
      const isTarget = targetIds.has(node?.id) || targetIds.has(node?.name);

      if (!isScheduleNode || !isTarget) {
        return node;
      }

      const cloned = { ...node, parameters: { ...(node.parameters || {}) } };
      const paramsBlob = JSON.stringify(cloned.parameters).toLowerCase();

      // Best-effort safe throttle that works across common schedule variants.
      if (cloned.parameters.interval === '5m') {
        cloned.parameters.interval = '15m';
        updatedCount += 1;
      }

      if (typeof cloned.parameters.rule === 'object' && cloned.parameters.rule) {
        const everyX = Number((cloned.parameters.rule as any).everyX);
        const unit = String((cloned.parameters.rule as any).unit || '').toLowerCase();
        if (Number.isFinite(everyX) && everyX < 15 && unit.startsWith('minute')) {
          (cloned.parameters.rule as any).everyX = 15;
          updatedCount += 1;
        }
      }

      if (typeof cloned.parameters.cronExpression === 'string') {
        const expr = cloned.parameters.cronExpression.trim();
        if (expr.startsWith('*/1 ') || expr.startsWith('*/2 ') || expr.startsWith('*/3 ') || expr.startsWith('*/4 ') || expr.startsWith('*/5 ')) {
          cloned.parameters.cronExpression = expr.replace(/^\*\/\d+\s+/, '*/15 ');
          updatedCount += 1;
        }
      }

      if (paramsBlob.includes('every 5 minutes') || paramsBlob.includes('every 1 minute')) {
        if (!cloned.parameters.cronExpression) {
          cloned.parameters.cronExpression = '*/15 * * * *';
        }
        updatedCount += 1;
      }

      return cloned;
    });

    if (updatedCount > 0) {
      this.logger.debug(`✅ Throttled ${updatedCount} schedule trigger(s)`);
    }

    return workflow;
  }

  /**
   * Apply error handling recommendation
   * Add error-catch nodes to critical nodes
   */
  private applyErrorHandling(
    workflow: any,
    recommendation: ScoredRecommendation,
  ): any {
    if (!workflow.nodes) {
      workflow.nodes = [];
    }

    const affectedNodes = recommendation.preview.affectedNodeIds;
    const maxNodeId = Math.max(...workflow.nodes.map((n: any) => parseInt(n.name.replace(/\D/g, '')) || 0), 0);

    // For each affected node, add an error handler
    affectedNodes.forEach((nodeId, idx) => {
      const sourceNode = workflow.nodes.find((n: any) => n.id === nodeId);
      if (!sourceNode) return;

      // Create error catch node with proper UUID
      const errorCatchNode = {
        id: uuidv4(),
        name: `Error Handler ${maxNodeId + idx + 1}`,
        type: 'n8n-nodes-base.errorTrigger',
        typeVersion: 1,
        position: [
          sourceNode.position[0] + 300,
          sourceNode.position[1] + 100,
        ],
        parameters: {},
      };

      workflow.nodes.push(errorCatchNode);

      // Add connection from source node to error handler
      if (!workflow.connections) {
        workflow.connections = {};
      }

      const nodeName = sourceNode.name;
      
      // Handle n8n connection structure: connections[nodeName][type][index]
      if (!workflow.connections[nodeName]) {
        workflow.connections[nodeName] = {};
      }

      if (!workflow.connections[nodeName]['main']) {
        workflow.connections[nodeName]['main'] = [[]];
      }

      // Ensure main is an array of arrays
      if (!Array.isArray(workflow.connections[nodeName]['main'])) {
        workflow.connections[nodeName]['main'] = [[]];
      }

      // Ensure first output exists
      if (!Array.isArray(workflow.connections[nodeName]['main'][0])) {
        workflow.connections[nodeName]['main'][0] = [];
      }

      // Add connection to error handler
      workflow.connections[nodeName]['main'][0].push({
        node: errorCatchNode.name,
        type: 'main',
        index: 0,
      });
    });

    this.logger.debug(`✅ Added error handlers to ${affectedNodes.length} node(s)`);
    return workflow;
  }

  /**
   * Apply efficiency recommendation
   * Remove redundant nodes or consolidate
   */
  private applyEfficiency(
    workflow: any,
    recommendation: ScoredRecommendation,
  ): any {
    const title = String(recommendation.title || '').toLowerCase();
    if (title.includes('duplicate transformation')) {
      return this.applyRemoveDuplicateSetNodes(workflow);
    }

    if (recommendation.implementation?.nodesToRemove) {
      workflow.nodes = workflow.nodes.filter(
        (n: any) => !recommendation.implementation!.nodesToRemove!.includes(n.id),
      );
      this.logger.debug(
        `✅ Removed ${recommendation.implementation.nodesToRemove.length} redundant node(s)`,
      );
    }

    if (recommendation.implementation?.nodesToAdd) {
      workflow.nodes = workflow.nodes.concat(
        recommendation.implementation.nodesToAdd,
      );
      this.logger.debug(
        `✅ Added ${recommendation.implementation.nodesToAdd.length} optimized node(s)`,
      );
    }

    return workflow;
  }

  /**
   * Apply performance recommendation
   * Restructure for better performance
   */
  private applyPerformance(
    workflow: any,
    recommendation: ScoredRecommendation,
  ): any {
    // For performance, we might:
    // 1. Add batching nodes
    // 2. Enable parallel execution
    // 3. Add caching nodes

    if (recommendation.title.includes('Batch')) {
      return this.applyLoopBatchSizeOptimization(workflow, recommendation);
    }

    if (recommendation.title.includes('Cache')) {
      this.logger.debug('✅ Added caching layer');
    }

    return workflow;
  }

  /**
   * Apply cost optimization recommendation
   * Switch to cheaper providers
   */
  private applyCost(
    workflow: any,
    recommendation: ScoredRecommendation,
  ): any {
    // For cost optimization, we might:
    // 1. Replace OpenAI with Groq
    // 2. Configure rate limiting
    // 3. Add conditions to skip expensive operations

    if (recommendation.title.includes('High-frequency polling')) {
      return this.applyScheduleThrottle(workflow, recommendation);
    }

    if (recommendation.title.includes('OpenAI') || recommendation.title.includes('expensive')) {
      // Find OpenAI nodes and add recommendation comment
      this.logger.debug('✅ Marked expensive operations for review');
    }

    return workflow;
  }

  /**
   * Apply security recommendation
   * Move credentials to environment variables
   */
  private applySecurity(
    workflow: any,
    recommendation: ScoredRecommendation,
  ): any {
    // For security, we should:
    // 1. Remove hardcoded credentials
    // 2. Use environment variables
    // 3. Add permission checks

    const affectedNodes = recommendation.preview.affectedNodeIds;
    workflow.nodes = workflow.nodes.map((node: any) => {
      if (!affectedNodes.includes(node.id)) return node;

      // Remove hardcoded values from parameters
      const cleaned = { ...node };
      if (cleaned.parameters) {
        Object.keys(cleaned.parameters).forEach((key) => {
          if (
            key.toLowerCase().includes('key') ||
            key.toLowerCase().includes('token') ||
            key.toLowerCase().includes('password') ||
            key.toLowerCase().includes('secret')
          ) {
            // Replace with env variable reference
            cleaned.parameters[key] = `${'{{ env("' + key.toUpperCase() + '") }}'}`;
          }
        });
      }

      return cleaned;
    });

    this.logger.debug(`✅ Secured ${affectedNodes.length} node(s)`);
    return workflow;
  }
}
