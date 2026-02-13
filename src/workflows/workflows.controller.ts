import { Controller, Get, Post, Body, Param, UseGuards, Request } from '@nestjs/common';
import { WorkflowsService } from './workflows.service';
import { N8nService } from './services/n8n.service';
import { CreateWorkflowDto } from './dto/create-workflow.dto';
import { JwtAuthGuard } from '../auth/guards/jwt-auth.guard'; // Assuming path based on project structure

@Controller('workflows')
@UseGuards(JwtAuthGuard)
export class WorkflowsController {
    constructor(
        private readonly workflowsService: WorkflowsService,
        private readonly n8nService: N8nService,
    ) { }

    @Post()
    create(@Body() createWorkflowDto: CreateWorkflowDto, @Request() req) {
        return this.workflowsService.create(createWorkflowDto, req.user.userId); // Ensure req.user structure matches Auth module
    }

    /** Returns available workflow templates for the frontend template selector */
    @Get('templates')
    getTemplates() {
        return this.n8nService.getAvailableTemplates();
    }

    @Get()
    findAll(@Request() req) {
        return this.workflowsService.findAll(req.user.userId);
    }

    @Get(':id')
    findOne(@Param('id') id: string, @Request() req) {
        return this.workflowsService.findOne(id, req.user.userId);
    }
}
