import { Controller, Get, Post, Body, Param, UseGuards, Request } from '@nestjs/common';
import { WorkflowsService } from './workflows.service';
import { CreateWorkflowDto } from './dto/create-workflow.dto';
import { JwtAuthGuard } from '../auth/guards/jwt-auth.guard'; // Assuming path based on project structure

@Controller('workflows')
@UseGuards(JwtAuthGuard)
export class WorkflowsController {
    constructor(private readonly workflowsService: WorkflowsService) { }

    @Post()
    create(@Body() createWorkflowDto: CreateWorkflowDto, @Request() req) {
        return this.workflowsService.create(createWorkflowDto, req.user.userId); // Ensure req.user structure matches Auth module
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
