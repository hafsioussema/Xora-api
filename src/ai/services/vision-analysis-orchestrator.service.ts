import { Injectable, Logger } from '@nestjs/common';
import { ConfigService } from '@nestjs/config';
import axios from 'axios';
import {
  WorkflowStructureAnalysis,
  DetectedWorkflowStep,
} from '../dto/screenshot-analysis.dto';
import { AIScreenshotOrchestratorService } from './ai-screenshot-orchestrator.service';

/**
 * VisionAnalysisOrchestratorService
 * 3-tier fallback strategy for image-to-workflow analysis:
 * Tier 1 (Primary): Gemini 2.5 Flash (premium, quota-limited)
 * Tier 2 (Free Fallback): Moondream 2B (self-hosted, unlimited)
 * Tier 3 (Degraded): Basic text extraction + defaults
 */
@Injectable()
export class VisionAnalysisOrchestratorService {
  private readonly logger = new Logger(VisionAnalysisOrchestratorService.name);
  private moondreamEndpoint: string;
  private moondreamEnabled: boolean;

  constructor(
    private configService: ConfigService,
    private screenshotService: AIScreenshotOrchestratorService,
  ) {
    this.moondreamEndpoint = this.configService.get<string>(
      'MOONDREAM_ENDPOINT',
      'http://localhost:8001',
    );
    this.moondreamEnabled = this.configService.get<boolean>(
      'MOONDREAM_ENABLED',
      true,
    );
  }

  /**
   * Main entry point: Analyze image with 3-tier fallback
   * Tier 1: Try Gemini (if available and has quota)
   * Tier 2: Fall back to Moondream Docker (free, always available)
   * Tier 3: Return degraded analysis (basic extraction)
   */
  async analyzeImageWithFallback(
    imageBase64: string,
    sourceType: 'screenshot' | 'sketch' = 'screenshot',
    userNotes?: string,
    mimeType = 'image/png',
  ): Promise<{
    analysis: WorkflowStructureAnalysis;
    tier: 'gemini' | 'moondream' | 'degraded';
    timestamp: number;
  }> {
    const startTime = Date.now();
    this.logger.log(
      `📸 Starting vision analysis for ${sourceType} (user_notes: ${userNotes ? 'yes' : 'no'})`,
    );

    // TIER 1: Try Gemini
    try {
      this.logger.debug('🔵 Tier 1: Attempting Gemini 2.5 Flash...');
      const analysis = await this.analyzeWithGemini(
        imageBase64,
        sourceType,
        userNotes,
        mimeType,
      );
      const duration = Date.now() - startTime;
      this.logger.log(
        `✅ [GEMINI] Analysis complete (${duration}ms, ${analysis.detectedSteps.length} steps)`,
      );
      return {
        analysis,
        tier: 'gemini',
        timestamp: Date.now(),
      };
    } catch (geminiError) {
      // Log full error details for debugging  
      this.logger.debug(
        `[GEMINI] Error caught. Type: ${typeof geminiError}, Keys: ${Object.keys(geminiError || {}).join(', ')}`,
      );
      this.logger.debug(
        `[GEMINI] Full error: ${JSON.stringify(geminiError, null, 2)}`,
      );

      // Detect quota/429 errors with multiple fallback checks
      const errorStr = `${geminiError?.message} ${geminiError?.toString?.() || ''}`.toLowerCase();
      const isQuotaError = 
        geminiError?.message?.includes('429') ||
        geminiError?.message?.includes('quota') ||
        geminiError?.message?.includes('Too Many Requests') ||
        geminiError?.status === 429 ||
        geminiError?.response?.status === 429 ||
        errorStr.includes('429') ||
        errorStr.includes('quota') ||
        errorStr.includes('too many requests');

      if (isQuotaError) {
        this.logger.warn(
          '⚠️ [GEMINI] Quota exhausted (429) - falling back to Moondream',
        );
      } else {
        this.logger.warn(
          `⚠️ [GEMINI] Error: ${geminiError?.message || geminiError?.toString?.() || 'Unknown'} - attempting fallback`,
        );
      }
    }

    // TIER 2: Try Moondream
    if (this.moondreamEnabled) {
      try {
        this.logger.debug('🟢 Tier 2: Attempting Moondream 2B Docker...');
        const analysis = await this.analyzeWithMoondream(
          imageBase64,
          sourceType,
          userNotes,
          mimeType,
        );
        const duration = Date.now() - startTime;
        this.logger.log(
          `✅ [MOONDREAM] Analysis complete (${duration}ms, ${analysis.detectedSteps.length} steps)`,
        );
        return {
          analysis,
          tier: 'moondream',
          timestamp: Date.now(),
        };
      } catch (moondreamError) {
        this.logger.warn(
          `⚠️ [MOONDREAM] Error: ${moondreamError.message} - falling back to degraded mode`,
        );
      }
    }

    // TIER 3: Degraded mode
    try {
      this.logger.debug('🟡 Tier 3: Using degraded analysis mode...');
      const analysis = this.analyzeWithBasicExtraction(
        imageBase64,
        sourceType,
        userNotes,
      );
      const duration = Date.now() - startTime;
      this.logger.log(
        `⚠️ [DEGRADED] Analysis complete (${duration}ms, ${analysis.detectedSteps.length} steps)`,
      );
      return {
        analysis,
        tier: 'degraded',
        timestamp: Date.now(),
      };
    } catch (degradedError) {
      this.logger.error(
        `🔴 [DEGRADED] All tiers failed: ${degradedError.message}`,
      );
      throw new Error(
        `Vision analysis failed across all tiers: ${degradedError.message}`,
      );
    }
  }

