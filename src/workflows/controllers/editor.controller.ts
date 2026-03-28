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
        iframeUrl: 'http://localhost:5678/workflow/abc123',
        n8nAuthCookie: 'eyJ...',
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

    // Build n8n iframe URL pointing to Nginx proxy solely to bypass X-Frame-Options
    const n8nUrl = this.configService.get<string>('N8N_EDITOR_URL') || 'http://localhost:5679';

    const iframeUrl = `${n8nUrl}/workflow/${workflow.n8nWorkflowId}`;
    
    // Get n8n-auth cookie to pass to frontend
    const n8nAuthCookie = await this.editorSessionService.getN8nAuthCookie();

    this.logger.log(`Editor session created for workflow ${body.workflowId} (n8n: ${workflow.n8nWorkflowId})`);

    return {
      success: true,
      iframeUrl,
      n8nAuthCookie,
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
        iframeUrl: 'http://localhost:5678/',
        n8nAuthCookie: 'eyJ...',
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
    const userId = req.user.userId;

    // Get all user's n8n workflow IDs
    const workflows = await this.workflowsService.findAll(userId);
    const n8nWorkflowIds = workflows
      .filter((w: any) => w.n8nWorkflowId)
      .map((w: any) => w.n8nWorkflowId);

    const session = await this.editorSessionService.createSession(
      userId,
      n8nWorkflowIds,
      ipAddress,
      userAgent,
    );

    const n8nUrl = this.configService.get<string>('N8N_EDITOR_URL') || 'http://localhost:5679';

    const iframeUrl = `${n8nUrl}/`;

    // Get n8n-auth cookie to pass to frontend
    const n8nAuthCookie = await this.editorSessionService.getN8nAuthCookie();

    return {
      success: true,
      iframeUrl,
      n8nAuthCookie,
      sessionToken: session.sessionToken,
      expiresAt: session.expiresAt,
      workflowCount: n8nWorkflowIds.length,
    };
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
    @Headers('X-Original-URI') originalUri: string,
    @Res({ passthrough: true }) res: Response,
  ) {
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

    // Verify URI isolation: restrict access to non-allowed workflows
    if (originalUri && session.allowedWorkflowIds && session.allowedWorkflowIds.length > 0) {
      // 2. Check access to specific workflow
      const workflowMatch = originalUri.match(/\/(?:workflow|rest\/workflows)\/([a-zA-Z0-9_\-]+)/);
      if (workflowMatch && workflowMatch[1] && workflowMatch[1] !== 'new') {
        const requestedId = workflowMatch[1];
        // If the requested workflow ID is not in the allowed list, deny access
        if (!session.allowedWorkflowIds.includes(requestedId)) {
          this.logger.warn(`User ${session.userId} attempted to access unauthorized workflow ${requestedId}`);
          res.status(403);
          return { valid: false, error: 'Access denied to this workflow' };
        }
      }
    }

    // Try to attach the n8n auto-login cookie so Nginx can proxy it to the iframe
    const n8nCookie = await this.editorSessionService.getN8nAuthCookie();
    if (n8nCookie) {
      this.logger.debug(`Found n8n auth cookie: ${n8nCookie.substring(0, 20)}...`);
      res.setHeader('X-N8n-Auth-Cookie', n8nCookie);
    } else {
      this.logger.warn('Failed to retrieve n8n auth cookie');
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
}
