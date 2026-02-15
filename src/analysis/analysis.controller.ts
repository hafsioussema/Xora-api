import { Body, Controller, Post, UseGuards } from '@nestjs/common';
import { AnalysisService } from './analysis.service';
import { AnalyzeIntentDto } from './dto/analyze-intent.dto';
import { ApiTags, ApiOperation, ApiResponse } from '@nestjs/swagger';
// import { JwtAuthGuard } from '../auth/guards/jwt-auth.guard'; // Start public for easy testing, then secure

@ApiTags('Analysis')
@Controller('analysis')
export class AnalysisController {
    constructor(private readonly analysisService: AnalysisService) { }

    @Post('intent')
    @ApiOperation({ summary: 'Analyze user intent from natural language' })
    @ApiResponse({ status: 201, description: 'The intent analysis result.' })
    async analyzeIntent(@Body() dto: AnalyzeIntentDto) {
        return this.analysisService.analyzeIntent(dto);
    }
}
