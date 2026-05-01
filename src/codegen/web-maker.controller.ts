import { Controller, Post, Body, Logger, UseGuards, Req, Res, HttpException, HttpStatus, Get, Query } from '@nestjs/common';
import { Response } from 'express';
import { UsersService } from '../users/users.service';
import { WebMakerService } from './services/web-maker.service';
import { ProjectExporterService, Architecture, StackTier, DbType } from './services/project-exporter.service';
import { GithubPublisherService } from './services/github-publisher.service';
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

  @IsOptional()
  @IsIn(['public', 'private'])
  repositoryVisibility?: 'public' | 'private';

  @IsString()
  @IsOptional()
  repositoryDescription?: string;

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

class GithubAuthorizeDto extends ExportProjectDto {}

@Controller('codegen/web-maker')
export class WebMakerController {
  private readonly logger = new Logger(WebMakerController.name);
  private readonly webMakerCost = 15;
  private readonly freeTrialLimit = 3;

  constructor(
    private readonly webMakerService: WebMakerService,
    private readonly usersService: UsersService,
    private readonly projectExporter: ProjectExporterService,
    private readonly githubPublisher: GithubPublisherService,
  ) {}

  @Get('billing-status')
  @UseGuards(JwtAuthGuard)
  @ApiBearerAuth('JWT')
  async getBillingStatus(@Req() req: any): Promise<{
    pcttCost: number;
    freeTrialLimit: number;
    freeTrialUsed: number;
    freeTrialRemaining: number;
    pcttBalance: number;
    canGenerate: boolean;
    nextChargeType: 'trial' | 'pctt';
  }> {
    const userId = req.user.sub || req.user.userId;
    const user = await this.usersService.findById(userId);
    if (!user) {
      throw new HttpException('User not found', HttpStatus.NOT_FOUND);
    }

    const freeTrialUsed = user.webMakerTrialUsed ?? 0;
    const freeTrialRemaining = Math.max(0, this.freeTrialLimit - freeTrialUsed);
    const nextChargeType: 'trial' | 'pctt' = freeTrialRemaining > 0 ? 'trial' : 'pctt';

    // Fetch live on-chain PCTT balance from Hedera testnet mirror node
    const pcttBalance = nextChargeType === 'pctt'
      ? await this.usersService.getPcttBalanceById(userId)
      : 0;
    const canGenerate = nextChargeType === 'trial' || pcttBalance >= this.webMakerCost;

    return {
      pcttCost: this.webMakerCost,
      freeTrialLimit: this.freeTrialLimit,
      freeTrialUsed,
      freeTrialRemaining,
      pcttBalance,
      canGenerate,
      nextChargeType,
    };
  }

  @Post('generate')
  @UseGuards(JwtAuthGuard)
  @ApiBearerAuth('JWT')
  async generateReactUI(@Req() req: any, @Body() dto: WebGenDto): Promise<{ code: string; pcttCost: number; newBalance: number }> {
    this.logger.log(`WebMaker Request: "${dto.prompt.substring(0, 50)}..."`);

    const userId = req.user.sub || req.user.userId;
    const cost = 15;

    // Check live on-chain PCTT balance from Hedera testnet mirror node
    const pcttBalance = await this.usersService.getPcttBalanceById(userId);
    if (pcttBalance < cost) {
      throw new HttpException({
        message: 'Insufficient PCTT balance to generate Web UI',
        required: cost,
        pcttBalance,
      }, HttpStatus.PAYMENT_REQUIRED);
    }

    const deduction = await this.usersService.deductPcttBalanceById(userId, cost);
    if (!deduction.success) {
      throw new HttpException(
        {
          message: deduction.error || 'PCTT payment failed',
          required: cost,
          pcttBalance: deduction.newBalance,
        },
        HttpStatus.PAYMENT_REQUIRED,
      );
    }

    try {
      const reactCode = await this.webMakerService.generateReactComponent(dto.prompt, dto.context);
      const newBalance = await this.usersService.getPcttBalanceById(userId);
      return {
        code: reactCode,
        pcttCost: cost,
        newBalance,
      };
    } catch (err) {
      await this.usersService.refundPcttBalanceById(userId, cost);
      throw err;
    }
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

  @Post('github/authorize')
  @UseGuards(JwtAuthGuard)
  @ApiBearerAuth('JWT')
  async authorizeGithubPush(@Req() req: any, @Body() dto: GithubAuthorizeDto) {
    const userId = req.user.sub || req.user.userId;
    const authUrl = this.githubPublisher.getAuthUrl(userId, {
      code: dto.code,
      architecture: dto.architecture,
      stackTier: dto.stackTier,
      dbType: dto.dbType || 'mongodb',
      projectName: dto.projectName || 'promptchain-app',
      codegenModelId: dto.codegenModelId,
      repositoryVisibility: dto.repositoryVisibility || 'public',
      repositoryDescription: dto.repositoryDescription,
    });
    return { authUrl };
  }

  @Get('github/callback')
  async githubCallback(
    @Query('code') code: string,
    @Query('state') state: string,
    @Res() res: Response,
  ) {
    if (!code || !state) {
      const redirect = this.githubPublisher.getCallbackRedirectUrl(false, { error: 'missing_params' });
      return res.redirect(redirect);
    }

    try {
      const { repositoryUrl, repositoryName, repositoryVisibility, defaultBranch } =
        await this.githubPublisher.handleOAuthCallback(code, state);
      const redirect = this.githubPublisher.getCallbackRedirectUrl(true, {
        github_repo_url: repositoryUrl,
        github_repo_name: repositoryName,
        github_repo_visibility: repositoryVisibility,
        github_repo_branch: defaultBranch,
      });
      return res.redirect(redirect);
    } catch (error: any) {
      this.logger.error(`GitHub push failed in callback: ${error.message}`, error.stack);
      const redirect = this.githubPublisher.getCallbackRedirectUrl(false, {
        error: 'github_push_failed',
      });
      return res.redirect(redirect);
    }
  }
}
