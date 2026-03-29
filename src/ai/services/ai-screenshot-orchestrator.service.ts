import { Injectable, Logger, BadRequestException } from '@nestjs/common';
import { ConfigService } from '@nestjs/config';
import { GoogleGenerativeAI } from '@google/generative-ai';
import { Groq } from 'groq-sdk';
import {
  WorkflowStructureAnalysis,
  QualityReport,
  StepCorrection,
  DetectedWorkflowStep,
} from '../dto/screenshot-analysis.dto';
import { AIWorkflowOrchestratorService } from './ai-workflow-orchestrator.service';

/**
 * AIScreenshotOrchestratorService
 * Single-agent vision-to-workflow generation:
 * - The model sees the image/sketch and directly returns n8n workflow JSON
 * - Uses RAG-enriched n8n syntax guidance from AIWorkflowOrchestratorService
 */
@Injectable()
export class AIScreenshotOrchestratorService {
  private readonly logger = new Logger(AIScreenshotOrchestratorService.name);
  private gemini: GoogleGenerativeAI;
  private groq: Groq;

  constructor(
    private configService: ConfigService,
    private aiWorkflowOrchestrator: AIWorkflowOrchestratorService,
  ) {
    const geminiKey = this.configService.get<string>('GOOGLE_GENERATIVE_AI_KEY');
    if (geminiKey) {
      this.gemini = new GoogleGenerativeAI(geminiKey);
    }

    const groqKey = this.configService.get<string>('GROQ_API_KEY');
    if (groqKey) {
      this.groq = new Groq({ apiKey: groqKey });
    }
  }

  /**
   * Backward-compatible analysis endpoint.
   * Kept for UI correction flow, but generation path now uses direct vision->workflow.
   */
  async analyzeScreenshot(
    imageBase64: string,
    userNotes?: string,
    sourceType: 'screenshot' | 'sketch' = 'screenshot',
    mimeType = 'image/png',
  ): Promise<WorkflowStructureAnalysis> {
    this.logger.log(`🔍 Analyzing ${sourceType} with vision AI...`);

    try {
      const systemPrompt = `You are an expert at analyzing workflow diagrams, process flowcharts, 
and automation screenshots from tools like Zapier, Make, n8n, etc.

Your task is to:
1. Identify each sequential step/node in the workflow
2. Describe what each step does
3. Suggest appropriate n8n node types
4. Detect any integrations/services (Gmail, Salesforce, API, Slack, etc.)
5. Identify ambiguous or unclear elements

Be precise and structured in your analysis.`;

      const userPrompt = `Analyze this workflow ${sourceType}${userNotes ? ` (User notes: ${userNotes})` : ''}.

Extract the workflow structure in JSON format with this schema:
{
  "steps": [
    {
      "order": 1,
      "description": "Clear description of what this step does",
      "suggestedNodeType": "webhook|http|email|code|db|filter|merge|conditional|execute|etc",
      "confidence": "high|medium|low",
      "detectedServices": ["Gmail", "Salesforce", etc],
      "ambiguities": ["unclear element 1", "unclear element 2"]
    }
  ],
  "overallConfidence": "clear|unclear|corrupted",
  "qualityIssues": ["Low resolution", "Partially obscured", etc],
  "rawDescription": "What you observe in the image"
}`;

      const analysis = await this.callGeminiWithVision(
        imageBase64,
        systemPrompt,
        userPrompt,
        mimeType,
      );

      const parsed = this.parseAnalysisResponse(analysis);

      this.logger.debug(
        `✅ Detected ${parsed.detectedSteps.length} workflow steps`,
      );
      return {
        ...parsed,
        sourceType,
      };
    } catch (error) {
      this.logger.error(`Failed to analyze ${sourceType}: ${error.message}`);
      throw error;
    }
  }

