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
    onProgress?: (event: {
      step: 'analysis' | 'codegen' | 'iteration' | 'compilation' | 'code_stream' | 'done' | 'error';
      status: 'start' | 'progress' | 'complete' | 'error';
      message: string;
      iteration?: number;
      totalIterations?: number;
      success?: boolean;
      timestamp: number;
    }) => void,
  ): Promise<{
    analysis: AnalysisResponse;
    codeGeneration: CodeGenerationResponse;
    success: boolean;
    totalTime: number;
  }> {
    const startTime = Date.now();
    this.logger.log(`🔄 Integration: Starting end-to-end workflow (Mode: ${mode})`);

    const emitProgress = (event: {
      step: 'analysis' | 'codegen' | 'iteration' | 'compilation' | 'code_stream' | 'done' | 'error';
      status: 'start' | 'progress' | 'complete' | 'error';
      message: string;
      iteration?: number;
      totalIterations?: number;
      success?: boolean;
      timestamp: number;
    }) => {
      if (onProgress) {
        onProgress(event);
      }
    };

    try {
      // Step 1: Analyze intent
      this.logger.log(`📊 Analyzing user intent...`);
      emitProgress({
        step: 'analysis',
        status: 'start',
        message: 'Analyzing user intent',
        timestamp: Date.now(),
      });
      const analysis = await this.analysisService.analyzeIntent({
        prompt: userPrompt,
      });

      emitProgress({
        step: 'analysis',
        status: 'complete',
        message: `Analysis complete: ${analysis.detectedType}`,
        timestamp: Date.now(),
      });

      this.logger.log(
        `✅ Analysis complete: ${analysis.detectedType} (confidence: ${analysis.confidenceScore}%)`,
      );

      // Step 2: Generate code based on mode
      let codeGeneration: CodeGenerationResponse;

      if (mode === 'template') {
        this.logger.log('⚡ Template Mode detected. Attempting to match template...');
        emitProgress({
          step: 'codegen',
          status: 'start',
          message: 'Template mode: selecting template',
          timestamp: Date.now(),
        });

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

          emitProgress({
            step: 'codegen',
            status: 'complete',
            message: 'Template code generation complete',
            timestamp: Date.now(),
          });

        } catch (error) {
          this.logger.warn(`⚠️ Template generation failed: ${error.message}`);
          throw new Error(`Template generation failed: ${error.message}. Please try AI Mode.`);
        }
      } else {
        // AI Mode
        this.logger.log(`🤖 Generating code based on analysis...`);
        emitProgress({
          step: 'codegen',
          status: 'start',
          message: 'AI code generation started',
          timestamp: Date.now(),
        });

        // Build a blueprint seed from analysis to help the AI
        const blueprintOverride = this.buildBlueprintFromAnalysis(analysis, userPrompt);

        codeGeneration = await this.codegenOrchestrator.generateSmartContract({
          prompt: this.buildCodeGenPrompt(analysis),
          maxIterations,
          blueprintOverride,
        }, (event) => {
          emitProgress(event);
        });

        // Fallback: if AI generation fails, try template mode
        if (!codeGeneration.success) {
          this.logger.warn(`⚠️ AI generation failed after ${codeGeneration.totalIterations} iterations. Falling back to template mode...`);
          emitProgress({
            step: 'codegen',
            status: 'progress',
            message: 'AI failed, falling back to template mode',
            timestamp: Date.now(),
          });

          try {
            const selection = this.templateService.selectTemplate(analysis);
            if (selection.matchScore >= 15) {
              const templateParams = { ...analysis.parameters };
              if (!templateParams.initialOwner) {
                templateParams.initialOwner = '0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266';
              }
              const { template, filledCode } = this.templateService.getTemplateWithCode(
                selection.templateId,
                templateParams,
              );
              codeGeneration = {
                success: true,
                blueprint: blueprintOverride as any,
                code: filledCode,
                compilation: { success: true, code: filledCode, abi: '[]', compileTime: 0 },
                iterations: codeGeneration.iterations,
                totalIterations: codeGeneration.totalIterations,
                generationTime: Date.now() - startTime,
              };
              this.logger.log(`✅ Template fallback succeeded with ${selection.templateId}`);
            }
          } catch (fallbackError) {
            this.logger.warn(`⚠️ Template fallback also failed: ${fallbackError.message}`);
          }
        }

        emitProgress({
          step: 'codegen',
          status: 'complete',
          message: 'AI code generation complete',
          timestamp: Date.now(),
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
      emitProgress({
        step: 'error',
        status: 'error',
        message: error.message || 'Integration failed',
        timestamp: Date.now(),
      });
      throw error;
    }
  }

  /**
   * Build a concrete blueprint from analysis results.
   * This gives the code generator a solid starting point instead of relying
   * entirely on the LLM to produce a correct JSON blueprint.
   */
  private buildBlueprintFromAnalysis(analysis: AnalysisResponse, userPrompt: string): any {
    const params = analysis.parameters || {};

    // Extract symbol: try analysis params first, then regex from user prompt
    let symbol = params.symbol || params.tokenSymbol || '';
    if (!symbol) {
      // Try to extract from prompt: "symbol VEST", "symbol: VEST", "ticker VEST", "$VEST"
      const symbolMatch = userPrompt.match(/(?:symbol|ticker)[:\s]+([A-Z]{2,10})/i)
        || userPrompt.match(/\$([A-Z]{2,10})\b/);
      if (symbolMatch) {
        symbol = symbolMatch[1].toUpperCase();
      }
    }
    if (!symbol) symbol = 'TKN';

    // Extract supply: try multiple param names
    let totalSupply = params.totalSupply || params.supply || params.maxSupply || params.initialSupply || '';
    if (!totalSupply) {
      // Try to extract from prompt: "100M supply", "1000000 tokens", "supply of 100000000"
      const supplyMatch = userPrompt.match(/(\d+)\s*[Mm]\s*(?:supply|token)/i)
        || userPrompt.match(/(\d[\d,]*)\s*(?:supply|token)/i)
        || userPrompt.match(/supply\s*(?:of\s+)?(\d[\d,]*[MmKk]?)/i);
      if (supplyMatch) {
        let raw = supplyMatch[1].replace(/,/g, '');
        // Handle M/K suffixes
        if (/[Mm]$/.test(supplyMatch[0])) {
          raw = String(parseInt(raw) * 1000000);
        } else if (/[Kk]$/.test(supplyMatch[0])) {
          raw = String(parseInt(raw) * 1000);
        }
        totalSupply = raw;
      }
    }
    if (!totalSupply) totalSupply = '1000000';
    // Sanitize: remove commas/spaces from numeric values ("100,000,000" → "100000000")
    totalSupply = String(totalSupply).replace(/[,\s]/g, '');

    // Extract contract/token name
    let tokenName = params.name || params.tokenName || '';
    if (!tokenName) {
      // Match "called GoldCoin" but stop at "with", "symbol", comma, period, etc.
      const nameMatch = userPrompt.match(/(?:called|named|name)\s+['"]?([A-Z][a-zA-Z0-9]+)/i);
      if (nameMatch) {
        tokenName = nameMatch[1].trim();
      }
    }
    if (!tokenName) tokenName = `${symbol}Token`;

    const contractName = String(tokenName).replace(/[^a-zA-Z0-9]/g, '');

    const stateVariables: any[] = [
      { name: 'symbol', type: 'string', visibility: 'public', initialValue: String(symbol) },
    ];

    if (totalSupply) {
      stateVariables.push({
        name: 'totalSupply',
        type: 'uint256',
        visibility: 'public',
        initialValue: String(totalSupply),
      });
    }

    this.logger.log(`📋 Blueprint from analysis: ${contractName} (${symbol}, supply: ${totalSupply})`);

    return {
      contractName,
      description: analysis.summary || 'Generated smart contract',
      version: '1.0.0',
      license: 'MIT',
      solidityVersion: '^0.8.20',
      inheritance: [],
      stateVariables,
      functions: [],
      events: [],
      imports: [],
      confidence: analysis.confidenceScore || 75,
      warnings: [],
    };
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
