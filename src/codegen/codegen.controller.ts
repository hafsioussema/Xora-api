import { Controller, Post, Get, Body, Param, Logger, UseGuards, Req, HttpException, HttpStatus } from '@nestjs/common';
import { createHash } from 'crypto';
import { CodeGenerationRequest, CodeGenerationResponse } from './interfaces/blueprint.interface';
import { AICodeGenerationOrchestratorService } from './services/ai-codegen-orchestrator.service';
import { JwtAuthGuard } from '../auth/guards/jwt-auth.guard';
import { ApiBearerAuth } from '@nestjs/swagger';
import { BillingEstimate, PctBillingService } from '../billing/pct-billing.service';

@Controller('codegen')
@UseGuards(JwtAuthGuard)
@ApiBearerAuth('JWT')
export class CodegenController {
  private readonly logger = new Logger(CodegenController.name);

  constructor(
    private codegenOrchestrator: AICodeGenerationOrchestratorService,
    private readonly pctBillingService: PctBillingService,
  ) { }

  private async requirePcttBudget(userId: string, signal: string): Promise<BillingEstimate> {
    const estimate = this.pctBillingService.estimate('contract-generation', signal || '');
    const affordability = await this.pctBillingService.ensureCanAfford(userId, estimate.minimumPct);

    if (!affordability.canAfford) {
      throw new HttpException(
        {
          statusCode: HttpStatus.PAYMENT_REQUIRED,
          message: 'Insufficient PCTT balance',
          detail: `At least ${estimate.minimumPct} PCTT required. Current balance: ${affordability.balance} PCTT.`,
          billing: {
            feature: estimate.feature,
            complexity: estimate.complexity,
            estimatedPct: estimate.estimatedPct,
            minPct: estimate.minimumPct,
            maxPct: estimate.maximumPct,
          },
        },
        HttpStatus.PAYMENT_REQUIRED,
      );
    }

    return estimate;
  }

  private resolveIdempotencyKey(req: any, userId: string, payload: any): string {
    const key = req?.headers?.['x-idempotency-key'];
    if (key && typeof key === 'string') return key;
    const hash = createHash('sha256').update(userId + JSON.stringify(payload || {})).digest('hex');
    return `auto-${hash}`;
  }

  private async settlePcttCharge(userId: string, estimate: BillingEstimate, idempotencyKey: string): Promise<void> {
    const settlement = await this.pctBillingService.settleCharge(userId, estimate, idempotencyKey);
    if (!settlement) {
      throw new HttpException(
        {
          statusCode: HttpStatus.CONFLICT,
          message: 'Contract generated but PCTT payment settlement failed',
          code: 'PARTIAL_SUCCESS_PAYMENT_FAILED',
        },
        HttpStatus.CONFLICT,
      );
    }
  }

  /**
   * POST /api/codegen/generate
   * Main endpoint: Generate smart contract with AI feedback loop
   *
   * @example
   * {
   *   "prompt": "Create an ERC20 token with mint and burn functions",
   *   "maxIterations": 3
   * }
   */
  @Post('generate')
  async generateSmartContract(
    @Body() request: CodeGenerationRequest,
    @Req() req?: any,
  ): Promise<CodeGenerationResponse> {
    this.logger.log(`🚀 Received code generation request`);

    try {
      const userId = req?.user?.sub || req?.user?.userId;
      if (!userId) {
        throw new HttpException('User not authenticated', HttpStatus.UNAUTHORIZED);
      }

      const estimate = await this.requirePcttBudget(userId, request.prompt || '');
      const response = await this.codegenOrchestrator.generateSmartContract(request);

      if (response.success) {
        const idempotencyKey = this.resolveIdempotencyKey(req, userId, request);
        await this.settlePcttCharge(userId, estimate, idempotencyKey);
      }

      if (response.success) {
        this.logger.log(`✅ Generated successfully in ${response.totalIterations} iterations`);
      } else {
        this.logger.warn(`❌ Generation failed after ${response.totalIterations} iterations`);
      }

      return response;
    } catch (error) {
      this.logger.error(`❌ Controller error: ${error.message}`);
      throw error;
    }
  }

  /**
   * POST /api/codegen/generate-from-blueprint
   * Generate code directly from blueprint (skip LLM blueprint generation)
   *
   * @example
   * {
   *   "blueprint": {...},
   *   "maxIterations": 2
   * }
   */
  @Post('generate-from-blueprint')
  async generateFromBlueprint(
    @Body() request: any,
    @Req() req?: any,
  ): Promise<CodeGenerationResponse> {
    this.logger.log(`🔨 Generating from blueprint`);

    if (!request.blueprint) {
      throw new Error('Blueprint is required');
    }

    const codeGenRequest: CodeGenerationRequest = {
      prompt: request.blueprint.contractName,
      blueprintOverride: request.blueprint,
      maxIterations: request.maxIterations || 2,
    };

    const userId = req?.user?.sub || req?.user?.userId;
    if (!userId) {
      throw new HttpException('User not authenticated', HttpStatus.UNAUTHORIZED);
    }

    const estimate = await this.requirePcttBudget(userId, codeGenRequest.prompt || '');
    const response = await this.codegenOrchestrator.generateSmartContract(codeGenRequest);

    if (response.success) {
      const idempotencyKey = this.resolveIdempotencyKey(req, userId, request);
      await this.settlePcttCharge(userId, estimate, idempotencyKey);
    }

    return response;
  }

  /**
   * GET /api/codegen/demo
   * Demo endpoint showing how to use the code generation engine
   */
  @Get('demo')
  async demo(): Promise<any> {
    this.logger.log(`📚 Demo request`);

    const demoRequest: CodeGenerationRequest = {
      prompt: `Create a simple ERC20 token contract called "PromptToken" with the following requirements:
        - Initial supply of 1,000,000 tokens with 18 decimals
        - Symbol: PCTT
        - Standard transfer and approval functions
        - Owner-based mint and burn functions
        - Proper events for all state changes`,
      maxIterations: 3,
    };

    return this.codegenOrchestrator.generateSmartContract(demoRequest);
  }

  /**
   * POST /api/codegen/validate-blueprint
   * Validate a blueprint before compilation
   */
  @Post('validate-blueprint')
  async validateBlueprint(@Body() blueprint: any): Promise<{
    valid: boolean;
    errors: string[];
  }> {
    this.logger.log(`✓ Validating blueprint: ${blueprint.contractName}`);
    return this.codegenOrchestrator.validateBlueprint(blueprint);
  }

  /**
   * POST /api/codegen/stats
   * Get statistics about generation iterations
   */
  @Post('stats')
  async getStats(@Body() response: CodeGenerationResponse): Promise<any> {
    this.logger.log(`📊 calculating statistics`);

    if (!response.iterations) {
      return { error: 'No iterations found' };
    }

    const stats = this.codegenOrchestrator.getIterationStats(response.iterations);

    return {
      ...stats,
      success: response.success,
      totalTime: response.generationTime,
      blueprint: {
        name: response.blueprint.contractName,
        functions: response.blueprint.functions.length,
        stateVariables: response.blueprint.stateVariables.length,
        events: (response.blueprint.events || []).length,
      },
    };
  }
}