  /**
   * TIER 1: Gemini Vision Analysis
   * Premium quality but quota-limited
   */
  private async analyzeWithGemini(
    imageBase64: string,
    sourceType: 'screenshot' | 'sketch',
    userNotes?: string,
    mimeType = 'image/png',
  ): Promise<WorkflowStructureAnalysis> {
    // Delegates to the existing AIScreenshotOrchestratorService
    return await this.screenshotService.analyzeScreenshot(
      imageBase64,
      userNotes,
      sourceType,
      mimeType,
    );
  }

  /**
   * TIER 2: Moondream Vision Analysis
   * Free, self-hosted, unlimited requests
   */
  private async analyzeWithMoondream(
    imageBase64: string,
    sourceType: 'screenshot' | 'sketch',
    userNotes?: string,
    mimeType = 'image/png',
  ): Promise<WorkflowStructureAnalysis> {
    const timeout = 30000; // 30 seconds

    try {
      this.logger.debug(`📤 Sending to Moondream (${this.moondreamEndpoint})`);

      // Convert base64 to buffer for upload
      const buffer = Buffer.from(imageBase64, 'base64');

      // Create FormData for multipart upload
      const FormData = require('form-data');
      const form = new FormData();
      form.append('file', buffer, {
        filename: `${sourceType}.png`,
        contentType: mimeType,
      });

      // Call Moondream analyze-workflow endpoint with FormData
      const response = await axios.post(
        `${this.moondreamEndpoint}/analyze-workflow`,
        form,
        {
          headers: form.getHeaders(),
          timeout,
        },
      );

      this.logger.debug('📥 Received response from Moondream');

      // Map Moondream response to our WorkflowStructureAnalysis format
      return this.mapMoondreamResponse(
        response.data,
        sourceType,
        userNotes,
      );
    } catch (error) {
      const errorMsg =
        error.response?.status === 503
          ? 'Moondream model not loaded (still initializing?)'
          : error.message;

      this.logger.error(
        `Moondream request failed: ${errorMsg} (${error.code})`,
      );
      throw new Error(`Moondream analysis failed: ${errorMsg}`);
    }
  }

