import { Injectable, Logger } from '@nestjs/common';
import { InjectModel } from '@nestjs/mongoose';
import { Model } from 'mongoose';
import { ConfigService } from '@nestjs/config';
import { EditorSession, EditorSessionDocument } from '../schemas/editor-session.schema';
import * as jwt from 'jsonwebtoken';

/**
 * Service for managing n8n editor sessions.
 * Creates, validates, and revokes JWT-based session tokens
 * that authorize iframe access to specific workflows.
 */
@Injectable()
export class EditorSessionService {
  private readonly logger = new Logger(EditorSessionService.name);
  private cachedN8nCookie: string | null = null;
  private cookieExpiry: number = 0;

  constructor(
    @InjectModel(EditorSession.name) private sessionModel: Model<EditorSessionDocument>,
    private configService: ConfigService,
  ) {}

  /**
   * Create an editor session for a user.
   * Returns a signed JWT session token and its expiration date.
   * @param userId - The authenticated user's ID
   * @param workflowIds - n8n workflow IDs the user is allowed to access
   * @param ipAddress - Client IP address (for audit logging)
   * @param userAgent - Client User-Agent (for audit logging)
   */
  async createSession(
    userId: string,
    workflowIds: string[],
    ipAddress?: string,
    userAgent?: string,
  ): Promise<{ sessionToken: string; expiresAt: Date }> {
    const sessionToken = this.generateSessionToken(userId, workflowIds);
    const n8nAuthCookie = await this.getN8nAuthCookie();

    // Session expires in 24 hours
    const expiresAt = new Date();
    expiresAt.setHours(expiresAt.getHours() + 24);

    await this.sessionModel.create({
      userId,
      sessionToken,
      expiresAt,
      allowedWorkflowIds: workflowIds,
      isRevoked: false,
      ipAddress,
      userAgent,
      n8nAuthCookie: n8nAuthCookie || undefined,
    });

    this.logger.log(`Editor session created for user ${userId} (${workflowIds.length} workflows)`);
    return { sessionToken, expiresAt };
  }

  /**
   * Validate a session token.
   * Verifies the JWT signature, checks the DB for revocation/expiry.
   * @param sessionToken - The JWT session token to validate
   * @returns User info and allowed workflow IDs, or null if invalid
   */
  async validateSession(
    sessionToken: string,
  ): Promise<{ userId: string; allowedWorkflowIds: string[]; n8nAuthCookie?: string } | null> {
    try {
      // 1. Verify JWT signature
      const secret = this.configService.get<string>('JWT_SECRET');
      if (!secret) {
        this.logger.error('JWT_SECRET not configured');
        return null;
      }

      jwt.verify(sessionToken, secret);

      // 2. Check DB for active, non-revoked session
      const session = await this.sessionModel.findOne({
        sessionToken,
        isRevoked: false,
        expiresAt: { $gt: new Date() },
      });

      if (!session) {
        this.logger.warn('Session not found or expired/revoked');
        return null;
      }

      return {
        userId: session.userId,
        allowedWorkflowIds: session.allowedWorkflowIds,
        n8nAuthCookie: session.n8nAuthCookie,
      };
    } catch (error: unknown) {
      const message = error instanceof Error ? error.message : 'Unknown error';
      this.logger.warn(`Session validation failed: ${message}`);
      return null;
    }
  }

  /**
   * Revoke a session token (manual logout from editor).
   * @param sessionToken - The session token to revoke
   */
  async revokeSession(sessionToken: string): Promise<void> {
    await this.sessionModel.updateOne(
      { sessionToken },
      { isRevoked: true },
    );
    this.logger.log('Editor session revoked');
  }

