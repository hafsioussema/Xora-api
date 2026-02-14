import { Injectable, Logger } from '@nestjs/common';
import {
  CodeGenerationRequest,
  CodeGenerationResponse,
  CodeGenerationIteration,
  ContractBlueprint,
  CompilationError,
} from '../interfaces/blueprint.interface';
import { BlueprintGeneratorService } from './blueprint-generator.service';
import { SolidityCodeGeneratorService } from './solidity-generator.service';
import { HardhatCompilerService } from './hardhat-compiler.service';

@Injectable()
export class AICodeGenerationOrchestratorService {
  private readonly logger = new Logger(AICodeGenerationOrchestratorService.name);

  constructor(
    private blueprintGenerator: BlueprintGeneratorService,
    private solidityGenerator: SolidityCodeGeneratorService,
    private hardhatCompiler: HardhatCompilerService,
  ) { }

  /**
   * Main orchestration: LLM → Blueprint → Code → Compile → Feedback Loop
   */
  async generateSmartContract(
    request: CodeGenerationRequest,
    onProgress?: (event: {
      step: 'iteration' | 'compilation';
      status: 'start' | 'progress' | 'complete' | 'error';
      message: string;
      iteration?: number;
      totalIterations?: number;
      success?: boolean;
      timestamp: number;
    }) => void,
  ): Promise<CodeGenerationResponse> {
    const startTime = Date.now();
    const maxIterations = request.maxIterations || 3;
    const iterations: CodeGenerationIteration[] = [];

    this.logger.log(
      `🚀 Starting AI Code Generation (max ${maxIterations} iterations)`,
    );
    this.logger.log(`📝 Prompt: "${request.prompt.substring(0, 60)}..."`);

    let blueprint: ContractBlueprint;
    let finalResponse: CodeGenerationResponse;

    const emitProgress = (event: {
      step: 'iteration' | 'compilation';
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
      // Step 1: Generate initial blueprint
      blueprint = request.blueprintOverride
        ? { ...request.blueprintOverride as ContractBlueprint }
        : await this.blueprintGenerator.generateBlueprint(request.prompt);

      this.logger.log(`✅ Initial blueprint: ${blueprint.contractName}`);

      // Step 2: Compile loop
      let success = false;
      let lastError: CompilationError[] = [];

      for (let i = 1; i <= maxIterations; i++) {
        this.logger.log(`\n━━━ Iteration ${i}/${maxIterations} ━━━`);

        emitProgress({
          step: 'iteration',
          status: 'start',
          message: `Iteration ${i} started`,
          iteration: i,
          totalIterations: maxIterations,
          timestamp: Date.now(),
        });

        // Generate Solidity code from blueprint
        const code = this.solidityGenerator.generateCode(blueprint);
        this.logger.log(`✅ Generated Solidity code (${code.length} chars)`);

        // Compile with Hardhat
        const compilation = await this.hardhatCompiler.compileCode(
          code,
          blueprint.contractName,
        );

        this.logger.log(
          compilation.success
            ? `✅ Compilation successful`
            : `❌ Compilation failed`,
        );

        emitProgress({
          step: 'compilation',
          status: 'complete',
          message: compilation.success
            ? `Compilation successful (iteration ${i})`
            : `Compilation failed (iteration ${i})`,
          iteration: i,
          totalIterations: maxIterations,
          success: compilation.success,
          timestamp: Date.now(),
        });

        // Record iteration
        const iteration: CodeGenerationIteration = {
          iteration: i,
          blueprint,
          code,
          compilation,
          errors: compilation.errors || [],
          timestamp: Date.now(),
        };

        iterations.push(iteration);

        if (compilation.success) {
          success = true;
          finalResponse = {
            success: true,
            blueprint,
            code,
            compilation,
            iterations,
            totalIterations: i,
            generationTime: Date.now() - startTime,
          };

          emitProgress({
            step: 'iteration',
            status: 'complete',
            message: `Iteration ${i} complete`,
            iteration: i,
            totalIterations: maxIterations,
            success: true,
            timestamp: Date.now(),
          });

          this.logger.log(`🎉 SUCCESS! Contract generated in ${i} iteration(s)`);
          return finalResponse;
        }

        // Handle errors - regenerate blueprint with feedback
        lastError = compilation.errors || [];

        if (i < maxIterations) {
          this.logger.log(
            `🔄 Regenerating blueprint with error feedback...`,
          );

          const errorMessages = lastError
            .map((e) => `${e.message} (Line ${e.line})`)
            .slice(0, 3); // First 3 errors

          const errorContext = code
            .split('\n')
            .slice(
              Math.max(0, (lastError[0]?.line || 1) - 3),
              Math.min(
                code.split('\n').length,
                (lastError[0]?.line || 1) + 3,
              ),
            )
            .join('\n');

          try {
            blueprint = await this.blueprintGenerator.regenerateBlueprintWithFeedback(
              blueprint,
              errorMessages,
              errorContext,
            );
            this.logger.log(`✅ Blueprint regenerated for next iteration`);
          } catch (error) {
            this.logger.error(
              `❌ Failed to regenerate blueprint: ${error.message}`,
            );

            emitProgress({
              step: 'iteration',
              status: 'error',
              message: `Iteration ${i} failed to regenerate blueprint`,
              iteration: i,
              totalIterations: maxIterations,
              success: false,
              timestamp: Date.now(),
            });
            break;
          }
        }
      }

      // If we exit the loop without success
      const lastCode = iterations[iterations.length - 1]?.code || '';
      const lastCompilation = iterations[iterations.length - 1]?.compilation || {
        success: false,
        errors: lastError,
      };

      finalResponse = {
        success: false,
        blueprint,
        code: lastCode,
        compilation: lastCompilation,
        iterations,
        totalIterations: iterations.length,
        generationTime: Date.now() - startTime,
      };

      this.logger.warn(
        `⚠️ Failed to generate valid contract after ${iterations.length} iterations`,
      );

      emitProgress({
        step: 'iteration',
        status: 'complete',
        message: `Generation completed with failures after ${iterations.length} iterations`,
        iteration: iterations.length,
        totalIterations: maxIterations,
        success: false,
        timestamp: Date.now(),
      });
      return finalResponse;
    } catch (error) {
      this.logger.error(`❌ Critical error in orchestration: ${error.message}`);

      emitProgress({
        step: 'iteration',
        status: 'error',
        message: `Orchestration error: ${error.message}`,
        timestamp: Date.now(),
      });

      return {
        success: false,
        blueprint: { contractName: 'Unknown' } as any,
        code: '',
        compilation: {
          success: false,
          errors: [
            {
              file: 'orchestrator',
              line: 0,
              column: 0,
              message: `Orchestration failed: ${error.message}`,
              severity: 'error',
            },
          ],
        },
        iterations,
        totalIterations: iterations.length,
        generationTime: Date.now() - startTime,
      };
    }
  }

  /**
   * Validate blueprint structure
   */
  validateBlueprint(blueprint: ContractBlueprint): { valid: boolean; errors: string[] } {
    const errors: string[] = [];

    if (!blueprint.contractName || blueprint.contractName.length === 0) {
      errors.push('Contract name is required');
    }

    if (!blueprint.solidityVersion) {
      errors.push('Solidity version is required');
    }

    if (blueprint.functions && blueprint.functions.length === 0) {
      errors.push('At least one function is recommended');
    }

    if (!blueprint.license) {
      errors.push('License is required');
    }

    const validLicenses = ['MIT', 'Apache-2.0', 'GPL-3.0', 'ISC'];
    if (blueprint.license && !validLicenses.includes(blueprint.license)) {
      errors.push(`Invalid license: ${blueprint.license}`);
    }

    return {
      valid: errors.length === 0,
      errors,
    };
  }

  /**
   * Get generation statistics
   */
  getIterationStats(iterations: CodeGenerationIteration[]): {
    totalIterations: number;
    successfulCompiles: number;
    errorTypes: Record<string, number>;
    averageCodeLength: number;
  } {
    const successfulCompiles = iterations.filter(
      (i) => i.compilation.success,
    ).length;

    const errorTypes: Record<string, number> = {};
    iterations.forEach((i) => {
      i.errors.forEach((e) => {
        const key = e.message.split('(')[0].trim(); // Get error type
        errorTypes[key] = (errorTypes[key] || 0) + 1;
      });
    });

    const averageCodeLength =
      iterations.reduce((sum, i) => sum + (i.code?.length || 0), 0) /
      (iterations.length || 1);

    return {
      totalIterations: iterations.length,
      successfulCompiles,
      errorTypes,
      averageCodeLength,
    };
  }

  /**
   * Public API to compile code
   */
  async compileCode(code: string, contractName: string = 'GeneratedContract'): Promise<any> {
    return this.hardhatCompiler.compileCode(code, contractName);
  }
}
