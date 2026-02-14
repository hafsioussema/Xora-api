import {
    Controller,
    Get,
    Post,
    Delete,
    Patch,
    Body,
    Param,
    Query,
    UseGuards,
    Request,
} from '@nestjs/common';
import { ApiTags, ApiOperation, ApiResponse, ApiBearerAuth, ApiParam, ApiQuery } from '@nestjs/swagger';
import { WorkflowsService } from './workflows.service';
import { N8nService } from './services/n8n.service';
import { CreateWorkflowDto } from './dto/create-workflow.dto';
import { JwtAuthGuard } from '../auth/guards/jwt-auth.guard';

@ApiTags('Workflows')
@Controller('workflows')
@UseGuards(JwtAuthGuard)
export class WorkflowsController {
    constructor(
        private readonly workflowsService: WorkflowsService,
        private readonly n8nService: N8nService,
    ) { }

    // ════════════════════════════════════════════════════
    //  CRUD
    // ════════════════════════════════════════════════════

    @Post()
    @ApiBearerAuth('JWT')
    @ApiOperation({ summary: 'Create a new workflow and deploy to n8n' })
    @ApiResponse({ status: 201, description: 'Workflow created and deployed' })
    create(@Body() createWorkflowDto: CreateWorkflowDto, @Request() req) {
        return this.workflowsService.create(createWorkflowDto, req.user.userId);
    }

    @Get()
    @ApiBearerAuth('JWT')
    @ApiOperation({ summary: 'List all workflows for the authenticated user' })
    @ApiResponse({ status: 200, description: 'Array of user workflows' })
    findAll(@Request() req) {
        return this.workflowsService.findAll(req.user.userId);
    }

    @Get('templates')
    @ApiOperation({ summary: 'Get available workflow templates' })
    @ApiResponse({ status: 200, description: 'Template configuration' })
    getTemplates() {
        return this.n8nService.getAvailableTemplates();
    }

    @Get(':id')
    @ApiBearerAuth('JWT')
    @ApiOperation({ summary: 'Get a single workflow by ID' })
    @ApiParam({ name: 'id', description: 'MongoDB Workflow ID' })
    @ApiResponse({ status: 200, description: 'Workflow details' })
    findOne(@Param('id') id: string, @Request() req) {
        return this.workflowsService.findOne(id, req.user.userId);
    }

    @Delete(':id')
    @ApiBearerAuth('JWT')
    @ApiOperation({ summary: 'Delete a workflow from both DB and n8n' })
    @ApiParam({ name: 'id', description: 'MongoDB Workflow ID' })
    @ApiResponse({ status: 200, description: 'Workflow deleted' })
    @ApiResponse({ status: 404, description: 'Workflow not found' })
    remove(@Param('id') id: string, @Request() req) {
        return this.workflowsService.remove(id, req.user.userId);
    }

    // ════════════════════════════════════════════════════
    //  SYNC
    // ════════════════════════════════════════════════════

    @Post('sync')
    @ApiBearerAuth('JWT')
    @ApiOperation({
        summary: 'Bidirectional sync between DB and n8n',
        description: 'Imports missing n8n workflows to DB, re-deploys DB-only workflows to n8n, and updates existing ones.',
    })
    @ApiResponse({ status: 200, description: 'Sync stats: imported, redeployed, updated, errors' })
    syncWithN8n(@Request() req) {
        return this.workflowsService.syncWithN8n(req.user.userId);
    }

    // ════════════════════════════════════════════════════
    //  EXECUTIONS
    // ════════════════════════════════════════════════════

    @Get(':id/executions')
    @ApiBearerAuth('JWT')
    @ApiOperation({ summary: 'Get execution history for a workflow' })
    @ApiParam({ name: 'id', description: 'MongoDB Workflow ID' })
    @ApiQuery({ name: 'limit', required: false, description: 'Max results (default 20)' })
    @ApiResponse({ status: 200, description: 'Execution history with stats' })
    getExecutions(
        @Param('id') id: string,
        @Query('limit') limit: string,
        @Request() req,
    ) {
        return this.workflowsService.getExecutions(id, req.user.userId, limit ? parseInt(limit, 10) : 20);
    }

    @Get(':id/stats')
    @ApiBearerAuth('JWT')
    @ApiOperation({ summary: 'Get aggregated stats for a workflow (execution count, success rate, last run)' })
    @ApiParam({ name: 'id', description: 'MongoDB Workflow ID' })
    @ApiResponse({ status: 200, description: 'Aggregated workflow statistics' })
    getStats(@Param('id') id: string, @Request() req) {
        return this.workflowsService.getWorkflowStats(id, req.user.userId);
    }

    // ════════════════════════════════════════════════════
    //  ACTIVATE / DEACTIVATE
    // ════════════════════════════════════════════════════

    @Patch(':id/activate')
    @ApiBearerAuth('JWT')
    @ApiOperation({ summary: 'Activate a workflow in n8n' })
    @ApiParam({ name: 'id', description: 'MongoDB Workflow ID' })
    @ApiResponse({ status: 200, description: 'Workflow activated' })
    activate(@Param('id') id: string, @Request() req) {
        return this.workflowsService.toggleActive(id, req.user.userId, true);
    }

    @Patch(':id/deactivate')
    @ApiBearerAuth('JWT')
    @ApiOperation({ summary: 'Deactivate a workflow in n8n' })
    @ApiParam({ name: 'id', description: 'MongoDB Workflow ID' })
    @ApiResponse({ status: 200, description: 'Workflow deactivated' })
    deactivate(@Param('id') id: string, @Request() req) {
        return this.workflowsService.toggleActive(id, req.user.userId, false);
    }

    // ════════════════════════════════════════════════════
    //  CREDENTIALS
    // ════════════════════════════════════════════════════

    @Get('n8n/credentials')
    @ApiBearerAuth('JWT')
    @ApiOperation({ summary: 'List all n8n credentials' })
    @ApiResponse({ status: 200, description: 'Array of credential objects' })
    listCredentials(@Request() req) {
        return this.workflowsService.getUserCredentials(req.user.userId);
    }

    @Delete('n8n/credentials/:credentialId')
    @ApiBearerAuth('JWT')
    @ApiOperation({ summary: 'Delete an n8n credential' })
    @ApiParam({ name: 'credentialId', description: 'n8n credential ID' })
    @ApiResponse({ status: 200, description: 'Credential deleted' })
    deleteCredential(@Param('credentialId') credentialId: string) {
        return this.n8nService.deleteCredential(credentialId);
    }
}
