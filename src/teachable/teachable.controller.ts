import {
    Controller, Get, Post, Put, Delete,
    Body, Param, UseGuards, Request, Headers,
    BadRequestException, UsePipes, ValidationPipe,
} from '@nestjs/common';
import { JwtAuthGuard } from '../auth/guards/jwt-auth.guard';
import { TeachableService } from './teachable.service';
import {
    CreateProjectDto,
    UpdateProjectDto,
    DeployApiDto,
    PredictInputDto,
} from './dto/teachable.dto';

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
    @UsePipes(new ValidationPipe({ whitelist: true }))
    async predict(
        @Headers('x-api-key') apiKey: string,
        @Body() body: PredictInputDto,
    ) {
        return this.teachableService.predictWithApiKey(apiKey, body.input);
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
}
