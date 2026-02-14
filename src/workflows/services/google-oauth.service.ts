import { Injectable, Logger, UnauthorizedException } from '@nestjs/common';
import { ConfigService } from '@nestjs/config';
import { InjectModel } from '@nestjs/mongoose';
import { Model } from 'mongoose';
import { google } from 'googleapis';
import { v4 as uuidv4 } from 'uuid';
import axios from 'axios';
import { User, UserDocument } from '../../users/schemas/user.schema';
import { EncryptionService } from '../../common/services/encryption.service';

/**
 * GoogleOAuthService
 * 
 * Manages Google OAuth 2.0 flow for accessing Google Sheets, Calendar, and Gmail.
 * 
 * **Features:**
 * - Complete OAuth flow with CSRF state validation
 * - Encrypted token storage in MongoDB
 * - Automatic token refresh
 * - n8n credential auto-creation
 * - Google Sheets listing
 * 
 * **Security:**
 * - All tokens are encrypted before storage
 * - State parameter prevents CSRF attacks
 * - Tokens are never logged
 * 
 * @see https://developers.google.com/identity/protocols/oauth2/web-server
 */
@Injectable()
export class GoogleOAuthService {
    private readonly logger = new Logger(GoogleOAuthService.name);
    private readonly oauth2Client;
    private readonly n8nUrl: string;
    private readonly n8nApiKey: string;
    private readonly redirectUri: string;

    // Temporary state storage (in production, use Redis)
    private stateStore = new Map<string, { userId: string; exp: number }>();

    constructor(
        private readonly configService: ConfigService,
        private readonly encryptionService: EncryptionService,
        @InjectModel(User.name) private readonly userModel: Model<UserDocument>,
    ) {
        const clientId = this.configService.get<string>('GOOGLE_CLIENT_ID');
        const clientSecret = this.configService.get<string>('GOOGLE_CLIENT_SECRET');
        this.redirectUri = this.configService.get<string>('GOOGLE_REDIRECT_URI');
        this.n8nUrl = this.configService.get<string>('NEXT_PUBLIC_N8N_URL') || 'http://localhost:5678';
        this.n8nApiKey = this.configService.get<string>('N8N_API_KEY');

        if (!clientId || !clientSecret || !this.redirectUri) {
            throw new Error('Missing Google OAuth environment variables (GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET, GOOGLE_REDIRECT_URI)');
        }

        // Initialize OAuth2 client
        this.oauth2Client = new google.auth.OAuth2(clientId, clientSecret, this.redirectUri);

        this.logger.log('GoogleOAuthService initialized');

        // Cleanup expired states every 10 minutes
        setInterval(() => this.cleanupExpiredStates(), 10 * 60 * 1000);
    }

    /**
     * Generate OAuth authorization URL
     * 
     * @param userId - User ID for state parameter
     * @returns Authorization URL to redirect user to
     */
    getAuthUrl(userId: string): string {
        // Generate CSRF state token
        const state = `${userId}:${uuidv4()}`;

        // Store state with 10-minute expiration
        this.stateStore.set(state, {
            userId,
            exp: Date.now() + 10 * 60 * 1000, // 10 minutes
        });

        const scopes = [
            'https://www.googleapis.com/auth/spreadsheets',
            'https://www.googleapis.com/auth/calendar',
            'https://www.googleapis.com/auth/gmail.send',
        ];

        const authUrl = this.oauth2Client.generateAuthUrl({
            access_type: 'offline', // Get refresh token
            scope: scopes,
            state,
            prompt: 'consent', // Force consent to get refresh token
        });

        this.logger.log(`Generated auth URL for user ${userId}`);
        return authUrl;
    }

