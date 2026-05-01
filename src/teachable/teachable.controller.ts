import {
    Controller, Get, Post, Put, Delete,
    Body, Param, Query, UseGuards, Request, Headers,
    BadRequestException, UsePipes, ValidationPipe,
} from '@nestjs/common';
import { JwtAuthGuard } from '../auth/guards/jwt-auth.guard';
import { RateLimitGuard, BatchRateLimitGuard } from '../common/guards/rate-limit.guard';
import { TeachableService } from './teachable.service';
import {
    CreateProjectDto,
    UpdateProjectDto,
    DeployApiDto,
    PredictInputDto,
} from './dto/teachable.dto';
import {
    PublishDatasetDto,
    BrowseDatasetsQueryDto,
    RateDatasetDto,
    UpdateDatasetDto,
} from './dto/dataset-marketplace.dto';

@Controller('teachable')
@UsePipes(new ValidationPipe({ whitelist: true, transform: true }))
export class TeachableController {
    constructor(private readonly teachableService: TeachableService) {}

    // ── Authenticated endpoints ──

    @UseGuards(JwtAuthGuard)
    @Post('projects')
    async createProject(
        @Request() req: { user: { sub: string; userId: string } },
        @Body() body: CreateProjectDto,
    ) {
        return this.teachableService.createProject(req.user.sub || req.user.userId, body);
    }

    @UseGuards(JwtAuthGuard)
    @Get('projects')
    async listProjects(@Request() req: { user: { sub: string; userId: string } }) {
        return this.teachableService.getUserProjects(req.user.sub || req.user.userId);
    }

    @UseGuards(JwtAuthGuard)
    @Get('projects/:id')
    async getProject(
        @Request() req: { user: { sub: string; userId: string } },
        @Param('id') id: string,
    ) {
        return this.teachableService.getProjectById(req.user.sub || req.user.userId, id);
    }

    @UseGuards(JwtAuthGuard)
    @Put('projects/:id')
    async updateProject(
        @Request() req: { user: { sub: string; userId: string } },
        @Param('id') id: string,
        @Body() body: UpdateProjectDto,
    ) {
        return this.teachableService.updateProject(req.user.sub || req.user.userId, id, body);
    }

    @UseGuards(JwtAuthGuard)
    @Delete('projects/:id')
    async deleteProject(
        @Request() req: { user: { sub: string; userId: string } },
        @Param('id') id: string,
    ) {
        return this.teachableService.deleteProject(req.user.sub || req.user.userId, id);
    }

    @UseGuards(JwtAuthGuard)
    @Post('projects/:id/share')
    async shareProject(
        @Request() req: { user: { sub: string; userId: string } },
        @Param('id') id: string,
    ) {
        return this.teachableService.generateShareLink(req.user.sub || req.user.userId, id);
    }

    // ── Advanced Training PCTT Deduction ──

    @UseGuards(JwtAuthGuard)
    @Post('deduct-training')
    async deductForTraining(
        @Request() req: { user: { sub: string; userId: string } },
    ) {
        return this.teachableService.deductForAdvancedTraining(req.user.sub || req.user.userId);
    }

    // ── API Deployment ──

    @UseGuards(JwtAuthGuard)
    @Post('deploy')
    async deployAsApi(
        @Request() req: { user: { sub: string; userId: string } },
        @Body() body: DeployApiDto,
    ) {
        return this.teachableService.deployAsApi(req.user.sub || req.user.userId, body);
    }

    @UseGuards(JwtAuthGuard)
    @Get('apis')
    async listDeployedApis(@Request() req: { user: { sub: string; userId: string } }) {
        return this.teachableService.getUserApis(req.user.sub || req.user.userId);
    }

    @UseGuards(JwtAuthGuard)
    @Delete('apis/:id/revoke')
    async revokeApi(
        @Request() req: { user: { sub: string; userId: string } },
        @Param('id') id: string,
    ) {
        return this.teachableService.revokeApiKey(req.user.sub || req.user.userId, id);
    }

    // ── Public Prediction Endpoint ──

    @Post('api/predict')
    @UseGuards(RateLimitGuard)
    @UsePipes(new ValidationPipe({ whitelist: true }))
    async predict(
        @Headers('x-api-key') apiKey: string,
        @Body() body: PredictInputDto,
    ) {
        return this.teachableService.predictWithApiKey(apiKey, body.input);
    }

    // ── Batch Prediction Endpoint ──

