import { Injectable, Logger, NotFoundException } from '@nestjs/common';
import { Observable, Subject } from 'rxjs';
import { MessageEvent } from '@nestjs/common';
import { AnalysisService, AnalysisResponse } from '../analysis/analysis.service';
import { AICodeGenerationOrchestratorService } from '../codegen/services/ai-codegen-orchestrator.service';
import { SecurityAuditService } from '../security-audit/security-audit.service';
import { ContractStorageService } from '../contracts/services/contract-storage.service';

type StreamEvent = {
    type: 'progress' | 'complete' | 'error';
    step?: 'analysis' | 'generation' | 'compilation' | 'saving';
    message: string;
    iteration?: number;
    data?: any;
    timestamp: number;
};

@Injectable()
export class IntegrationService {
    private readonly logger = new Logger(IntegrationService.name);

    // In-memory job store for SSE streaming (jobId → { prompt, maxIterations, userId })
    private readonly pendingJobs = new Map<string, { prompt: string; maxIterations: number; userId?: string }>();

    constructor(
        private readonly analysisService: AnalysisService,
        private readonly codegenOrchestrator: AICodeGenerationOrchestratorService,
        private readonly securityAuditService: SecurityAuditService,
        private readonly contractStorage: ContractStorageService,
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
        userId?: string,
        preAnalysis?: AnalysisResponse,
    ): Promise<{
        analysis: AnalysisResponse;
        codeGeneration: any;
        securityAudit?: any;
        savedContractId?: string;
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
            // Phase 1: Use pre-analysis from frontend if provided, otherwise analyze
            let analysis: AnalysisResponse;
            if (preAnalysis && preAnalysis.detectedType) {
                analysis = preAnalysis;
                this.logger.log(`📊 Phase 1: Using pre-analysis (type="${analysis.detectedType}", confidence=${analysis.confidenceScore}) — skipped LLM call`);
            } else {
                this.logger.log('📊 Phase 1: Analyzing intent...');
                analysis = await this.analysisService.analyzeIntent({ prompt });
                this.logger.log(
                    `✅ Analysis complete: type="${analysis.detectedType}", confidence=${analysis.confidenceScore}`,
                );
            }

            // Phase 1.5: Enrich the prompt using analysis results
            const enrichedPrompt = this.buildEnrichedPrompt(prompt, analysis);
            this.logger.log(`📝 Enriched prompt: "${enrichedPrompt.substring(0, 120)}..."`);

            // Phase 2: Generate code via Direct Solidity (enriched prompt)
            this.logger.log('🔨 Phase 2: Generating smart contract (direct Solidity)...');
            const codeGenResult = await this.codegenOrchestrator.generateDirectSolidity({
                prompt: enrichedPrompt,
                maxIterations,
            });

            // Phase 3: Auto-save to MongoDB
            let savedContractId: string | undefined;
            if (codeGenResult.success) {
                try {
                    const saved = await this.contractStorage.saveGeneratedContract(
                        prompt,
                        codeGenResult,
                        userId,
                    );
                    savedContractId = (saved as any)._id?.toString();
                    this.logger.log(`💾 Contract auto-saved with ID: ${savedContractId}`);
                } catch (saveError) {
                    this.logger.warn(`⚠️ Auto-save failed (non-blocking): ${saveError.message}`);
                }
            }

            if (!codeGenResult.success) {
                return {
                    analysis,
                    codeGeneration: codeGenResult,
                    savedContractId,
                    success: false,
                    totalTime: Date.now() - startTime,
                    message: `Code generation failed after ${codeGenResult.totalIterations} iterations`,
                };
            }

            this.logger.log(
                `✅ Code generated in ${codeGenResult.totalIterations} iterations`,
            );

            const totalTime = Date.now() - startTime;
            this.logger.log(`🎉 Full pipeline completed in ${totalTime}ms`);

            return {
                analysis,
                codeGeneration: codeGenResult,
                savedContractId,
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
     * SSE Step 1 — Create a streaming job, returns a one-time jobId.
     * The client then connects to GET /stream/:jobId to receive events.
     */
    createStreamJob(prompt: string, maxIterations: number, userId?: string): string {
        const jobId = crypto.randomUUID();
        this.pendingJobs.set(jobId, { prompt, maxIterations, userId });
        // Auto-expire job after 5 minutes if never consumed
        setTimeout(() => this.pendingJobs.delete(jobId), 5 * 60 * 1000);
        this.logger.log(`🔑 Stream job created: ${jobId}`);
        return jobId;
    }

    /**
     * SSE Step 2 — Returns an Observable that streams generation events.
     * Emits: progress events → complete event (with full result).
     */
    getStreamObservable(jobId: string): Observable<MessageEvent> {
        const job = this.pendingJobs.get(jobId);
        if (!job) throw new NotFoundException(`Stream job "${jobId}" not found or expired`);

        // Consume job immediately (one-use token)
        this.pendingJobs.delete(jobId);

        const subject = new Subject<MessageEvent>();

        const emit = (event: StreamEvent) => {
            subject.next({ data: JSON.stringify(event) } as MessageEvent);
        };

        this.runGenerationWithStream(job.prompt, job.maxIterations, job.userId, emit)
            .then(() => subject.complete())
            .catch((err) => {
                emit({ type: 'error', message: err.message, timestamp: Date.now() });
                subject.complete();
            });

        return subject.asObservable();
    }

    /**
     * Core streaming pipeline: Analysis → Generation → Auto-save → emit events
     */
    private async runGenerationWithStream(
        prompt: string,
        maxIterations: number,
        userId: string | undefined,
        emit: (event: StreamEvent) => void,
    ): Promise<void> {
        const startTime = Date.now();

        try {
            // Phase 1: Analyze
            emit({ type: 'progress', step: 'analysis', message: '🔍 Analyzing intent...', timestamp: Date.now() });
            const analysis = await this.analysisService.analyzeIntent({ prompt });
            emit({
                type: 'progress', step: 'analysis',
                message: `✅ Intent detected: ${analysis.detectedType} (confidence: ${analysis.confidenceScore}%)`,
                data: { analysis },
                timestamp: Date.now(),
            });

            const enrichedPrompt = this.buildEnrichedPrompt(prompt, analysis);

            // Phase 2: Generate with live iteration progress
            emit({ type: 'progress', step: 'generation', message: '🧠 Starting code generation...', timestamp: Date.now() });
            const codeGenResult = await this.codegenOrchestrator.generateDirectSolidity(
                { prompt: enrichedPrompt, maxIterations },
                (event) => {
                    emit({
                        type: 'progress',
                        step: event.step === 'compilation' ? 'compilation' : 'generation',
                        message: event.message,
                        iteration: event.iteration,
                        timestamp: event.timestamp,
                    });
                },
            );

            // Phase 3: Auto-save
            let savedContractId: string | undefined;
            if (codeGenResult.success) {
                emit({ type: 'progress', step: 'saving', message: '💾 Saving contract to history...', timestamp: Date.now() });
                try {
                    const saved = await this.contractStorage.saveGeneratedContract(prompt, codeGenResult, userId);
                    savedContractId = (saved as any)._id?.toString();
                    emit({ type: 'progress', step: 'saving', message: `✅ Saved (ID: ${savedContractId})`, timestamp: Date.now() });
                } catch (saveError) {
                    this.logger.warn(`⚠️ Stream auto-save failed: ${saveError.message}`);
                }
            }

            // Final complete event
            emit({
                type: 'complete',
                message: codeGenResult.success ? '🎉 Contract generated successfully!' : '⚠️ Generation finished with errors',
                data: {
                    analysis,
                    codeGeneration: codeGenResult,
                    savedContractId,
                    success: codeGenResult.success,
                    totalTime: Date.now() - startTime,
                },
                timestamp: Date.now(),
            });
        } catch (error) {
            this.logger.error(`❌ Stream generation failed: ${error.message}`);
            emit({ type: 'error', message: `Pipeline error: ${error.message}`, timestamp: Date.now() });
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

