import {
  Controller,
  Post,
  Get,
  Body,
  Query,
  Req,
  UseGuards,
  Ip,
  Headers,
  BadRequestException,
  Logger,
  Res,
} from '@nestjs/common';
import { Response } from 'express';
import {
  ApiTags,
  ApiOperation,
  ApiResponse,
  ApiBearerAuth,
  ApiQuery,
  ApiBody,
} from '@nestjs/swagger';
import { JwtAuthGuard } from '../../auth/guards/jwt-auth.guard';
import { EditorSessionService } from '../services/editor-session.service';
import { WorkflowsService } from '../workflows.service';
import { CreateEditorSessionDto } from '../dto/create-editor-session.dto';
import { ConfigService } from '@nestjs/config';

/**
 * Controller for managing n8n editor sessions.
 * Provides endpoints for creating, validating, and revoking
 * session tokens used to authenticate iframe access to n8n.
 */
@ApiTags('Editor')
@Controller('editor')
export class EditorController {
  private readonly logger = new Logger(EditorController.name);

  constructor(
    private readonly editorSessionService: EditorSessionService,
    private readonly workflowsService: WorkflowsService,
    private readonly configService: ConfigService,
  ) {}

  /**
   * Create an editor session for a specific workflow.
   * Returns an iframe URL with an embedded session token.
   */
  @Post('session')
  @UseGuards(JwtAuthGuard)
  @ApiBearerAuth('JWT')
  @ApiOperation({
    summary: 'Create editor session for a workflow',
    description: 'Generates a session token and returns an iframe URL to embed the n8n editor for the specified workflow.',
  })
  @ApiBody({ type: CreateEditorSessionDto })
  @ApiResponse({
    status: 201,
    description: 'Editor session created',
    schema: {
      example: {
        success: true,
        iframeUrl: 'https://your-ngrok-domain.ngrok-free.dev/workflow/abc123?sessionToken=eyJ...',
        sessionToken: 'eyJ...',
        expiresAt: '2026-03-26T12:00:00.000Z',
      },
    },
  })
  @ApiResponse({ status: 400, description: 'Workflow not found or access denied' })
  async createEditorSession(
    @Body() body: CreateEditorSessionDto,
    @Req() req: any,
    @Ip() ipAddress: string,
    @Headers('user-agent') userAgent: string,
  ) {
    const userId = req.user.userId;

    // Verify user owns this workflow
    const workflow = await this.workflowsService.findOne(body.workflowId, userId);
    if (!workflow) {
      throw new BadRequestException('Workflow not found or access denied');
    }

    if (!workflow.n8nWorkflowId) {
      throw new BadRequestException('Workflow has no n8n deployment');
    }

    // Create session scoped to this workflow's n8n ID
    const session = await this.editorSessionService.createSession(
      userId,
      [workflow.n8nWorkflowId],
      ipAddress,
      userAgent,
    );

    const editorBaseUrl = this.getEditorBaseUrl();
    const iframeUrl = `${editorBaseUrl}/workflow/${workflow.n8nWorkflowId}?sessionToken=${encodeURIComponent(session.sessionToken)}&pcWorkflowId=${encodeURIComponent(workflow.n8nWorkflowId)}&pcTs=${Date.now()}`;

    this.logger.log(`Editor session created for workflow ${body.workflowId} (n8n: ${workflow.n8nWorkflowId})`);

    return {
      success: true,
      iframeUrl,
      sessionToken: session.sessionToken,
      expiresAt: session.expiresAt,
    };
  }

