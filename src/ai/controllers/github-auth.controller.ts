import {
    Controller,
    Get,
    Post,
    Query,
    Req,
    Res,
    UseGuards,
    Logger,
    HttpException,
    HttpStatus,
} from '@nestjs/common';
import { Response } from 'express';
import { JwtAuthGuard } from '../../auth/guards/jwt-auth.guard';
import { GithubOAuthService } from '../services/github-oauth.service';

@Controller('github-auth')
export class GithubAuthController {
    private readonly logger = new Logger(GithubAuthController.name);

    constructor(private readonly githubOAuthService: GithubOAuthService) {}

    @Get('authorize')
    @UseGuards(JwtAuthGuard)
    async authorize(
        @Req() req,
        @Query('returnTo') returnTo?: string,
    ): Promise<{ authUrl: string }> {
        try {
            const userId = req?.user?.userId;
            if (!userId) {
                throw new HttpException('User not authenticated', HttpStatus.UNAUTHORIZED);
            }

            const authUrl = this.githubOAuthService.getAuthUrl(userId, returnTo);
            return { authUrl };
        } catch (error: any) {
            this.logger.error(`Failed to generate GitHub auth URL: ${error?.message || error}`);
            if (error instanceof HttpException) {
                throw error;
            }
            throw new HttpException('Failed to initiate GitHub OAuth', HttpStatus.INTERNAL_SERVER_ERROR);
        }
    }

    @Get('callback')
    async callback(
        @Query('code') code: string,
        @Query('state') state: string,
        @Res() res: Response,
    ) {
        if (!code || !state) {
            return res.redirect(`${this.getFrontendUrl()}/dashboard/workflows/ai?error=github_oauth_missing_params`);
        }

        try {
            const result = await this.githubOAuthService.exchangeCodeAndStore(code, state);
            const returnTo = this.normalizeReturnTo(result.returnTo);
            return res.redirect(`${this.getFrontendUrl()}${returnTo}${returnTo.includes('?') ? '&' : '?'}github_connected=true`);
        } catch (error: any) {
            this.logger.error(`GitHub OAuth callback failed: ${error?.message || error}`);
            return res.redirect(`${this.getFrontendUrl()}/dashboard/workflows/ai?error=github_oauth_failed`);
        }
    }

    @Get('status')
    @UseGuards(JwtAuthGuard)
    async getStatus(@Req() req: any) {
        const userId = req?.user?.userId;
        if (!userId) {
            throw new HttpException('User not authenticated', HttpStatus.UNAUTHORIZED);
        }
        return this.githubOAuthService.getConnectionStatus(userId);
    }

    @Post('disconnect')
    @UseGuards(JwtAuthGuard)
    async disconnect(@Req() req: any) {
        const userId = req?.user?.userId;
        if (!userId) {
            throw new HttpException('User not authenticated', HttpStatus.UNAUTHORIZED);
        }

        await this.githubOAuthService.disconnect(userId);
        return { message: 'GitHub account disconnected successfully' };
    }

    private getFrontendUrl(): string {
        return process.env.FRONTEND_URL || 'http://localhost:3000';
    }

    private normalizeReturnTo(returnTo?: string): string {
        const fallback = '/dashboard/workflows/ai';
        const raw = (returnTo || '').trim();
        if (!raw || !raw.startsWith('/')) {
            return fallback;
        }
        if (raw.startsWith('//') || raw.startsWith('/\\')) {
            return fallback;
        }
        return raw;
    }
}
