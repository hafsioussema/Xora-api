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
   * Main orchestration: Prompt → Direct Solidity → Compile → Feedback Loop
   * 
   * This method now delegates to generateDirectSolidity for all contract types.
   * The prompt IS the specification — the LLM reads it, understands the type 
   * and features dynamically, and generates Solidity code directly.
   * No hardcoded types, no template routing — infinite contract types supported.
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
    this.logger.log(`🚀 generateSmartContract → delegating to direct Solidity path`);
    return this.generateDirectSolidity(request, onProgress);
  }

  /**
   * Direct Solidity generation: LLM → Solidity Code → Compile → Feedback Loop
   * Used for non-standard contract types (lottery, DAO, auction, etc.)
   * where the JSON blueprint step produces poor results.
   */
  async generateDirectSolidity(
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
      `🚀 Starting DIRECT Solidity generation (max ${maxIterations} iterations)`,
    );
    this.logger.log(`📝 Prompt: "${request.prompt.substring(0, 80)}..."`);

    const emitProgress = (event: any) => {
      if (onProgress) onProgress(event);
    };

    try {
      // Step 1: Generate Solidity code directly (no blueprint step)
      let code = await this.blueprintGenerator.generateSolidityDirect(request.prompt);
      this.logger.log(`✅ Direct Solidity generated (${code.length} chars)`);

      // Extract contract name from the generated code
      // Prefer PascalCase names (skip common lowercase words the LLM might use)
      const contractName = this.extractContractName(code);

      // Create a minimal blueprint for response structure
      const minimalBlueprint: ContractBlueprint = {
        contractName,
        description: request.prompt.substring(0, 200),
        version: '1.0.0',
        license: 'MIT',
        solidityVersion: '^0.8.20',
        inheritance: [],
        stateVariables: [],
        functions: [],
        events: [],
        imports: [],
        confidence: 80,
      };

      // Step 2: Compile loop with feedback
      for (let i = 1; i <= maxIterations; i++) {
        this.logger.log(`\n━━━ Direct Iteration ${i}/${maxIterations} ━━━`);

        emitProgress({
          step: 'iteration',
          status: 'start',
          message: `Direct generation iteration ${i}`,
          iteration: i,
          totalIterations: maxIterations,
          timestamp: Date.now(),
        });

        // Compile
        const compilation = await this.hardhatCompiler.compileCode(code, contractName);

        this.logger.log(
          compilation.success
            ? `✅ Compilation successful`
            : `❌ Compilation failed (${(compilation.errors || []).length} errors)`,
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

        const iteration: CodeGenerationIteration = {
          iteration: i,
          blueprint: minimalBlueprint,
          code,
          compilation,
          errors: compilation.errors || [],
          timestamp: Date.now(),
        };
        iterations.push(iteration);

        if (compilation.success) {
          this.logger.log(`🎉 SUCCESS! Direct Solidity compiled in ${i} iteration(s)`);
          return {
            success: true,
            blueprint: minimalBlueprint,
            code,
            compilation,
            iterations,
            totalIterations: i,
            generationTime: Date.now() - startTime,
          };
        }

        // If not last iteration, get error feedback and regenerate
        if (i < maxIterations) {
          const errors = compilation.errors || [];
          const errorMessages = errors
            .map((e) => `${e.message} (Line ${e.line})`)
            .slice(0, 5);

          const errorContext = code
            .split('\n')
            .slice(
              Math.max(0, (errors[0]?.line || 1) - 3),
              Math.min(code.split('\n').length, (errors[0]?.line || 1) + 3),
            )
            .join('\n');

          this.logger.log(`🔄 Regenerating with error feedback...`);

          try {
            code = await this.blueprintGenerator.regenerateSolidityWithFeedback(
              code,
              errorMessages,
              errorContext,
            );
            this.logger.log(`✅ Regenerated code (${code.length} chars)`);
          } catch (regenError) {
            this.logger.error(`❌ Regeneration failed: ${regenError.message}`);
            break;
          }
        }
      }

      // Failed after all iterations
      const lastCode = iterations[iterations.length - 1]?.code || code;
      const lastCompilation = iterations[iterations.length - 1]?.compilation || { success: false, errors: [] };

      return {
        success: false,
        blueprint: minimalBlueprint,
        code: lastCode,
        compilation: lastCompilation,
        iterations,
        totalIterations: iterations.length,
        generationTime: Date.now() - startTime,
      };
    } catch (error) {
      this.logger.error(`❌ Direct generation critical error: ${error.message}`);
      return {
        success: false,
        blueprint: { contractName: 'Unknown' } as any,
        code: '',
        compilation: {
          success: false,
          errors: [{
            file: 'orchestrator',
            line: 0,
            column: 0,
            message: `Direct generation failed: ${error.message}`,
            severity: 'error',
          }],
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

  /**
   * Extract a proper PascalCase contract name from generated Solidity code.
   * Skips common lowercase English words the LLM might accidentally use as
   * the contract name (e.g. "contract facilitates {").
   */
  private extractContractName(code: string): string {
    // Find all "contract SomeName" declarations
    const allMatches = [...code.matchAll(/contract\s+(\w+)/g)];
    if (allMatches.length === 0) return 'GeneratedContract';

    // Common English words that should NOT be used as contract names
    const skipWords = new Set([
      'facilitates', 'implements', 'provides', 'enables', 'supports',
      'manages', 'handles', 'creates', 'builds', 'allows', 'defines',
      'contains', 'represents', 'describes', 'generates', 'processes',
      'is', 'for', 'the', 'that', 'this', 'with', 'from',
    ]);

    // Prefer names that start with uppercase (PascalCase) and aren't skip words
    for (const m of allMatches) {
      const name = m[1];
      if (/^[A-Z]/.test(name) && !skipWords.has(name.toLowerCase())) {
        return name;
      }
    }

    // Fallback: any name that starts with uppercase
    for (const m of allMatches) {
      if (/^[A-Z]/.test(m[1])) return m[1];
    }

    // Last resort: first match, but PascalCase it
    const raw = allMatches[0][1];
    if (skipWords.has(raw.toLowerCase())) {
      return 'GeneratedContract';
    }
    return raw.charAt(0).toUpperCase() + raw.slice(1);
  }
}