  /**
   * Create an editor session for ALL of the user's workflows.
   * Used for the workflow list/dashboard view in n8n.
   */
  @Post('session/all')
  @UseGuards(JwtAuthGuard)
  @ApiBearerAuth('JWT')
  @ApiOperation({
    summary: 'Create editor session for all user workflows',
    description: 'Generates a session token granting access to all workflows owned by the authenticated user.',
  })
  @ApiResponse({
    status: 201,
    description: 'Editor session created for all workflows',
    schema: {
      example: {
        success: true,
        iframeUrl: 'https://your-ngrok-domain.ngrok-free.dev/?sessionToken=eyJ...',
        sessionToken: 'eyJ...',
        expiresAt: '2026-03-26T12:00:00.000Z',
        workflowCount: 5,
      },
    },
  })
  async createAllWorkflowsSession(
    @Req() req: any,
    @Ip() ipAddress: string,
    @Headers('user-agent') userAgent: string,
  ) {
    void req;
    void ipAddress;
    void userAgent;
    throw new BadRequestException('Global editor sessions are disabled. Create a session for a specific workflow only.');
  }

  /**
   * Validate a session token.
   * Called by the nginx proxy (auth_request) — no JWT auth guard needed.
   */
  @Get('session/validate')
  @ApiOperation({
    summary: 'Validate an editor session token',
    description: 'Verifies a session token and returns the associated user and allowed workflow IDs. Called by nginx auth_request.',
  })
  @ApiQuery({ name: 'token', required: true, description: 'Session token to validate' })
  @ApiResponse({
    status: 200,
    description: 'Validation result',
    schema: {
      example: {
        valid: true,
        userId: '65c123...',
        allowedWorkflowIds: ['abc123'],
      },
    },
  })
  async validateSession(
    @Query('token') token: string,
    @Headers('X-Pc-Session-Token') tokenFromHeader: string,
    @Headers('x-pc-session-token') tokenFromHeaderLower: string,
    @Headers('X-Original-URI') originalUri: string,
    @Headers('x-original-uri') originalUriLower: string,
    @Res({ passthrough: true }) res: Response,
  ) {
    token = token || tokenFromHeader || tokenFromHeaderLower;
    originalUri = originalUri || originalUriLower;
    if (!token) {
      res.status(401);
      return { valid: false, error: 'No token provided' };
    }

    const session = await this.editorSessionService.validateSession(token);

    if (!session) {
      res.status(401);
      return { valid: false, error: 'Invalid or expired session' };
    }

    // Propagate the session token back as a header so nginx can capture it
    // via auth_request_set and set the pc_session cookie on the iframe's origin
    res.setHeader('X-Pc-Session-Token', token);
    const primaryWorkflowId = session.allowedWorkflowIds?.[0] || '';
    if (primaryWorkflowId) {
      res.setHeader('X-Pc-Allowed-Workflow', primaryWorkflowId);
      // Always expose a deterministic redirect target for nginx route guards.
      res.setHeader('X-Pc-Redirect-Workflow', primaryWorkflowId);
    }

    // Verify URI isolation: restrict access to non-allowed workflows
    if (originalUri && session.allowedWorkflowIds && session.allowedWorkflowIds.length > 0) {
      const normalizedPath = originalUri.split('?')[0].replace(/\/+$/, '') || '/';

      // If user attempts to open workflow listing routes, ask nginx to redirect
      // back to the scoped workflow editor.
      if (
        primaryWorkflowId &&
        (normalizedPath === '/' ||
          normalizedPath === '/home' ||
          normalizedPath === '/home/workflows' ||
          normalizedPath === '/workflow' ||
          normalizedPath === '/workflows')
      ) {
        res.setHeader('X-Pc-Redirect-Workflow', primaryWorkflowId);
      }

      // Block list endpoints to prevent seeing all workflows in embedded mode.
      if (normalizedPath === '/rest/workflows') {
        this.logger.warn(`User ${session.userId} attempted to access blocked workflow list endpoint`);
        res.status(403);
        return { valid: false, error: 'Workflow list access is blocked in embedded mode' };
      }

      // 2. Check access to specific workflow
      const workflowMatch = normalizedPath.match(/\/(?:workflow|rest\/workflows)\/([a-zA-Z0-9_\-]+)/);
      if (workflowMatch && workflowMatch[1]) {
        const requestedId = workflowMatch[1];
        if (requestedId === 'new') {
          if (primaryWorkflowId) {
            res.setHeader('X-Pc-Redirect-Workflow', primaryWorkflowId);
            return {
              valid: true,
              userId: session.userId,
              allowedWorkflowIds: session.allowedWorkflowIds,
            };
          }
          res.status(403);
          return { valid: false, error: 'Creating new workflows is blocked in embedded mode' };
        }
        // If the requested workflow ID is not in the allowed list, deny access
        if (!session.allowedWorkflowIds.includes(requestedId)) {
          this.logger.warn(`User ${session.userId} attempted to access unauthorized workflow ${requestedId}; redirecting to ${primaryWorkflowId}`);
          if (primaryWorkflowId) {
            res.setHeader('X-Pc-Redirect-Workflow', primaryWorkflowId);
            return {
              valid: true,
              userId: session.userId,
              allowedWorkflowIds: session.allowedWorkflowIds,
            };
          }
          res.status(403);
          return { valid: false, error: 'Access denied to this workflow' };
        }
      }
    }

    // Try to attach the n8n auto-login cookie so Nginx can proxy it to the iframe
    let n8nCookie = session.n8nAuthCookie || null;
    if (!n8nCookie) {
      n8nCookie = await this.editorSessionService.getN8nAuthCookie();
      if (n8nCookie) {
        await this.editorSessionService.persistN8nAuthCookieForSession(token, n8nCookie);
      }
    }
    if (n8nCookie) {
      this.logger.debug(`Found n8n auth cookie: ${n8nCookie.substring(0, 20)}...`);
      res.setHeader('X-Pc-Auth', n8nCookie);
      res.setHeader('X-Pc-Auth-Cookie', n8nCookie);
      res.setHeader('X-N8n-Auth-Cookie', n8nCookie);
    } else {
      this.logger.error('Failed to retrieve n8n auth cookie from n8n admin login');
      res.status(401);
      return { valid: false, error: 'Unable to establish n8n admin auto-login session' };
    }

    return {
      valid: true,
      userId: session.userId,
      allowedWorkflowIds: session.allowedWorkflowIds,
    };
  }

