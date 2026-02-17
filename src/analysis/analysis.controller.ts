import { Body, Controller, Post, UseGuards } from '@nestjs/common';
import { AnalysisService } from './analysis.service';
import { AnalyzeIntentDto } from './dto/analyze-intent.dto';
import { ApiTags, ApiOperation, ApiResponse, ApiBearerAuth } from '@nestjs/swagger';
import { JwtAuthGuard } from '../auth/guards/jwt-auth.guard';

@ApiTags('Analysis')
@Controller('analysis')
@UseGuards(JwtAuthGuard)
@ApiBearerAuth('JWT')
export class AnalysisController {
    constructor(private readonly analysisService: AnalysisService) { }

    @Post('intent')
    @ApiOperation({ summary: 'Analyze user intent from natural language' })
    @ApiResponse({ status: 201, description: 'The intent analysis result.' })
    async analyzeIntent(@Body() dto: AnalyzeIntentDto) {
        return this.analysisService.analyzeIntent(dto);
    }
}