  /**
   * Add a workflow to all active sessions for a user.
   * @param userId - The user's ID
   * @param workflowId - The workflow ID to add
   */
  async addWorkflowToUserSessions(userId: string, workflowId: string): Promise<number> {
    const result = await this.sessionModel.updateMany(
      { userId, isRevoked: false, expiresAt: { $gt: new Date() } },
      { $addToSet: { allowedWorkflowIds: workflowId } },
    );
    if (result.modifiedCount > 0) {
      this.logger.log(`Added workflow ${workflowId} to ${result.modifiedCount} session(s) for user ${userId}`);
    }
    return result.modifiedCount;
  }

  /**
   * Delete expired sessions from the database.
   * Note: MongoDB TTL index handles this automatically, but this
   * can be called for immediate cleanup if needed.
   * @returns Number of deleted sessions
   */
  async cleanupExpiredSessions(): Promise<number> {
    const result = await this.sessionModel.deleteMany({
      $or: [
        { expiresAt: { $lt: new Date() } },
        { isRevoked: true },
      ],
    });
    return result.deletedCount;
  }

  /**
   * Get all active sessions for a user.
   * @param userId - The user's ID
   */
  async getUserSessions(userId: string): Promise<EditorSession[]> {
    return this.sessionModel.find({
      userId,
      isRevoked: false,
      expiresAt: { $gt: new Date() },
    }).sort({ createdAt: -1 }).exec();
  }

  /**
   * Fetches the n8n-auth cookie by logging in as the n8n admin.
   * Caches the cookie in memory to avoid repeated logins.
   */
  async getN8nAuthCookie(): Promise<string | null> {
    const email = this.configService.get<string>('N8N_ADMIN_EMAIL');
    const password = this.configService.get<string>('N8N_ADMIN_PASSWORD');
    
    // If no credentials are provided, return null (fallback to normal behavior)
    if (!email || !password) return null;

    // Return cached cookie if it is still valid (cache for 12 hours)
    if (this.cachedN8nCookie && Date.now() < this.cookieExpiry) {
      return this.cachedN8nCookie;
    }

    try {
      const n8nUrl = this.configService.get<string>('N8N_URL') || 'http://localhost:5678/api/v1';
      // Strip /api/v1 to get the base URL
      const baseUrl = n8nUrl.replace(/\/api\/v1\/?$/, '');

      const response = await fetch(`${baseUrl}/rest/login`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ emailOrLdapLoginId: email, password }),
      });

      if (!response.ok) {
        this.logger.error(`n8n login failed with status ${response.status}`);
        return null;
      }

      // In fetch, headers.get('set-cookie') returns a comma-separated string of cookies
      const setCookieHeader = response.headers.get('set-cookie');
      if (!setCookieHeader) return null;

      // Extract the n8n-auth cookie
      const match = setCookieHeader.match(/n8n-auth=([^;]+)/);
      if (match && match[1]) {
        this.cachedN8nCookie = match[1];
        // Cache for 5 minutes instead of 12 hours to recover from n8n restarts quickly
        this.cookieExpiry = Date.now() + 5 * 60 * 1000;
        return this.cachedN8nCookie;
      }

      return null;
    } catch (error: any) {
      this.logger.error(`Failed to fetch n8n cookie: ${error.message}`);
      return null;
    }
  }

  async persistN8nAuthCookieForSession(sessionToken: string, n8nAuthCookie: string): Promise<void> {
    if (!sessionToken || !n8nAuthCookie) return;
    await this.sessionModel.updateOne(
      { sessionToken },
      { $set: { n8nAuthCookie } },
    );
  }

  /**
   * Generate a signed JWT session token.
   * @param userId - The user's ID
   * @param workflowIds - Allowed n8n workflow IDs
   */
  private generateSessionToken(userId: string, workflowIds: string[]): string {
    const secret = this.configService.get<string>('JWT_SECRET');
    if (!secret) {
      throw new Error('JWT_SECRET is not configured');
    }

    const payload = {
      userId,
      workflowIds,
      type: 'editor_session',
      jti: Math.random().toString(36).substring(7) + Date.now().toString(36),
    };

    return jwt.sign(payload, secret, { expiresIn: '24h' });
  }
}
