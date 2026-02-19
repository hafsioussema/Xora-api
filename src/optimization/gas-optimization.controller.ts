import { Controller, Post, Body, Logger, UseGuards } from '@nestjs/common';
import { GasOptimizationService } from './gas-optimization.service';
import { ContractBlueprint } from '../codegen/interfaces/blueprint.interface';
import { JwtAuthGuard } from '../auth/guards/jwt-auth.guard';
import { ApiBearerAuth } from '@nestjs/swagger';

@Controller('optimization')
@UseGuards(JwtAuthGuard)
@ApiBearerAuth('JWT')
export class GasOptimizationController {
  private readonly logger = new Logger(GasOptimizationController.name);

  constructor(private gasOptimizationService: GasOptimizationService) { }

  /**
   * POST /api/optimization/analyze
   * Analyze contract for gas optimization opportunities
   */
  @Post('analyze')
  async analyzeOptimization(@Body() blueprint: ContractBlueprint): Promise<any> {
    this.logger.log(`⛽ Analyzing ${blueprint.contractName} for gas optimization`);

    const analysis = this.gasOptimizationService.analyzeForOptimization(blueprint);

    return {
      contractName: blueprint.contractName,
      ...analysis,
      recommendations: this.gasOptimizationService.getRecommendationsText(
        analysis.optimizations,
      ),
    };
  }

  /**
   * POST /api/optimization/optimize-code
   * Generate optimized version of the code
   */
  @Post('optimize-code')
  async optimizeCode(
    @Body() request: { blueprint: ContractBlueprint; code: string },
  ): Promise<any> {
    this.logger.log(`🔧 Generating optimized code`);

    const optimizedCode = this.gasOptimizationService.generateOptimizedCode(
      request.blueprint,
      request.code,
    );

    const analysis = this.gasOptimizationService.analyzeForOptimization(
      request.blueprint,
    );

    return {
      success: true,
      originalCode: request.code,
      optimizedCode,
      estimatedGasSaved: analysis.estimatedSavings,
      optimizations: analysis.optimizations,
    };
  }
}