    @Post('api/predict/batch')
    @UseGuards(BatchRateLimitGuard)
    @UsePipes(new ValidationPipe({ whitelist: true }))
    async predictBatch(
        @Headers('x-api-key') apiKey: string,
        @Body() body: { inputs: number[][] },
    ) {
        // Validate batch size
        if (!body.inputs || !Array.isArray(body.inputs)) {
            throw new BadRequestException('inputs must be an array of feature arrays');
        }
        if (body.inputs.length > 100) {
            throw new BadRequestException('Maximum batch size is 100');
        }
        if (body.inputs.length === 0) {
            throw new BadRequestException('Batch cannot be empty');
        }

        // Process batch
        const results = await Promise.all(
            body.inputs.map(input => 
                this.teachableService.predictWithApiKey(apiKey, input)
                    .catch(err => ({ error: err.message, input }))
            )
        );

        return {
            batchSize: body.inputs.length,
            results,
            timestamp: new Date().toISOString(),
        };
    }

    @Get('api/info')
    async getApiInfo(@Headers('x-api-key') apiKey: string) {
        return this.teachableService.getApiInfo(apiKey);
    }

    // ── Public Share ──

    @Get('shared/:shareToken')
    async getSharedProject(@Param('shareToken') shareToken: string) {
        return this.teachableService.getSharedProject(shareToken);
    }

    // ════════════════════════════════════════════════════════════════════════
    // Dataset Marketplace
    // ════════════════════════════════════════════════════════════════════════

    /** Browse datasets — public */
    @Get('datasets')
    async browseDatasets(@Query() query: BrowseDatasetsQueryDto) {
        return this.teachableService.browseDatasets(query);
    }

    /** Get dataset detail — public */
    @Get('datasets/:id')
    async getDatasetDetail(@Param('id') id: string) {
        return this.teachableService.getDatasetById(id);
    }

    /** Publish a dataset — auth required */
    @UseGuards(JwtAuthGuard)
    @Post('datasets')
    async publishDataset(
        @Request() req: { user: { sub: string; userId: string; firstName?: string; lastName?: string; email?: string } },
        @Body() body: PublishDatasetDto,
    ) {
        const userId = req.user.sub || req.user.userId;
        const publisherName = [req.user.firstName, req.user.lastName].filter(Boolean).join(' ') || req.user.email || 'Anonymous';
        return this.teachableService.publishDataset(userId, publisherName, body);
    }

    /** Use/download a dataset — auth required */
    @UseGuards(JwtAuthGuard)
    @Post('datasets/:id/use')
    async useDataset(
        @Request() req: { user: { sub: string; userId: string } },
        @Param('id') id: string,
    ) {
        return this.teachableService.useDataset(req.user.sub || req.user.userId, id);
    }

    /** Compatibility alias: some proxies/redirects can convert POST to GET */
    @UseGuards(JwtAuthGuard)
    @Get('datasets/:id/use')
    async useDatasetGet(
        @Request() req: { user: { sub: string; userId: string } },
        @Param('id') id: string,
    ) {
        return this.teachableService.useDataset(req.user.sub || req.user.userId, id);
    }

    /** Confirm paid dataset purchase — auth required */
    @UseGuards(JwtAuthGuard)
    @Post('datasets/:id/confirm-purchase')
    async confirmPurchase(
        @Request() req: { user: { sub: string; userId: string } },
        @Param('id') id: string,
    ) {
        return this.teachableService.confirmDatasetPurchase(req.user.sub || req.user.userId, id);
    }

    /** Rate a dataset — auth required */
    @UseGuards(JwtAuthGuard)
    @Post('datasets/:id/rate')
    async rateDataset(
        @Request() req: { user: { sub: string; userId: string } },
        @Param('id') id: string,
        @Body() body: RateDatasetDto,
    ) {
        return this.teachableService.rateDataset(req.user.sub || req.user.userId, id, body.score, body.comment);
    }

    /** My published datasets — auth required */
    @UseGuards(JwtAuthGuard)
    @Get('datasets/my/list')
    async getMyDatasets(
        @Request() req: { user: { sub: string; userId: string } },
    ) {
        return this.teachableService.getMyDatasets(req.user.sub || req.user.userId);
    }

    /** Update a dataset — auth required */
    @UseGuards(JwtAuthGuard)
    @Put('datasets/:id')
    async updateDataset(
        @Request() req: { user: { sub: string; userId: string } },
        @Param('id') id: string,
        @Body() body: UpdateDatasetDto,
    ) {
        return this.teachableService.updateDataset(req.user.sub || req.user.userId, id, body);
    }

    /** Delete a dataset — auth required */
    @UseGuards(JwtAuthGuard)
    @Delete('datasets/:id')
    async deleteDataset(
        @Request() req: { user: { sub: string; userId: string } },
        @Param('id') id: string,
    ) {
        return this.teachableService.deleteDataset(req.user.sub || req.user.userId, id);
    }
}
