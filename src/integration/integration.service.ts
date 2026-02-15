import { Injectable, Logger } from '@nestjs/common';
import { AnalysisService, AnalysisResponse } from '../analysis/analysis.service';
import { AICodeGenerationOrchestratorService } from '../codegen/services/ai-codegen-orchestrator.service';
import { SecurityAuditService } from '../security-audit/security-audit.service';

@Injectable()
export class IntegrationService {
    private readonly logger = new Logger(IntegrationService.name);

    constructor(
        private readonly analysisService: AnalysisService,
        private readonly codegenOrchestrator: AICodeGenerationOrchestratorService,
        private readonly securityAuditService: SecurityAuditService,
    ) { }

    /**
     * Full end-to-end pipeline: Analyze → Enrich Prompt → Generate (Direct Solidity) → Audit
     * 
     * The user's natural language prompt is first analyzed, then enriched
     * with structured technical details before being sent to Gemini.
     * This ensures even non-technical descriptions produce quality contracts.
     */
    async analyzeAndGenerate(
        prompt: string,
        maxIterations: number = 3,
    ): Promise<{
        analysis: AnalysisResponse;
        codeGeneration: any;
        securityAudit?: any;
        success: boolean;
        totalTime: number;
        message: string;
    }> {
        const startTime = Date.now();
        if (!prompt) {
            this.logger.error('❌ Request missing prompt');
            return {
                analysis: null,
                codeGeneration: null,
                success: false,
                totalTime: 0,
                message: 'Prompt is required',
            };
        }
        this.logger.log(`🚀 Starting full pipeline for: "${prompt.substring(0, 80)}..."`);

        try {
            // Phase 1: Analyze intent (LLM-driven, fully dynamic)
            this.logger.log('📊 Phase 1: Analyzing intent...');
            const analysis = await this.analysisService.analyzeIntent({ prompt });
            this.logger.log(
                `✅ Analysis complete: type="${analysis.detectedType}", confidence=${analysis.confidenceScore}`,
            );

            // Phase 1.5: Enrich the prompt using analysis results
            const enrichedPrompt = this.buildEnrichedPrompt(prompt, analysis);
            this.logger.log(`📝 Enriched prompt: "${enrichedPrompt.substring(0, 120)}..."`);

            // Phase 2: Generate code via Direct Solidity (enriched prompt)
            this.logger.log('🔨 Phase 2: Generating smart contract (direct Solidity)...');
            const codeGenResult = await this.codegenOrchestrator.generateDirectSolidity({
                prompt: enrichedPrompt,
                maxIterations,
            });

            if (!codeGenResult.success) {
                return {
                    analysis,
                    codeGeneration: codeGenResult,
                    success: false,
                    totalTime: Date.now() - startTime,
                    message: `Code generation failed after ${codeGenResult.totalIterations} iterations`,
                };
            }

            this.logger.log(
                `✅ Code generated in ${codeGenResult.totalIterations} iterations`,
            );

            // Security audit is NOT auto-triggered — user can launch it manually
            const totalTime = Date.now() - startTime;
            this.logger.log(`🎉 Full pipeline completed in ${totalTime}ms`);

            return {
                analysis,
                codeGeneration: codeGenResult,
                success: true,
                totalTime,
                message: `Smart contract generated successfully in ${totalTime}ms`,
            };
        } catch (error) {
            const totalTime = Date.now() - startTime;
            this.logger.error(`❌ Pipeline failed: ${error.message}`);
            return {
                analysis: null,
                codeGeneration: null,
                success: false,
                totalTime,
                message: `Pipeline error: ${error.message}`,
            };
        }
    }

    /**
     * Build an enriched, structured prompt from the user's raw input + analysis results.
     * Transforms vague natural language into a clear technical specification.
     * 
     * Example: "je veux un token" → "Generate an ERC20 token contract named GeneratedToken.
     *   Features: transfer, approve. Complexity: beginner. Keep it simple and well-documented."
     */
    private buildEnrichedPrompt(userPrompt: string, analysis: AnalysisResponse): string {
        const parts: string[] = [];

        // 1. Clear contract type and intent
        if (analysis.suggestedName) {
            parts.push(`Generate a ${analysis.detectedType} smart contract named "${analysis.suggestedName}".`);
        } else {
            parts.push(`Generate a ${analysis.detectedType} smart contract.`);
        }

        // 2. Structured summary from analysis
        if (analysis.summary) {
            parts.push(`Requirements: ${analysis.summary}`);
        }

        // 3. Explicit features list
        if (analysis.features && analysis.features.length > 0) {
            parts.push(`Required features: ${analysis.features.join(', ')}.`);
        }

        // 4. Concrete parameters (name, symbol, supply, etc.)
        if (analysis.parameters && Object.keys(analysis.parameters).length > 0) {
            const paramList = Object.entries(analysis.parameters)
                .map(([key, value]) => `${key}: ${value}`)
                .join(', ');
            parts.push(`Parameters: ${paramList}.`);
        }

        // 5. Risks to mitigate
        if (analysis.risks && analysis.risks.length > 0) {
            parts.push(`Security risks to mitigate: ${analysis.risks.join('; ')}.`);
        }

        // 6. Suggestions to incorporate
        if (analysis.suggestions && analysis.suggestions.length > 0) {
            parts.push(`Recommended improvements: ${analysis.suggestions.join('; ')}.`);
        }

        // 7. Complexity guidance
        if (analysis.complexity === 'beginner') {
            parts.push('Keep the contract simple, well-documented with clear comments. Avoid advanced patterns.');
        } else if (analysis.complexity === 'advanced') {
            parts.push('This is an advanced contract. Include robust access control, gas optimizations, and comprehensive event logging.');
        }

        // 8. Append original user prompt for any details the analysis might have missed
        parts.push(`\nOriginal user request: "${userPrompt}"`);

        return parts.join('\n');
    }

    /**
     * Validate whether a prompt can be processed before full generation.
     * No template matching — any prompt describing a contract is valid.
     */
    async validate(prompt: string): Promise<{
        analysis: AnalysisResponse;
        validation: {
            compatible: boolean;
            warnings: string[];
            recommendations: string[];
        };
        ready: boolean;
    }> {
        this.logger.log(`✓ Validating prompt: "${prompt.substring(0, 60)}..."`);

        const analysis = await this.analysisService.analyzeIntent({ prompt });
        const warnings: string[] = [];
        const recommendations: string[] = [];

        // Check confidence
        if (analysis.confidenceScore < 30) {
            warnings.push('Low confidence in intent analysis. Consider providing more details.');
        }

        // Check complexity
        if (analysis.complexity === 'advanced') {
            recommendations.push(
                'This appears to be a complex contract. Consider breaking it into smaller components.',
            );
        }

        return {
            analysis,
            validation: {
                compatible: warnings.length === 0,
                warnings,
                recommendations,
            },
            ready: analysis.confidenceScore >= 30,
        };
    }
}