    /**
     * Exchange authorization code for tokens
     * 
     * @param code - Authorization code from Google callback
     * @param state - State parameter for CSRF validation
     * @returns User ID
     * 
     * @throws UnauthorizedException if state is invalid or expired
     */
    async getTokensFromCode(code: string, state: string): Promise<string> {
        // Validate state (CSRF protection)
        const stateData = this.stateStore.get(state);
        if (!stateData) {
            throw new UnauthorizedException('Invalid or expired state parameter');
        }

        if (Date.now() > stateData.exp) {
            this.stateStore.delete(state);
            throw new UnauthorizedException('State parameter expired');
        }

        const { userId } = stateData;
        this.stateStore.delete(state); // Consume state

        try {
            // Exchange code for tokens
            const { tokens } = await this.oauth2Client.getToken(code);
            this.logger.log(`Successfully exchanged code for tokens (user: ${userId})`);

            // Encrypt tokens
            const encryptedAccessToken = this.encryptionService.encrypt(tokens.access_token);
            const encryptedRefreshToken = this.encryptionService.encrypt(tokens.refresh_token);

            // Create n8n credentials (Google Sheets + Gmail + Calendar)
            let sheetsCredId: string | undefined;
            let gmailCredId: string | undefined;
            let calendarCredId: string | undefined;

            try {
                sheetsCredId = await this.createN8nCredential(tokens, userId, 'googleSheetsOAuth2Api', 'Google Sheets');
            } catch (e) {
                this.logger.warn(`Sheets credential creation failed: ${e.message}`);
            }

            try {
                gmailCredId = await this.createN8nCredential(tokens, userId, 'gmailOAuth2', 'Gmail');
            } catch (e) {
                this.logger.warn(`Gmail credential creation failed: ${e.message}`);
            }

            try {
                calendarCredId = await this.createN8nCredential(tokens, userId, 'googleCalendarOAuth2Api', 'Google Calendar');
            } catch (e) {
                this.logger.warn(`Calendar credential creation failed: ${e.message}`);
            }

            // Save to user document
            const updateData: any = {
                googleTokens: {
                    accessToken: encryptedAccessToken,
                    refreshToken: encryptedRefreshToken,
                    expiryDate: tokens.expiry_date,
                    n8nCredentialId: sheetsCredId,
                },
            };

            if (sheetsCredId) {
                updateData.$set = updateData.$set || {};
                updateData.$set['n8nCredentials.googleSheetsOAuth2Api'] = sheetsCredId;
            }
            if (gmailCredId) {
                updateData.$set = updateData.$set || {};
                updateData.$set['n8nCredentials.gmailOAuth2'] = gmailCredId;
            }
            if (calendarCredId) {
                updateData.$set = updateData.$set || {};
                updateData.$set['n8nCredentials.googleCalendarOAuth2Api'] = calendarCredId;
            }

            await this.userModel.findByIdAndUpdate(userId, updateData);

            this.logger.log(`Google tokens & credentials saved for user ${userId}`);
            return userId;
        } catch (error) {
            this.logger.error(`Failed to exchange code for tokens: ${error.message}`, error.stack);
            throw new Error('Failed to complete OAuth flow');
        }
    }

    /**
     * Refresh access token using refresh token
     * 
     * @param userId - User ID
     * @returns New access token with expiry date
     * 
     * @throws Error if refresh fails
     */
    async refreshAccessToken(userId: string): Promise<{ accessToken: string; expiryDate: number }> {
        const user = await this.userModel.findById(userId);
        if (!user?.googleTokens) {
            throw new Error('User has no Google tokens');
        }

        try {
            // Decrypt refresh token
            const refreshToken = this.encryptionService.decrypt(user.googleTokens.refreshToken);

            this.oauth2Client.setCredentials({ refresh_token: refreshToken });
            const { credentials } = await this.oauth2Client.refreshAccessToken();

            this.logger.log(`Refreshed access token for user ${userId}`);

            // Encrypt and save new access token
            const encryptedAccessToken = this.encryptionService.encrypt(credentials.access_token);

            await this.userModel.findByIdAndUpdate(userId, {
                'googleTokens.accessToken': encryptedAccessToken,
                'googleTokens.expiryDate': credentials.expiry_date,
            });

            return {
                accessToken: credentials.access_token,
                expiryDate: credentials.expiry_date,
            };
        } catch (error) {
            this.logger.error(`Failed to refresh token for user ${userId}: ${error.message}`, error.stack);
            throw new Error('Failed to refresh Google access token. User may need to re-authenticate.');
        }
    }

    /**
     * Get valid access token (auto-refresh if expired)
     * 
     * @param userId - User ID
     * @returns Valid access token
     */
    async getValidAccessToken(userId: string): Promise<string> {
        const user = await this.userModel.findById(userId);
        if (!user?.googleTokens) {
            throw new Error('User has no Google tokens');
        }

        const now = Date.now();
        const expiryDate = user.googleTokens.expiryDate;

        // If token expires in < 5 minutes, refresh it
        if (expiryDate && now >= expiryDate - 5 * 60 * 1000) {
            this.logger.log(`Access token expired or expiring soon for user ${userId}, refreshing...`);
            const { accessToken } = await this.refreshAccessToken(userId);
            return accessToken;
        }

        // Token still valid, decrypt and return
        return this.encryptionService.decrypt(user.googleTokens.accessToken);
    }

    /**
     * List user's Google Spreadsheets
     * 
     * @param userId - User ID
     * @returns Array of spreadsheets with id and name
     */
    async listUserSpreadsheets(userId: string): Promise<Array<{ id: string; name: string }>> {
        const accessToken = await this.getValidAccessToken(userId);

        try {
            const drive = google.drive({ version: 'v3', auth: this.oauth2Client });
            this.oauth2Client.setCredentials({ access_token: accessToken });

            const response = await drive.files.list({
                q: "mimeType='application/vnd.google-apps.spreadsheet'",
                fields: 'files(id, name)',
                pageSize: 100,
                orderBy: 'modifiedTime desc',
            });

            const files = response.data.files || [];
            this.logger.log(`Found ${files.length} spreadsheets for user ${userId}`);

            return files.map(file => ({ id: file.id, name: file.name }));
        } catch (error) {
            this.logger.error(`Failed to list spreadsheets for user ${userId}: ${error.message}`, error.stack);
            throw new Error('Failed to fetch Google Spreadsheets');
        }
    }

