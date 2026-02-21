import { Controller, Post, Body, Logger, UseGuards } from '@nestjs/common';
import { IntegrationService } from './integration.service';
import { ApiTags, ApiOperation, ApiResponse, ApiBearerAuth } from '@nestjs/swagger';
import { IsString, IsOptional, IsNumber } from 'class-validator';
import { JwtAuthGuard } from '../auth/guards/jwt-auth.guard';

class AnalyzeAndGenerateDto {
    @IsString()
    prompt: string;

    @IsOptional()
    @IsNumber()
    maxIterations?: number;
}

class ValidateDto {
    @IsString()
    prompt: string;
}

@ApiTags('Integration')
@Controller('integration')
@UseGuards(JwtAuthGuard)
@ApiBearerAuth('JWT')
export class IntegrationController {
    private readonly logger = new Logger(IntegrationController.name);

    constructor(private readonly integrationService: IntegrationService) { }

    /**
     * POST /api/integration/analyze-and-generate
     * Full end-to-end pipeline: Analyze → Generate → Audit
     */
    @Post('analyze-and-generate')
    @ApiOperation({ summary: 'Full pipeline: analyze intent, generate code, and audit' })
    @ApiResponse({ status: 201, description: 'The generated smart contract result.' })
    async analyzeAndGenerate(@Body() dto: AnalyzeAndGenerateDto) {
        this.logger.log(`🚀 Full pipeline request received`);
        return this.integrationService.analyzeAndGenerate(
            dto.prompt,
            dto.maxIterations || 3,
        );
    }

    /**
     * POST /api/integration/validate
     * Validate a prompt before full generation
     */
    @Post('validate')
    @ApiOperation({ summary: 'Validate a prompt before generation' })
    @ApiResponse({ status: 201, description: 'Validation result.' })
    async validate(@Body() dto: ValidateDto) {
        this.logger.log(`✓ Validation request received`);
        return this.integrationService.validate(dto.prompt);
    }
}
