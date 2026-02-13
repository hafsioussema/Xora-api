import { Injectable, Logger } from '@nestjs/common';
import { ConfigService } from '@nestjs/config';
import { AnalysisService, AnalysisResponse } from '../analysis/analysis.service';
import { AICodeGenerationOrchestratorService } from '../codegen/services/ai-codegen-orchestrator.service';
import { CodeGenerationResponse } from '../codegen/interfaces/blueprint.interface';

/**
 * Integration Service: Phase 1 (Analysis) → Phase 3 (Code Generation)
 * Orchestrates the complete flow from user intent to compiled smart contract
 */
import { TemplateService } from '../templates/template.service';

@Injectable()
export class IntegrationService {
  private readonly logger = new Logger(IntegrationService.name);

  constructor(
    private analysisService: AnalysisService,
    private codegenOrchestrator: AICodeGenerationOrchestratorService,
    private configService: ConfigService,
    private templateService: TemplateService,
  ) { }

  /**
   * Complete end-to-end workflow: Analyze → Generate → Compile
   */
  async generateFromUserIntent(
    userPrompt: string,
    maxIterations: number = 3,
    mode: 'ai' | 'template' = 'ai',
  ): Promise<{
    analysis: AnalysisResponse;
    codeGeneration: CodeGenerationResponse;
    success: boolean;
    totalTime: number;
  }> {
    const startTime = Date.now();
    this.logger.log(`🔄 Integration: Starting end-to-end workflow (Mode: ${mode})`);

    try {
      // Step 1: Analyze intent
      this.logger.log(`📊 Analyzing user intent...`);
      const analysis = await this.analysisService.analyzeIntent({
        prompt: userPrompt,
      });

      this.logger.log(
        `✅ Analysis complete: ${analysis.detectedType} (confidence: ${analysis.confidenceScore}%)`,
      );

      // Step 2: Generate code based on mode
      let codeGeneration: CodeGenerationResponse;

      if (mode === 'template') {
        this.logger.log('⚡ Template Mode detected. Attempting to match template...');

        try {
          // 1. Select best template
          const selection = this.templateService.selectTemplate(analysis);

          if (selection.matchScore < 20) {
            throw new Error(`No suitable template found (Best match: ${selection.matchScore}%)`);
          }

          // 2. Map analysis parameters to template parameters
          // Simple mapping: use parameters directly from analysis
          // In a real scenario, we might need more complex mapping or a dedicated LLM step
          const templateParams = { ...analysis.parameters };

          // Ensure required params like 'initialOwner' are present if not in analysis
          if (!templateParams.initialOwner) {
            // Default to a placeholder if not provided, or extract from prompt if possible
            templateParams.initialOwner = '0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266'; // Hardhat default account 0
          }

          // 3. Fill template
          const { template, filledCode } = this.templateService.getTemplateWithCode(
            selection.templateId,
            templateParams
          );

          // 4. Compile (SKIPPED for templates to match 'contract' project behavior)
          // The 'contract' project does not compile templates on the backend.
          // We return the filled code directly.
          this.logger.log(`⚡ Template mode: Skipping backend compilation (returning filled code)`);

          const mockCompilationResult = {
            success: true,
            code: filledCode,
            abi: '[]', // Placeholder
            compileTime: 0,
          };

          codeGeneration = {
            success: true,
            blueprint: {
              contractName: template.name.replace(/\s+/g, ''),
              description: template.description,
              version: "1.0.0",
              author: "PromptChain Template",
              license: "MIT",
              solidityVersion: template.version,
              inheritance: template.tags,
              stateVariables: [],
              functions: [],
              events: [],
              modifiers: [],
              imports: template.imports,
              confidence: 100
            },
            code: filledCode,
            compilation: mockCompilationResult,
            iterations: [],
            totalIterations: 0,
            generationTime: Date.now() - startTime
          };

        } catch (error) {
          this.logger.warn(`⚠️ Template generation failed: ${error.message}`);
          throw new Error(`Template generation failed: ${error.message}. Please try AI Mode.`);
        }
      } else {
        // AI Mode
        this.logger.log(`🤖 Generating code based on analysis...`);
        codeGeneration = await this.codegenOrchestrator.generateSmartContract({
          prompt: this.buildCodeGenPrompt(analysis),
          maxIterations,
        });
      }

      this.logger.log(
        `✅ Code generation complete`,
      );

      const totalTime = Date.now() - startTime;

      return {
        analysis,
        codeGeneration,
        success: codeGeneration.success,
        totalTime,
      };
    } catch (error) {
      this.logger.error(`❌ Integration workflow failed: ${error.message}`);
      throw error;
    }
  }

  /**
   * Build optimized prompt for code generation based on analysis results
   */
  private buildCodeGenPrompt(analysis: AnalysisResponse): string {
    const parts = [analysis.summary];

    // Add detected features
    if (analysis.features && analysis.features.length > 0) {
      parts.push(`\nRequired features: ${analysis.features.join(', ')}`);
    }

    // Add parameters as context
    if (analysis.parameters && Object.keys(analysis.parameters).length > 0) {
      parts.push('\nParameters:');
      Object.entries(analysis.parameters).forEach(([key, value]) => {
        parts.push(`  - ${key}: ${value}`);
      });
    }

    // Add security considerations
    if (analysis.risks && analysis.risks.length > 0) {
      parts.push(`\nSecurity considerations: ${analysis.risks.join(', ')}`);
    }

    // Confidence-based optimization
    if (analysis.confidenceScore >= 80) {
      parts.push(
        '\nHigh confidence: Generate production-ready code with comprehensive tests.',
      );
    } else if (analysis.confidenceScore >= 60) {
      parts.push(
        '\nMedium confidence: Generate code but include TODO comments for manual review.',
      );
    } else {
      parts.push(
        '\nLow confidence: Generate basic structure, may need significant customization.',
      );
    }

    return parts.join('\n');
  }

  /**
   * Check compatibility between analysis and code generation
   */
  async validateIntegration(analysis: AnalysisResponse): Promise<{
    compatible: boolean;
    warnings: string[];
    recommendations: string[];
  }> {
    const warnings: string[] = [];
    const recommendations: string[] = [];

    // Check confidence score
    if (analysis.confidenceScore < 50) {
      warnings.push('Low analysis confidence - may need manual verification');
      recommendations.push('Review analysis results before generation');
    }

    // Check for complex features
    if (analysis.features && analysis.features.length > 5) {
      recommendations.push(
        'Contract has many features - may require multiple iterations',
      );
    }

    // Check for security risks
    if (analysis.risks && analysis.risks.length > 0) {
      recommendations.push('Address identified security risks in code generation');
    }

    return {
      compatible: analysis.confidenceScore >= 50,
      warnings,
      recommendations,
    };
  }
}