    /**
     * Create n8n credential for Google OAuth
     * 
     * @param tokens - OAuth tokens from Google
     * @param userId - User ID for credential naming
     * @param type - n8n credential type
     * @param nameLabel - Label for the credential name
     * @returns n8n credential ID
     * 
     * @private
     */
    private async createN8nCredential(tokens: any, userId: string, type: string, nameLabel: string): Promise<string> {
        try {
            const clientId = this.configService.get<string>('GOOGLE_CLIENT_ID');
            const clientSecret = this.configService.get<string>('GOOGLE_CLIENT_SECRET');

            const credentialData = {
                name: `${nameLabel} - User ${userId.slice(-6)}`,
                type: type,
                data: {
                    clientId,
                    clientSecret,
                    serverUrl: '',
                    sendAdditionalBodyProperties: false,
                    additionalBodyProperties: {},
                    oauthTokenData: {
                        access_token: tokens.access_token,
                        refresh_token: tokens.refresh_token,
                        token_type: 'Bearer',
                        expiry_date: tokens.expiry_date,
                        scope: tokens.scope || '',
                    },
                },
            };

            const response = await axios.post(
                `${this.n8nUrl}/api/v1/credentials`,
                credentialData,
                {
                    headers: {
                        'X-N8N-API-KEY': this.n8nApiKey,
                        'Content-Type': 'application/json',
                    },
                },
            );

            const credentialId = response.data?.id || response.data?.data?.id;
            this.logger.log(`Created n8n credential ${credentialId} (type: ${type}) for user ${userId}`);
            return credentialId;
        } catch (error) {
            const responseData = error.response?.data;
            this.logger.error(
                `Failed to create n8n credential (${type}): ${error.message} | Response: ${JSON.stringify(responseData)}`,
                error.stack,
            );
            throw new Error(`Failed to create n8n credential ${type}`);
        }
    }

    /**
     * Disconnect Google account (remove tokens)
     * 
     * @param userId - User ID
     */
    async disconnect(userId: string): Promise<void> {
        await this.userModel.findByIdAndUpdate(userId, {
            $unset: { googleTokens: 1 },
        });
        this.logger.log(`Disconnected Google account for user ${userId}`);
    }

    /**
     * Create a new Google Spreadsheet and initialize with headers
     * 
     * @param userId - User ID
     * @param title - Title of the new spreadsheet
     * @param headers - Array of header names for the first row
     * @returns ID of the created spreadsheet
     */
    async createSpreadsheet(userId: string, title: string, headers: string[]): Promise<{ spreadsheetId: string; sheetName: string }> {
        const accessToken = await this.getValidAccessToken(userId);
        this.oauth2Client.setCredentials({ access_token: accessToken });

        try {
            const sheets = google.sheets({ version: 'v4', auth: this.oauth2Client });

            // 1. Create the spreadsheet
            const resource = {
                properties: {
                    title,
                },
            };

            const spreadsheet = await sheets.spreadsheets.create({
                requestBody: resource,
                fields: 'spreadsheetId,sheets.properties.title',
            });

            const spreadsheetId = spreadsheet.data.spreadsheetId;
            const sheetName = spreadsheet.data.sheets?.[0]?.properties?.title || 'Sheet1';

            this.logger.log(`Created new spreadsheet "${title}" (ID: ${spreadsheetId}, Sheet: ${sheetName}) for user ${userId}`);

            // 2. Initialize headers in the first row
            if (headers && headers.length > 0) {
                // Determine range using the actual sheet name. 
                // We wrap the sheet name in quotes if it contains spaces or special characters, but the API handles loose names mostly.
                // A safe way is to just use the name as returned.
                const range = `'${sheetName}'!A1`;

                await sheets.spreadsheets.values.update({
                    spreadsheetId,
                    range,
                    valueInputOption: 'RAW',
                    requestBody: {
                        values: [headers],
                    },
                });
                this.logger.log(`Initialized headers for spreadsheet ${spreadsheetId} on '${sheetName}': ${headers.join(', ')}`);
            }

            return { spreadsheetId, sheetName };
        } catch (error) {
            this.logger.error(`Failed to create spreadsheet for user ${userId}: ${error.message}`, error.stack);
            throw new Error('Failed to create Google Spreadsheet');
        }
    }

    /**
     * Cleanup expired state tokens
     * 
     * @private
     */
    private cleanupExpiredStates(): void {
        const now = Date.now();
        let count = 0;

        for (const [state, data] of this.stateStore.entries()) {
            if (now > data.exp) {
                this.stateStore.delete(state);
                count++;
            }
        }

        if (count > 0) {
            this.logger.debug(`Cleaned up ${count} expired state tokens`);
        }
    }
}
