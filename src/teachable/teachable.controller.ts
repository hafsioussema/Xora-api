import {
    Controller, Get, Post, Put, Delete,
    Body, Param, UseGuards, Request, Headers,
    BadRequestException,
} from '@nestjs/common';
import { JwtAuthGuard } from '../auth/guards/jwt-auth.guard';
import { TeachableService } from './teachable.service';

@Controller('teachable')
export class TeachableController {
    constructor(private readonly teachableService: TeachableService) {}

    // ── Authenticated endpoints ──

    @UseGuards(JwtAuthGuard)
    @Post('projects')
    async createProject(@Request() req: any, @Body() body: any) {
        return this.teachableService.createProject(req.user.sub || req.user.userId, body);
    }

    @UseGuards(JwtAuthGuard)
    @Get('projects')
    async listProjects(@Request() req: any) {
        return this.teachableService.getUserProjects(req.user.sub || req.user.userId);
    }

    @UseGuards(JwtAuthGuard)
    @Get('projects/:id')
    async getProject(@Request() req: any, @Param('id') id: string) {
        return this.teachableService.getProjectById(req.user.sub || req.user.userId, id);
    }

    @UseGuards(JwtAuthGuard)
    @Put('projects/:id')
    async updateProject(
        @Request() req: any,
        @Param('id') id: string,
        @Body() body: any,
    ) {
        return this.teachableService.updateProject(req.user.sub || req.user.userId, id, body);
    }

    @UseGuards(JwtAuthGuard)
    @Delete('projects/:id')
    async deleteProject(@Request() req: any, @Param('id') id: string) {
        return this.teachableService.deleteProject(req.user.sub || req.user.userId, id);
    }

    @UseGuards(JwtAuthGuard)
    @Post('projects/:id/share')
    async shareProject(@Request() req: any, @Param('id') id: string) {
        return this.teachableService.generateShareLink(req.user.sub || req.user.userId, id);
    }

    // ── API Deployment ──

    @UseGuards(JwtAuthGuard)
    @Post('deploy')
    async deployAsApi(@Request() req: any, @Body() body: any) {
        return this.teachableService.deployAsApi(req.user.sub || req.user.userId, body);
    }

    @UseGuards(JwtAuthGuard)
    @Get('apis')
    async listDeployedApis(@Request() req: any) {
        return this.teachableService.getUserApis(req.user.sub || req.user.userId);
    }

    @UseGuards(JwtAuthGuard)
    @Delete('apis/:id/revoke')
    async revokeApi(@Request() req: any, @Param('id') id: string) {
        return this.teachableService.revokeApiKey(req.user.sub || req.user.userId, id);
    }

    // ── Public Prediction Endpoint ──

    @Post('api/predict')
    async predict(
        @Headers('x-api-key') apiKey: string,
        @Body() body: { input: number[] },
    ) {
        if (!body || !body.input || !Array.isArray(body.input)) {
            throw new BadRequestException('Request body must be JSON with an "input" array of numbers. Make sure Content-Type is application/json.');
        }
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
