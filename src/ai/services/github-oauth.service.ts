import { Injectable, Logger, UnauthorizedException } from '@nestjs/common';
import { ConfigService } from '@nestjs/config';
import { InjectModel } from '@nestjs/mongoose';
import { Model } from 'mongoose';
import axios from 'axios';
import { randomUUID } from 'crypto';
import { User, UserDocument } from '../../users/schemas/user.schema';
import { EncryptionService } from '../../common/services/encryption.service';

type OAuthStateValue = {
    userId: string;
    exp: number;
    returnTo?: string;
};

@Injectable()
export class GithubOAuthService {
    private readonly logger = new Logger(GithubOAuthService.name);
    private readonly stateStore = new Map<string, OAuthStateValue>();

    private readonly clientId: string;
    private readonly clientSecret: string;
    private readonly redirectUri: string;
    private readonly scopes: string;
    private readonly isConfigured: boolean;

    constructor(
        private readonly configService: ConfigService,
        private readonly encryptionService: EncryptionService,
        @InjectModel(User.name) private readonly userModel: Model<UserDocument>,
    ) {
        this.clientId =
            this.configService.get<string>('GITHUB_WORKFLOWS_CLIENT_ID')
            || this.configService.get<string>('GITHUB_CLIENT_ID')
            || '';
        this.clientSecret =
            this.configService.get<string>('GITHUB_WORKFLOWS_CLIENT_SECRET')
            || this.configService.get<string>('GITHUB_CLIENT_SECRET')
            || '';
        this.redirectUri =
            this.configService.get<string>('GITHUB_WORKFLOWS_REDIRECT_URI')
            || this.configService.get<string>('GITHUB_REDIRECT_URI')
            || '';
        this.scopes = this.configService.get<string>('GITHUB_OAUTH_SCOPES') || 'models:read';
        this.isConfigured = !!(this.clientId && this.clientSecret && this.redirectUri);

        if (!this.isConfigured) {
            this.logger.warn(
                'GitHub OAuth not fully configured. Set GITHUB_WORKFLOWS_CLIENT_ID, GITHUB_WORKFLOWS_CLIENT_SECRET, and GITHUB_WORKFLOWS_REDIRECT_URI (or fallback to shared GITHUB_* variables).',
            );
        }

        setInterval(() => this.cleanupExpiredStates(), 10 * 60 * 1000);
    }

    getAuthUrl(userId: string, returnTo?: string): string {
        this.ensureConfigured();

        const callbackPath = '/api/github-auth/callback';
        if (!this.redirectUri.includes(callbackPath)) {
            this.logger.warn(
                `GitHub OAuth redirect URI may be misconfigured for workflow AI OAuth. Expected callback path '${callbackPath}', got '${this.redirectUri}'.`,
            );
        }

        const state = `${userId}:${randomUUID()}`;
        this.stateStore.set(state, {
            userId,
            exp: Date.now() + 10 * 60 * 1000,
            returnTo,
        });

        const params = new URLSearchParams({
            client_id: this.clientId,
            redirect_uri: this.redirectUri,
            scope: this.scopes,
            state,
        });

        return `https://github.com/login/oauth/authorize?${params.toString()}`;
    }

    async exchangeCodeAndStore(code: string, state: string): Promise<{ userId: string; returnTo?: string }> {
        this.ensureConfigured();

        const stateData = this.stateStore.get(state);
        if (!stateData) {
            throw new UnauthorizedException('Invalid or expired state parameter');
        }
        if (Date.now() > stateData.exp) {
            this.stateStore.delete(state);
            throw new UnauthorizedException('State parameter expired');
        }

        this.stateStore.delete(state);

        const tokenResponse = await axios.post(
            'https://github.com/login/oauth/access_token',
            {
                client_id: this.clientId,
                client_secret: this.clientSecret,
                code,
                redirect_uri: this.redirectUri,
                state,
            },
            {
                headers: {
                    Accept: 'application/json',
                },
            },
        );

        const accessToken = String(tokenResponse.data?.access_token || '').trim();
        if (!accessToken) {
            this.logger.error(`GitHub OAuth token exchange failed: ${JSON.stringify(tokenResponse.data || {})}`);
            throw new Error('Failed to exchange GitHub authorization code');
        }

        const scope = String(tokenResponse.data?.scope || '');
        const tokenType = String(tokenResponse.data?.token_type || 'bearer');

        let login = '';
        try {
            const me = await axios.get('https://api.github.com/user', {
                headers: {
                    Authorization: `Bearer ${accessToken}`,
                    Accept: 'application/vnd.github+json',
                },
            });
            login = String(me.data?.login || '');
        } catch (error: any) {
            this.logger.warn(`GitHub OAuth: could not fetch user profile (${error?.message || error})`);
        }

        await this.userModel.findByIdAndUpdate(stateData.userId, {
            githubOAuth: {
                accessToken: this.encryptionService.encrypt(accessToken),
                tokenType,
                scope,
                login,
                connectedAt: new Date(),
                updatedAt: new Date(),
            },
        });

        return {
            userId: stateData.userId,
            returnTo: stateData.returnTo,
        };
    }

    async getConnectionStatus(userId: string): Promise<{ connected: boolean; login?: string; scope?: string }> {
        const user = await this.userModel.findById(userId).lean();
        const oauth = (user as any)?.githubOAuth;
        if (!oauth?.accessToken) {
            return { connected: false };
        }

        return {
            connected: true,
            login: oauth?.login || undefined,
            scope: oauth?.scope || undefined,
        };
    }

    async disconnect(userId: string): Promise<void> {
        await this.userModel.findByIdAndUpdate(userId, {
            $unset: {
                githubOAuth: 1,
            },
        });
    }

    async getAccessTokenForUser(userId: string): Promise<string | null> {
        const user = await this.userModel.findById(userId).lean();
        const encrypted = (user as any)?.githubOAuth?.accessToken;
        if (!encrypted) {
            return null;
        }

        try {
            return this.encryptionService.decrypt(String(encrypted));
        } catch (error: any) {
            this.logger.error(`Failed to decrypt GitHub OAuth token for user ${userId}: ${error?.message || error}`);
            return null;
        }
    }

    private cleanupExpiredStates(): void {
        const now = Date.now();
        for (const [key, value] of this.stateStore.entries()) {
            if (value.exp <= now) {
                this.stateStore.delete(key);
            }
        }
    }

    private ensureConfigured(): void {
        if (!this.isConfigured) {
            throw new Error(
                'GitHub OAuth is not configured. Set GITHUB_WORKFLOWS_CLIENT_ID, GITHUB_WORKFLOWS_CLIENT_SECRET, and GITHUB_WORKFLOWS_REDIRECT_URI.',
            );
        }
    }
}