  /**
   * Backward-compatible generation from structured analysis.
   * New preferred path is generateWorkflowDirectFromImage().
   */
  async generateWorkflowFromAnalysis(
    analysis: WorkflowStructureAnalysis,
    corrections?: StepCorrection[],
  ): Promise<any> {
    this.logger.log('🛠️ Generating n8n workflow from analysis...');

    try {
      // Apply corrections if provided
      let workingAnalysis = JSON.parse(JSON.stringify(analysis)); // Deep clone
      if (corrections && corrections.length > 0) {
        workingAnalysis = this.applyCorrections(workingAnalysis, corrections);
        this.logger.debug(`📝 Applied ${corrections.length} user corrections`);
      }

      const systemPrompt = `You are an expert n8n workflow designer.
Your task is to create a complete, valid n8n workflow JSON based on provided workflow structure analysis.

Guidelines:
1. Create realistic, functional workflows
2. Use sensible default parameters
3. Apply smart defaults for ambiguous elements:
   - Email provider default: Gmail (if not specified)
   - CRM default: Salesforce (if not specified)
   - API default: Generic HTTP Request
   - Database: PostgreSQL (if not specified)
4. Connect nodes sequentially based on detected order
5. Ensure proper n8n connection structure
6. Add error handlers where appropriate
7. Return ONLY valid n8n workflow JSON`;

      const userPrompt = `Generate an n8n workflow based on this structure:

Detected Steps:
${workingAnalysis.detectedSteps
  .map(
    (step: DetectedWorkflowStep, idx: number) => `
${idx + 1}. ${step.description}
   - Node Type: ${step.suggestedNodeType}
   - Services: ${step.detectedServices?.join(', ') || 'Generic'}
   - Ambiguities: ${step.ambiguities?.length ? step.ambiguities.join('; ') : 'None'}
`,
  )
  .join('\n')}

User Notes: ${workingAnalysis.rawDescription}

Generate a complete n8n workflow JSON with:
- Proper node IDs and names
- Sequential connections
- Default parameters for each node type
- Ready to deploy

Return ONLY the valid JSON workflow.`;

      const workflowJson = await this.callGemini(systemPrompt, userPrompt);

      // Validate and sanitize the workflow
      const sanitized = this.sanitizeWorkflow(workflowJson);
      this.logger.debug(`✅ Generated workflow with ${sanitized.nodes?.length || 0} nodes`);

      return sanitized;
    } catch (error) {
      this.logger.error(`Failed to generate workflow: ${error.message}`);
      throw error;
    }
  }

  /**
   * Single-agent generation: model sees image/sketch and outputs n8n JSON directly.
   * Uses RAG context for valid n8n syntax and node configuration guidance.
   */
  async generateWorkflowDirectFromImage(
    imageBase64: string,
    userNotes?: string,
    sourceType: 'screenshot' | 'sketch' = 'screenshot',
    mimeType = 'image/png',
  ): Promise<{ workflow: any; analysis: WorkflowStructureAnalysis }> {
    this.logger.log(`🧠 Generating workflow directly from ${sourceType} with single-agent vision...`);

    if (!this.gemini) {
      throw new Error('Gemini API not configured');
    }

    const ragQuery = `Generate n8n workflow JSON from ${sourceType} image. ${userNotes || ''}`.trim();
    const ragContext = await this.aiWorkflowOrchestrator.buildCreationPromptWithRAG(
      ragQuery,
      {
        topK: 5,
      },
    );

    const systemPrompt = `${ragContext.systemPrompt}

You are in VISION MODE.
You receive an image/sketch and optional user notes.
You MUST infer the intended workflow and return valid n8n workflow JSON.

Critical behavior rules:
1. Do NOT create one node per sentence/step from intermediate reasoning.
2. Build a coherent executable n8n workflow with practical nodes only.
3. If sketch is unclear, generate the closest plausible workflow and note ambiguity in explanation.
4. Keep workflow valid for n8n editor import (proper nodes + connections + settings).
5. Return strict JSON object with keys: "workflow" and "explanation" only.`;

    const userPrompt = `Source type: ${sourceType}
User notes: ${userNotes || 'None'}

Analyze the attached image and generate the workflow directly.`;

    const text = await this.callGeminiWithVision(
      imageBase64,
      systemPrompt,
      userPrompt,
      mimeType,
    );

    const parsed = this.parseVisionWorkflowResponse(text);
    const sanitized = this.sanitizeWorkflow(parsed.workflow);
    const analysis = this.deriveAnalysisFromWorkflow(
      sanitized,
      sourceType,
      parsed.explanation,
    );

    return {
      workflow: sanitized,
      analysis,
    };
  }

  /**
   * Validate image quality and return quality report
   */
  validateImageQuality(imageBase64: string): QualityReport {
    this.logger.debug('📊 Validating image quality...');

    try {
      // Simple heuristic-based quality check
      const sizeInMB = (imageBase64.length * 0.75) / 1024 / 1024;

      let quality: 'good' | 'fair' | 'poor' = 'good';
      const warnings: string[] = [];

      // Check file size
      if (sizeInMB > 50) {
        throw new BadRequestException(
          `Image too large: ${sizeInMB.toFixed(1)}MB (max 50MB)`,
        );
      }

      if (sizeInMB > 20) {
        warnings.push(`Large file size (${sizeInMB.toFixed(1)}MB) may slow processing`);
      }

      // Check if image appears to be low resolution
      // (Base64 encoded JPEG/PNG roughly: 1MB = 1MP for standard photos)
      if (sizeInMB < 0.5) {
        quality = 'fair';
        warnings.push('Image resolution is low - accuracy may be affected');
      }

      if (sizeInMB < 0.2) {
        quality = 'poor';
        warnings.push('Image resolution is too low - AI may misinterpret');
      }

      const estimatedUsability = quality === 'good' ? 95 : quality === 'fair' ? 70 : 40;

      return {
        quality,
        warnings: warnings.length > 0 ? warnings : undefined,
        estimatedUsability,
      };
    } catch (error) {
      this.logger.error(`Quality validation failed: ${error.message}`);
      throw error;
    }
  }

