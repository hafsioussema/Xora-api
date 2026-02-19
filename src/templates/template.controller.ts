import { Body, Controller, Get, Param, Post, UseGuards } from '@nestjs/common';
import { TemplateService } from './template.service';
import { SmartContractTemplate, TemplateSelectionResult } from './template.interface';
import { AnalysisResponse } from '../analysis/analysis.service';
import { ApiTags, ApiOperation, ApiResponse, ApiParam, ApiBearerAuth } from '@nestjs/swagger';
import { JwtAuthGuard } from '../auth/guards/jwt-auth.guard';

@ApiTags('Templates')
@Controller('templates')
@UseGuards(JwtAuthGuard)
@ApiBearerAuth('JWT')
export class TemplateController {
  constructor(private readonly templateService: TemplateService) { }

  @Get()
  @ApiOperation({ summary: 'Get all available templates' })
  @ApiResponse({
    status: 200,
    description: 'List of all templates',
    type: [Object],
  })
  getAllTemplates(): SmartContractTemplate[] {
    return this.templateService.getAllTemplates();
  }

  @Get(':id')
  @ApiOperation({ summary: 'Get template by ID' })
  @ApiParam({ name: 'id', description: 'Template ID' })
  @ApiResponse({
    status: 200,
    description: 'Template details',
    type: Object,
  })
  getTemplate(@Param('id') id: string): SmartContractTemplate {
    const template = this.templateService.getTemplateById(id);
    if (!template) {
      throw new Error(`Template ${id} not found`);
    }
    return template;
  }

  @Post('select')
  @ApiOperation({ summary: 'Select best template based on analysis' })
  @ApiResponse({
    status: 200,
    description: 'Selected template info with match score',
    type: Object,
  })
  selectTemplate(@Body() analysis: AnalysisResponse): TemplateSelectionResult {
    return this.templateService.selectTemplate(analysis);
  }

  @Post('fill')
  @ApiOperation({ summary: 'Fill template with parameters to generate code' })
  @ApiResponse({
    status: 200,
    description: 'Generated code and template info',
  })
  fillTemplate(
    @Body()
    body: {
      templateId: string;
      parameters: Record<string, any>;
    },
  ): { template: SmartContractTemplate; filledCode: string } {
    return this.templateService.getTemplateWithCode(body.templateId, body.parameters);
  }

  @Post('fill-advanced')
  @ApiOperation({ summary: 'Generate contract with advanced customization (features, events, options)' })
  @ApiResponse({
    status: 200,
    description: 'Generated code with applied features and warnings',
  })
  fillTemplateAdvanced(
    @Body()
    body: {
      templateId: string;
      parameters: Record<string, any>;
      enabledFeatures?: string[];
      customEvents?: string[];
      options?: {
        license?: string;
        solcVersion?: string;
        optimizerRuns?: number;
        natspec?: boolean;
      };
    },
  ): { code: string; imports: string[]; warnings: string[] } {
    return this.templateService.fillTemplateAdvanced(
      body.templateId,
      body.parameters,
      body.enabledFeatures || [],
      body.customEvents || [],
      body.options || {},
    );
  }
}
