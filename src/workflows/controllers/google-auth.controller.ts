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
import { GoogleOAuthService } from '../services/google-oauth.service';

/**
 * GoogleAuthController
 * 
 * Manages Google OAuth flow endpoints
 * 
 * **Endpoints:**
 * - GET /api/google-auth/authorize - Start OAuth flow
 * - GET /api/google-auth/callback - Handle Google callback
 * - GET /api/google-auth/spreadsheets - List user's spreadsheets
 * - GET /api/google-auth/status - Check connection status
 * - POST /api/google-auth/disconnect - Remove Google tokens
 * 
 * **Security:**
 * - All endpoints except callback require JWT authentication
 * - State parameter prevents CSRF attacks
 * - Tokens are encrypted before storage
 */
@Controller('google-auth')
export class GoogleAuthController {
    private readonly logger = new Logger(GoogleAuthController.name);

    constructor(private readonly googleOAuthService: GoogleOAuthService) { }

    /**
     * Initiate Google OAuth flow
     * Returns the authorization URL for the client to redirect to
     */
    @Get('authorize')
    @UseGuards(JwtAuthGuard)
    async authorize(@Req() req): Promise<{ authUrl: string }> {
        try {
            const userId = req.user.userId;
            this.logger.log(`User ${userId} initiating Google OAuth`);

            const authUrl = await this.googleOAuthService.getAuthUrl(userId);

            // Return the URL as JSON instead of redirecting
            return { authUrl };
        } catch (error) {
            this.logger.error(`Failed to generate auth URL: ${error.message}`);
            throw new HttpException(
                'Failed to initiate OAuth',
                HttpStatus.INTERNAL_SERVER_ERROR,
            );
        }
    }

    /**
     * Handle Google OAuth callback
     * 
     * @param code - Authorization code from Google
     * @param state - CSRF state token
     * @param res - Response to redirect
     * 
     * @example
     * GET /api/google-auth/callback?code=xxx&state=yyy
     * Redirects to: http://localhost:3000/dashboard/workflows/new?google_connected=true
     */
    @Get('callback')
    async callback(
        @Query('code') code: string,
        @Query('state') state: string,
        @Res() res: Response,
    ) {
        if (!code || !state) {
            this.logger.warn('Missing code or state in callback');
            return res.redirect(`${this.getFrontendUrl()}/dashboard/workflows/new?error=missing_params`);
        }

        try {
            const userId = await this.googleOAuthService.getTokensFromCode(code, state);
            this.logger.log(`Google OAuth completed for user ${userId}`);

            // Redirect to frontend with success — step=3 keeps the wizard on the right step
            return res.redirect(`${this.getFrontendUrl()}/dashboard/workflows/new?google_connected=true&step=3`);
        } catch (error) {
            this.logger.error(`OAuth callback failed: ${error.message}`, error.stack);
            return res.redirect(`${this.getFrontendUrl()}/dashboard/workflows/new?error=oauth_failed`);
        }
    }

    /**
     * List user's Google Spreadsheets
     * 
     * @param req - Request with authenticated user
     * @returns Array of spreadsheets
     * 
     * @example
     * GET /api/google-auth/spreadsheets
     * Response: [{ id: "1abc", name: "My Sheet" }]
     */
    @Get('spreadsheets')
    @UseGuards(JwtAuthGuard)
    async listSpreadsheets(@Req() req: any) {
        const userId = req.user.userId;
        this.logger.log(`Fetching spreadsheets for user ${userId}`);

        try {
            const spreadsheets = await this.googleOAuthService.listUserSpreadsheets(userId);
            return { spreadsheets };
        } catch (error) {
            this.logger.error(`Failed to fetch spreadsheets: ${error.message}`, error.stack);
            throw new HttpException(
                error.message || 'Failed to fetch Google Spreadsheets',
                HttpStatus.INTERNAL_SERVER_ERROR,
            );
        }
    }

    /**
     * Check Google connection status
     * 
     * @param req - Request with authenticated user
     * @returns Connection status with n8n credential ID
     * 
     * @example
     * GET /api/google-auth/status
     * Response: { connected: true, credentialId: "123" }
     */
    @Get('status')
    @UseGuards(JwtAuthGuard)
    async getStatus(@Req() req: any) {
        const userId = req.user.userId;

        try {
            // Simple check: try to get spreadsheets (will fail if not connected)
            await this.googleOAuthService.listUserSpreadsheets(userId);

            // If we got here, user is connected
            return { connected: true };
        } catch (error) {
            return { connected: false };
        }
    }

    /**
     * Disconnect Google account
     * 
     * @param req - Request with authenticated user
     * @returns Success message
     * 
     * @example
     * POST /api/google-auth/disconnect
     * Response: { message: "Google account disconnected" }
     */
    @Post('disconnect')
    @UseGuards(JwtAuthGuard)
    async disconnect(@Req() req: any) {
        const userId = req.user.userId;
        this.logger.log(`Disconnecting Google account for user ${userId}`);

        try {
            await this.googleOAuthService.disconnect(userId);
            return { message: 'Google account disconnected successfully' };
        } catch (error) {
            this.logger.error(`Failed to disconnect: ${error.message}`, error.stack);
            throw new HttpException('Failed to disconnect Google account', HttpStatus.INTERNAL_SERVER_ERROR);
        }
    }

    /**
     * Get frontend URL from environment
     * 
     * @private
     */
    private getFrontendUrl(): string {
        return process.env.FRONTEND_URL || 'http://localhost:3000';
    }
}
