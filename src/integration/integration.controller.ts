import { Controller, Post, Get, Body, Param, Logger, UseGuards, Req, Sse, MessageEvent } from '@nestjs/common';
import { Observable } from 'rxjs';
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

    @IsOptional()
    analysisResult?: any;
}

class ValidateDto {
    @IsString()
    prompt: string;
}

class StreamInitDto {
    @IsString()
    prompt: string;

    @IsOptional()
    @IsNumber()
    maxIterations?: number;
}

@ApiTags('Integration')
@Controller('integration')
@ApiBearerAuth('JWT')
export class IntegrationController {
    private readonly logger = new Logger(IntegrationController.name);

    constructor(private readonly integrationService: IntegrationService) { }

    /**
     * POST /api/integration/analyze-and-generate
     * Full end-to-end pipeline: Analyze → Generate → Auto-save
     */
    @Post('analyze-and-generate')
    @UseGuards(JwtAuthGuard)
    @ApiOperation({ summary: 'Full pipeline: analyze intent, generate code, auto-save' })
    @ApiResponse({ status: 201, description: 'The generated smart contract result.' })
    async analyzeAndGenerate(@Body() dto: AnalyzeAndGenerateDto, @Req() req: any) {
        this.logger.log(`🚀 Full pipeline request received`);
        const userId = req.user?.userId;
        return this.integrationService.analyzeAndGenerate(
            dto.prompt,
            dto.maxIterations || 3,
            userId,
            dto.analysisResult,
        );
    }

    /**
     * POST /api/integration/stream/init
     * Step 1 of SSE: register a generation job, get a jobId.
     * Then connect to GET /api/integration/stream/:jobId for live events.
     */
    @Post('stream/init')
    @UseGuards(JwtAuthGuard)
    @ApiOperation({ summary: 'Create a streaming job and return a jobId' })
    async initStream(@Body() dto: StreamInitDto, @Req() req: any): Promise<{ jobId: string }> {
        const userId = req.user?.userId;
        const jobId = this.integrationService.createStreamJob(dto.prompt, dto.maxIterations || 3, userId);
        this.logger.log(`🔑 Stream init: jobId=${jobId}`);
        return { jobId };
    }

    /**
     * GET /api/integration/stream/:jobId
     * Step 2 of SSE: consume the stream. No auth — jobId is a one-time token created by an authenticated POST.
     * Emits: progress events then a final complete/error event.
     */
    @Sse('stream/:jobId')
    @ApiOperation({ summary: 'SSE stream for smart contract generation' })
    stream(@Param('jobId') jobId: string): Observable<MessageEvent> {
        this.logger.log(`📡 SSE stream connected for job: ${jobId}`);
        return this.integrationService.getStreamObservable(jobId);
    }

    /**
     * POST /api/integration/validate
     * Validate a prompt before full generation
     */
    @Post('validate')
    @UseGuards(JwtAuthGuard)
    @ApiOperation({ summary: 'Validate a prompt before generation' })
    @ApiResponse({ status: 201, description: 'Validation result.' })
    async validate(@Body() dto: ValidateDto) {
        this.logger.log(`✓ Validation request received`);
        return this.integrationService.validate(dto.prompt);
    }
}