  /**
   * Revoke an editor session (logout from editor).
   */
  @Post('session/revoke')
  @UseGuards(JwtAuthGuard)
  @ApiBearerAuth('JWT')
  @ApiOperation({
    summary: 'Revoke an editor session',
    description: 'Marks a session token as revoked so it can no longer be used.',
  })
  @ApiBody({
    schema: {
      type: 'object',
      properties: {
        sessionToken: { type: 'string', description: 'The session token to revoke' },
      },
      required: ['sessionToken'],
    },
  })
  @ApiResponse({ status: 200, description: 'Session revoked' })
  async revokeSession(@Body() body: { sessionToken: string }) {
    if (!body.sessionToken) {
      throw new BadRequestException('sessionToken is required');
    }

    await this.editorSessionService.revokeSession(body.sessionToken);

    return { success: true, message: 'Session revoked' };
  }

  private getEditorBaseUrl(): string {
    const embedUrl = this.configService.get<string>('N8N_EMBED_URL');
    if (embedUrl) {
      return embedUrl.replace(/\/$/, '');
    }

    const ngrokDomain = this.configService.get<string>('NGROK_DOMAIN');
    if (ngrokDomain) {
      const normalizedDomain = ngrokDomain.replace(/^https?:\/\//, '').replace(/\/$/, '');
      return `https://${normalizedDomain}`;
    }

    const configuredEditorUrl = this.configService.get<string>('N8N_EDITOR_URL');
    if (configuredEditorUrl) {
      return configuredEditorUrl.replace(/\/$/, '');
    }

    return 'http://localhost:5679';
  }
}