  /**
   * Map Moondream response format to WorkflowStructureAnalysis
   * Handles both real Moondream and mock server response formats
   */
  private mapMoondreamResponse(
    moondreamData: any,
    sourceType: 'screenshot' | 'sketch',
    userNotes?: string,
  ): WorkflowStructureAnalysis {
    try {
      const analysis = moondreamData.analysis || {};
      this.logger.debug(
        `Mapping Moondream response. Analysis keys: ${Object.keys(analysis).join(', ')}`,
      );

      // Handle mock server response format (with pre-structured steps array)
      if (Array.isArray(analysis.steps)) {
        this.logger.debug('Detected mock/structured response format (steps array)');
        const detectedSteps = analysis.steps.map((step: any, index: number) => ({
          id: `step_${index + 1}`,
          order: index + 1,
          description: step.description || 'Unknown step',
          suggestedNodeType: step.nodeType || 'generic',
          confidence: step.confidence || 'medium',
          detectedServices: step.services || [],
          ambiguities: [],
        }));

        return {
          detectedSteps,
          overallStructureConfidence: analysis.overallStructureConfidence || 'unclear',
          qualityIssues: [],
          rawDescription: `Workflow with ${detectedSteps.length} steps`,
          sourceType,
        };
      }

      // Handle real Moondream response format (with text fields)
      this.logger.debug('Detected text response format');
      const summary = analysis.summary || 'Workflow analysis by Moondream';
      const stepsText = analysis.workflow_steps || '';
      const connectionsText = analysis.connections || '';
      const servicesText = analysis.services || '';

      // Parse steps from text response
      const detectedSteps = this.parseStepsFromText(
        stepsText,
        connectionsText,
        servicesText,
      );

      return {
        detectedSteps,
        overallStructureConfidence: detectedSteps.length > 0 ? 'clear' : 'unclear',
        qualityIssues: [],
        rawDescription: summary,
        sourceType,
      };
    } catch (error) {
      this.logger.error(`Failed to map Moondream response: ${error.message}`);
      throw error;
    }
  }


  /**
   * Parse workflow steps from Moondream text response
   * Converts natural language description to structured steps
   */
  private parseStepsFromText(
    stepsText: string,
    connectionsText: string,
    servicesText: string,
  ): DetectedWorkflowStep[] {
    const steps: DetectedWorkflowStep[] = [];
    let stepOrder = 1;

    // Simple parsing: look for numbered steps or bullet points
    const stepLines = stepsText.split('\n').filter((line) => line.trim());

    for (const line of stepLines) {
      // Skip empty lines and non-step content
      if (!line.trim() || line.match(/^[A-Z][a-z]+:/)) {
        continue;
      }

      // Extract step description
      const description = line
        .replace(/^\d+[\.\)]\s*/, '') // Remove numbering
        .replace(/^[-•]\s*/, '') // Remove bullet points
        .trim();

      if (description.length < 5) {
        continue; // Skip very short lines
      }

      // Suggest node type based on keywords
      const suggestedNodeType = this.suggestNodeType(description);

      // Detect services mentioned
      const detectedServices = this.detectServices(description);

      steps.push({
        id: `step_${stepOrder}`,
        order: stepOrder,
        description,
        suggestedNodeType,
        confidence: 'low', // Moondream confidence is less precise than Gemini
        detectedServices,
        ambiguities: [],
      });

      stepOrder++;
    }

    // If no steps were parsed, create a minimal structure
    if (steps.length === 0) {
      steps.push({
        id: 'step_1',
        order: 1,
        description: stepsText || 'User input trigger',
        suggestedNodeType: 'webhook',
        confidence: 'low',
        detectedServices: this.detectServices(stepsText),
        ambiguities: ['Unable to parse clear workflow structure'],
      });
    }

