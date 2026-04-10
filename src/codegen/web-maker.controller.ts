import { Controller, Post, Body, Logger, UseGuards, Req, Res, HttpException, HttpStatus } from '@nestjs/common';
import { Response } from 'express';
import { UsersService } from '../users/users.service';
import { WebMakerService } from './services/web-maker.service';
import { ProjectExporterService, Architecture, StackTier, DbType } from './services/project-exporter.service';
import { IsString, IsNotEmpty, IsOptional, IsIn } from 'class-validator';
import { JwtAuthGuard } from '../auth/guards/jwt-auth.guard';
import { ApiBearerAuth } from '@nestjs/swagger';

class WebGenDto {
  @IsString()
  @IsNotEmpty()
  prompt: string;

  @IsOptional()
  context?: any;
}

class ExportProjectDto {
  @IsString()
  @IsNotEmpty()
  code: string;

  @IsString()
  @IsIn(['flat', 'feature', 'mvc', 'mvvm', 'clean'])
  architecture: Architecture;

  @IsString()
  @IsIn(['frontend', 'fullstack-api', 'fullstack-db'])
  stackTier: StackTier;

  @IsString()
  @IsIn(['mongodb', 'postgresql'])
  @IsOptional()
  dbType?: DbType;

  @IsString()
  @IsOptional()
  projectName?: string;

  /** Aligné sur ALLOWED_WEBMAKER_CODEGEN_MODEL_IDS ; IDs invalides → résolution côté serveur (env / défaut). */
  @IsString()
  @IsOptional()
  codegenModelId?: string;
}

class ProjectTreeDto {
  @IsString()
  @IsNotEmpty()
  code: string;

  @IsString()
  @IsIn(['flat', 'feature', 'mvc', 'mvvm', 'clean'])
  architecture: Architecture;

  @IsString()
  @IsIn(['frontend', 'fullstack-api', 'fullstack-db'])
  @IsOptional()
  stackTier?: StackTier;

  @IsString()
  @IsIn(['mongodb', 'postgresql'])
  @IsOptional()
  dbType?: DbType;
}

@Controller('codegen/web-maker')
export class WebMakerController {
  private readonly logger = new Logger(WebMakerController.name);

  constructor(
    private readonly webMakerService: WebMakerService,
    private readonly usersService: UsersService,
    private readonly projectExporter: ProjectExporterService,
  ) {}

  @Post('generate')
  @UseGuards(JwtAuthGuard)
  @ApiBearerAuth('JWT')
  async generateReactUI(@Req() req: any, @Body() dto: WebGenDto): Promise<{ code: string; pctCost: number; newBalance: number }> {
    this.logger.log(`WebMaker Request: "${dto.prompt.substring(0, 50)}..."`);

    const userId = req.user.sub || req.user.userId;
    const cost = 15;

    const user = await this.usersService.findById(userId);
    if (!user || user.pctBalance < cost) {
      throw new HttpException({
        message: 'Insufficient PCT balance to generate Web UI',
        required: cost,
        balance: user?.pctBalance || 0
      }, HttpStatus.PAYMENT_REQUIRED);
    }

    const reactCode = await this.webMakerService.generateReactComponent(dto.prompt, dto.context);
    const deduction = await this.usersService.deductPctBalanceById(userId, cost);

    return {
      code: reactCode,
      pctCost: cost,
      newBalance: deduction.newBalance,
    };
  }

  @Post('export-zip')
  async exportZip(@Body() dto: ExportProjectDto, @Res() res: Response) {
    this.logger.log(
      `Exporting project as ZIP (stack: ${dto.stackTier}, arch: ${dto.architecture}, db: ${dto.dbType || 'n/a'}, model: ${dto.codegenModelId || 'default'})`,
    );

    const zipBuffer = await this.projectExporter.generateZipBuffer(
      dto.code,
      dto.architecture,
      dto.projectName || 'promptchain-app',
      dto.stackTier,
      dto.dbType || 'mongodb',
      dto.codegenModelId,
    );

    const filename = `${dto.projectName || 'promptchain-app'}.zip`;
    res.set({
      'Content-Type': 'application/zip',
      'Content-Disposition': `attachment; filename="${filename}"`,
      'Content-Length': zipBuffer.length,
    });
    res.end(zipBuffer);
  }

  @Post('project-tree')
  async getProjectTree(@Body() dto: ProjectTreeDto) {
    const files = this.projectExporter.getArchitectureTree(
      dto.code,
      dto.architecture,
      dto.stackTier || 'frontend',
      dto.dbType || 'mongodb',
    );
    return { files: files.map(f => ({ path: f.path, size: f.content.length })) };
  }
}