  /**
   * Private: Call Gemini with vision capability
   */
  private async callGeminiWithVision(
    imageBase64: string,
    systemPrompt: string,
    userPrompt: string,
    mimeType = 'image/png',
  ): Promise<string> {
    if (!this.gemini) {
      throw new Error('Gemini API not configured');
    }

    try {
      this.logger.debug('📸 Calling Gemini Vision API...');

      const model = this.gemini.getGenerativeModel({ model: 'gemini-2.5-flash' });
      const result = await model.generateContent([
        {
          text: systemPrompt + '\n\n' + userPrompt,
        },
        {
          inlineData: {
            mimeType,
            data: imageBase64,
          },
        },
      ]);

      const response = result.response;
      const text = response.text();

      this.logger.debug('✅ Gemini Vision response received');
      return text;
    } catch (error) {
      this.logger.warn(
        `Gemini Vision failed: ${error.message}, attempting fallback...`,
      );
      // Note: We could fallback to Groq if available, but Groq doesn't have vision yet
      throw error;
    }
  }

  private parseVisionWorkflowResponse(response: string): {
    workflow: any;
    explanation: string;
  } {
    try {
      const cleaned = response.replace(/```json\n?|```/g, '').trim();
      const parsed = JSON.parse(cleaned);

      if (parsed?.workflow && parsed.workflow.nodes && parsed.workflow.connections !== undefined) {
        return {
          workflow: parsed.workflow,
          explanation: parsed.explanation || 'Workflow generated from image/sketch.',
        };
      }

      if (parsed?.nodes && parsed.connections !== undefined) {
        return {
          workflow: parsed,
          explanation: 'Workflow generated from image/sketch.',
        };
      }

      throw new Error('Vision response does not contain a valid workflow object');
    } catch (error) {
      this.logger.error(`Failed to parse direct vision workflow response: ${error.message}`);
      throw new BadRequestException('Invalid direct vision workflow response format');
    }
  }

  private deriveAnalysisFromWorkflow(
    workflow: any,
    sourceType: 'screenshot' | 'sketch',
    explanation: string,
  ): WorkflowStructureAnalysis {
    const detectedSteps: DetectedWorkflowStep[] = (workflow.nodes || []).map(
      (node: any, index: number) => ({
        id: node.id || `step_${index + 1}`,
        order: index + 1,
        description: node.name || node.type || `Step ${index + 1}`,
        suggestedNodeType: node.type || 'n8n-nodes-base.noOp',
        confidence: sourceType === 'sketch' ? 'medium' : 'high',
        detectedServices: this.detectServices(`${node.name || ''} ${node.type || ''}`),
        ambiguities: [],
      }),
    );

    return {
      detectedSteps,
      overallStructureConfidence:
        sourceType === 'sketch' && detectedSteps.length <= 2 ? 'unclear' : 'clear',
      qualityIssues: [],
      sourceType,
      rawDescription: explanation || 'Generated directly from image/sketch.',
    };
  }

  private detectServices(description: string): string[] {
    const services = new Set<string>();
    const lower = (description || '').toLowerCase();

    const serviceKeywords: { [key: string]: string[] } = {
      Gmail: ['gmail', 'google mail', 'email'],
      Slack: ['slack'],
      Salesforce: ['salesforce'],
      HubSpot: ['hubspot'],
      Stripe: ['stripe'],
      Twilio: ['twilio', 'sms', 'whatsapp'],
      Discord: ['discord'],
      Telegram: ['telegram'],
      'Google Sheets': ['google sheets', 'sheets', 'spreadsheet'],
      PostgreSQL: ['postgresql', 'postgres', 'sql'],
      MongoDB: ['mongodb', 'mongo'],
      Webhook: ['webhook'],
      'REST API': ['api', 'http'],
    };

    for (const [service, keywords] of Object.entries(serviceKeywords)) {
      for (const keyword of keywords) {
        if (lower.includes(keyword)) {
          services.add(service);
          break;
        }
      }
    }

    return Array.from(services);
  }

