import { Controller, Post, Body, Logger } from '@nestjs/common';
import { IntegrationService } from './integration.service';
import { IsString, IsNotEmpty, IsOptional, IsNumber, IsEnum } from 'class-validator';

class GenerateSmartContractDto {
  @IsString()
  @IsNotEmpty()
  prompt: string;

  @IsOptional()
  @IsNumber()
  maxIterations?: number;

  @IsOptional()
  @IsEnum(['ai', 'template'])
  mode?: 'ai' | 'template';
}

@Controller('integration')
export class IntegrationController {
  private readonly logger = new Logger(IntegrationController.name);

  constructor(private integrationService: IntegrationService) { }

  /**
   * POST /api/integration/analyze-and-generate
   * Complete end-to-end: Analysis → Code Generation
   */
  @Post('analyze-and-generate')
  async analyzeAndGenerate(
    @Body() request: GenerateSmartContractDto,
  ): Promise<any> {
    this.logger.log(`🔄 Received integration request`);

    const response = await this.integrationService.generateFromUserIntent(
      request.prompt,
      request.maxIterations || 3,
      request.mode || 'ai', // Default to 'ai' if not provided
    );

    return {
      ...response,
      message: response.success
        ? '✅ Smart contract generated successfully'
        : '❌ Generation failed - see iterations for details',
    };
  }

  /**
   * POST /api/integration/validate
   * Validate analysis before generation
   */
  @Post('validate')
  async validate(@Body() request: { prompt: string }): Promise<any> {
    this.logger.log(`✓ Validating integration`);

    // Quick analysis
    const response = await this.integrationService.generateFromUserIntent(
      request.prompt,
      1, // Just validate, don't regenerate
    );

    const validation = await this.integrationService.validateIntegration(
      response.analysis,
    );

    return {
      analysis: response.analysis,
      validation,
      ready: validation.compatible,
    };
  }
}