    return steps;
  }

  /**
   * Suggest n8n node type based on step description
   */
  private suggestNodeType(description: string): string {
    const lower = description.toLowerCase();

    if (
      lower.includes('trigger') ||
      lower.includes('start') ||
      lower.includes('webhook') ||
      lower.includes('receive')
    ) {
      return 'webhook';
    }
    if (
      lower.includes('api') ||
      lower.includes('request') ||
      lower.includes('http') ||
      lower.includes('call')
    ) {
      return 'http';
    }
    if (
      lower.includes('email') ||
      lower.includes('mail') ||
      lower.includes('send')
    ) {
      return 'email';
    }
    if (
      lower.includes('message') ||
      lower.includes('slack') ||
      lower.includes('notify') ||
      lower.includes('chat')
    ) {
      return 'slack';
    }
    if (
      lower.includes('database') ||
      lower.includes('db') ||
      lower.includes('sql') ||
      lower.includes('query')
    ) {
      return 'db';
    }
    if (lower.includes('code') || lower.includes('script')) {
      return 'code';
    }
    if (
      lower.includes('condition') ||
      lower.includes('if') ||
      lower.includes('filter')
    ) {
      return 'conditional';
    }
    if (
      lower.includes('merge') ||
      lower.includes('combine') ||
      lower.includes('join')
    ) {
      return 'merge';
    }

    return 'generic'; // Default fallback
  }

  /**
   * Detect services/integrations mentioned in description
   */
  private detectServices(description: string): string[] {
    const services = new Set<string>();
    const lower = description.toLowerCase();

    const serviceKeywords: { [key: string]: string[] } = {
      Gmail: ['gmail', 'google mail', 'google email'],
      Slack: ['slack'],
      Salesforce: ['salesforce', 'sfdc'],
      HubSpot: ['hubspot'],
      Stripe: ['stripe'],
      PayPal: ['paypal'],
      Twilio: ['twilio', 'sms'],
      Discord: ['discord'],
      Telegram: ['telegram'],
      'Google Sheets': ['google sheets', 'sheets', 'spreadsheet'],
      PostgreSQL: ['postgresql', 'postgres', 'sql'],
      MongoDB: ['mongodb', 'mongo'],
      'REST API': ['api', 'rest', 'http'],
      Webhook: ['webhook'],
      n8n: ['n8n'],
      Make: ['make', 'integromat'],
      Zapier: ['zapier'],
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
   * TIER 3: Degraded Analysis Mode
   * Basic text extraction + sensible defaults
   * Used when both Gemini and Moondream fail
   */
  private analyzeWithBasicExtraction(
    imageBase64: string,
    sourceType: 'screenshot' | 'sketch',
    userNotes?: string,
  ): WorkflowStructureAnalysis {
    this.logger.warn('⚠️ Using degraded analysis mode (limited accuracy)');

    // Create minimal workflow structure
    const defaultStep: DetectedWorkflowStep = {
      id: 'step_1',
      order: 1,
      description:
        userNotes || 'User input / Manual trigger (image analysis failed)',
      suggestedNodeType: 'webhook',
      confidence: 'low',
      detectedServices: userNotes
        ? this.detectServices(userNotes)
        : ['Generic'],
      ambiguities: [
        'Unable to analyze image - using degraded mode',
        'Image analysis unavailable - recommend manual workflow creation',
      ],
    };

    return {
      detectedSteps: [defaultStep],
      overallStructureConfidence: 'corrupted',
      qualityIssues: [
        'Image analysis unavailable',
        'Using basic extraction mode',
      ],
      rawDescription:
        userNotes ||
        'Image analysis unavailable. Please describe your workflow.',
      sourceType,
    };
  }

  /**
   * Check Moondream health status
   */
  async checkMoondreamHealth(): Promise<{
    online: boolean;
    status?: string;
    model_loaded?: boolean;
    device?: string;
  }> {
    if (!this.moondreamEnabled) {
      return { online: false, status: 'Moondream disabled in config' };
    }

    try {
      const response = await axios.get(`${this.moondreamEndpoint}/health`, {
        timeout: 5000,
      });
      return {
        online: true,
        status: response.data.status,
        model_loaded: response.data.model_loaded,
        device: response.data.device,
      };
    } catch (error) {
      return {
        online: false,
        status: `Connection error: ${error.message}`,
      };
    }
  }
}