  /**
   * Private: Call Gemini for text generation
   */
  private async callGemini(
    systemPrompt: string,
    userPrompt: string,
  ): Promise<any> {
    try {
      this.logger.debug('🧠 Calling Gemini for workflow generation...');

      const model = this.gemini.getGenerativeModel({ model: 'gemini-2.5-flash' });
      const result = await model.generateContent([
        {
          text: systemPrompt + '\n\n' + userPrompt,
        },
      ]);

      const response = result.response;
      const text = response.text();

      // Extract JSON from response
      const jsonMatch = text.match(/\{[\s\S]*\}/);
      if (!jsonMatch) {
        throw new Error('No valid JSON in response');
      }

      return JSON.parse(jsonMatch[0]);
    } catch (error) {
      this.logger.error(`Gemini generation failed: ${error.message}`);
      throw error;
    }
  }

  /**
   * Private: Parse vision analysis response
   */
  private parseAnalysisResponse(response: string): Omit<WorkflowStructureAnalysis, 'sourceType'> {
    try {
      // Extract JSON from response
      const jsonMatch = response.match(/\{[\s\S]*\}/);
      if (!jsonMatch) {
        throw new Error('No valid JSON in response');
      }

      const parsed = JSON.parse(jsonMatch[0]);

      return {
        detectedSteps: (parsed.steps || []).map((step: any, idx: number) => ({
          id: `step-${idx + 1}`,
          order: step.order || idx + 1,
          description: step.description,
          suggestedNodeType: step.suggestedNodeType,
          confidence: step.confidence || 'medium',
          detectedServices: step.detectedServices,
          ambiguities: step.ambiguities,
        })),
        overallStructureConfidence: parsed.overallConfidence || 'unclear',
        qualityIssues: parsed.qualityIssues,
        rawDescription: parsed.rawDescription || '',
      };
    } catch (error) {
      this.logger.error(`Failed to parse analysis response: ${error.message}`);
      throw new BadRequestException('Invalid analysis response format');
    }
  }

  /**
   * Private: Apply user corrections to analysis
   */
  private applyCorrections(
    analysis: WorkflowStructureAnalysis,
    corrections: StepCorrection[],
  ): WorkflowStructureAnalysis {
    const corrected = JSON.parse(JSON.stringify(analysis));

    corrections.forEach((correction) => {
      const step = corrected.detectedSteps.find(
        (s: DetectedWorkflowStep) => s.id === correction.stepId,
      );

      if (step) {
        if (correction.correctedDescription) {
          step.description = correction.correctedDescription;
          step.ambiguities = []; // Clear ambiguities if corrected
        }

        if (correction.selectedService) {
          step.detectedServices = [correction.selectedService];
        }
      }
    });

    return corrected;
  }

  /**
   * Private: Sanitize and validate workflow JSON
   */
  private sanitizeWorkflow(workflow: any): any {
    if (!workflow || !workflow.nodes) {
      return {
        name: 'Generated Workflow',
        nodes: [],
        connections: {},
      };
    }

    // Deep clone to remove any circular references or non-serializable objects
    const deepClone = (obj: any): any => {
      if (obj === null || typeof obj !== 'object') {
        return obj;
      }
      
      if (Array.isArray(obj)) {
        return obj.map(item => deepClone(item));
      }

      if (obj instanceof Date) {
        return obj.toISOString();
      }

      if (obj instanceof Map || obj instanceof Set) {
        return Array.from(obj);
      }

      // Plain object - recursively clone
      const cloned: any = {};
      for (const key in obj) {
        if (Object.prototype.hasOwnProperty.call(obj, key)) {
          const value = obj[key];
          // Skip functions and undefined values
          if (typeof value === 'function' || value === undefined) {
            continue;
          }
          cloned[key] = deepClone(value);
        }
      }
      return cloned;
    };

    // Ensure all nodes have required fields
    const nodes = (workflow.nodes || []).map((node: any) => {
      const cleanNode: any = {
        id: node.id || `node-${Math.random().toString(36).substr(2, 9)}`,
        name: node.name || 'Unnamed Node',
        type: node.type || 'n8n-nodes-base.noOp',
        typeVersion: node.typeVersion || 1,
        position: node.position || [0, 0],
        parameters: deepClone(node.parameters || {}),
      };

      if (node.credentials) {
        cleanNode.credentials = deepClone(node.credentials);
      }

      if (node.webhookId) {
        cleanNode.webhookId = node.webhookId;
      }

      return cleanNode;
    });

    // Validate connections - deep clone to remove any circular refs
    const connections = deepClone(workflow.connections || {});

    return {
      name: workflow.name || 'Generated Workflow',
      nodes,
      connections,
      settings: deepClone(workflow.settings || {}),
    };
  }
}
