// ═══════════════════════════════════════════════════════════════════════════════
// PromptChain — Cross-Chain Migration Controller
// REST API for blockchain-to-blockchain smart contract migration
// ═══════════════════════════════════════════════════════════════════════════════

import {
  Controller,
  Post,
  Get,
  Body,
  Query,
  Req,
  HttpException,
  HttpStatus,
  Logger,
  UseGuards,
} from '@nestjs/common';
import { ChainMigrationService } from './services/chain-migration.service';
import { ChainDetectorService } from './services/chain-detector.service';
import { MigrationCostService } from './services/migration-cost.service';
import { UsersService } from '../users/users.service';
import { JwtAuthGuard } from '../auth/guards/jwt-auth.guard';
import { IsString, IsOptional, IsBoolean, IsEnum, IsArray, IsNumber } from 'class-validator';
import {
  BlockchainEcosystem,
  MigrationRequest,
  MigrationResponse,
  MigrationDeployResponse,
  MigrationDeploymentInfo,
  ChainDetectionResult,
  CompatibilityReport,
  CHAIN_REGISTRY,
} from './interfaces/migration.interface';

// ── Request DTOs ──
class MigrateContractDto {
  @IsString()
  sourceCode: string;

  @IsOptional()
  @IsString()
  sourceChain?: BlockchainEcosystem;

  @IsString()
  targetChain: BlockchainEcosystem;

  @IsOptional()
  @IsBoolean()
  preserveComments?: boolean;

  @IsOptional()
  @IsBoolean()
  optimizeForTarget?: boolean;

  @IsOptional()
  @IsBoolean()
  includeTests?: boolean;

  @IsOptional()
  @IsString()
  customInstructions?: string;
}

class EstimateMigrationCostDto {
  @IsString()
  sourceCode: string;

  @IsOptional()
  @IsString()
  sourceChain?: BlockchainEcosystem;

  @IsString()
  targetChain: BlockchainEcosystem;

  @IsOptional()
  @IsBoolean()
  optimizeForTarget?: boolean;

  @IsOptional()
  @IsBoolean()
  includeTests?: boolean;

  @IsOptional()
  @IsString()
  customInstructions?: string;
}

class DetectChainDto {
  @IsString()
  sourceCode: string;
}

class CompatibilityCheckDto {
  @IsOptional()
  @IsString()
  sourceCode?: string;

  @IsString()
  sourceChain: BlockchainEcosystem;

  @IsString()
  targetChain: BlockchainEcosystem;
}

class DeployMigratedContractDto {
  @IsOptional()
  @IsString()
  migrationId?: string;

  @IsString()
  migratedCode: string;

  @IsString()
  targetChain: BlockchainEcosystem;

  @IsOptional()
  @IsString()
  abi?: string;

  @IsOptional()
  @IsString()
  bytecode?: string;

  @IsOptional()
  @IsString()
  network?: string;

  @IsOptional()
  @IsString()
  privateKey?: string;

  @IsOptional()
  @IsArray()
  constructorArgs?: any[];
}

@Controller('migration')
export class MigrationController {
  private readonly logger = new Logger(MigrationController.name);

  constructor(
    private readonly migrationService: ChainMigrationService,
    private readonly chainDetector: ChainDetectorService,
    private readonly costService: MigrationCostService,
    private readonly usersService: UsersService,
  ) {}

  // ── POST /migration/estimate-cost — Pre-estimate migration cost ──
  @Post('estimate-cost')
  async estimateCost(@Body() dto: EstimateMigrationCostDto) {
    if (!dto.sourceCode || !dto.sourceCode.trim()) {
      throw new HttpException('Source code is required', HttpStatus.BAD_REQUEST);
    }
    if (!dto.targetChain || !CHAIN_REGISTRY[dto.targetChain]) {
      throw new HttpException('Valid target chain is required', HttpStatus.BAD_REQUEST);
    }

    // Auto-detect source chain if not provided
    const sourceChain = dto.sourceChain || this.chainDetector.detectChain(dto.sourceCode).detectedChain;

    return this.costService.estimateCost(dto.sourceCode, sourceChain, dto.targetChain, {
      optimizeForTarget: dto.optimizeForTarget,
      includeTests: dto.includeTests,
      customInstructions: dto.customInstructions,
    });
  }

  // ── POST /migration/migrate — Full migration pipeline (JWT required, PCTT deduction) ──
  @Post('migrate')
  @UseGuards(JwtAuthGuard)
  async migrateContract(@Body() dto: MigrateContractDto, @Req() req: any) {
    const userId = req.user?.userId;
    this.logger.log(`🌐 Migration request: ${dto.sourceChain || 'auto-detect'} → ${dto.targetChain} (user: ${userId})`);

    if (!dto.sourceCode || !dto.sourceCode.trim()) {
      throw new HttpException('Source code is required', HttpStatus.BAD_REQUEST);
    }
    if (!dto.targetChain) {
      throw new HttpException('Target chain is required', HttpStatus.BAD_REQUEST);
    }
    if (!CHAIN_REGISTRY[dto.targetChain]) {
      throw new HttpException(`Unsupported target chain: ${dto.targetChain}`, HttpStatus.BAD_REQUEST);
    }

    // ── Step 1: Estimate cost ──
    const sourceChain = dto.sourceChain || this.chainDetector.detectChain(dto.sourceCode).detectedChain;
    const costEstimation = this.costService.estimateCost(dto.sourceCode, sourceChain, dto.targetChain, {
      optimizeForTarget: dto.optimizeForTarget,
      includeTests: dto.includeTests,
      customInstructions: dto.customInstructions,
    });
    const pctCost = costEstimation.estimatedCost;

    // ── Step 2: Check user balance ──
    if (userId) {
      const balance = await this.usersService.getPcttBalanceById(userId);
      if (balance < pctCost) {
        throw new HttpException(
          {
            message: `Solde insuffisant : ${balance} PCTT disponibles, ${pctCost} PCTT requis`,
            error: 'INSUFFICIENT_BALANCE',
            required: pctCost,
            available: balance,
          },
          HttpStatus.PAYMENT_REQUIRED,
        );
      }
    }

    if (userId && pctCost > 0) {
      const deductResult = await this.usersService.deductPcttBalanceById(userId, pctCost);
      if (!deductResult.success) {
        throw new HttpException(
          {
            message: deductResult.error || 'PCTT payment failed',
            error: 'PAYMENT_FAILED',
            required: pctCost,
            available: deductResult.newBalance,
          },
          HttpStatus.PAYMENT_REQUIRED,
        );
      }
    }

    try {
      const result = await this.migrationService.migrateContract({
        sourceCode: dto.sourceCode,
        sourceChain: dto.sourceChain,
        targetChain: dto.targetChain,
        preserveComments: dto.preserveComments ?? true,
        optimizeForTarget: dto.optimizeForTarget ?? true,
        includeTests: dto.includeTests ?? false,
        customInstructions: dto.customInstructions,
      });

      const newBalance = userId ? await this.usersService.getPcttBalanceById(userId) : undefined;
      if (userId && pctCost > 0) {
        this.logger.log(`💰 Deducted ${pctCost} PCTT from user ${userId} — new balance: ${newBalance}`);
      }

      return {
        ...result,
        pcttCost: pctCost,
        pcttNewBalance: newBalance,
        costBreakdown: costEstimation.breakdown,
      };
    } catch (error) {
      this.logger.error(`❌ Migration failed: ${error.message}`);
      if (userId && pctCost > 0) {
        await this.usersService.refundPcttBalanceById(userId, pctCost);
      }
      throw new HttpException(
        { message: `Migration failed: ${error.message}`, error: 'MIGRATION_ERROR' },
        HttpStatus.INTERNAL_SERVER_ERROR,
      );
    }
  }

  // ── POST /migration/detect — Detect source blockchain ──
  @Post('detect')
  async detectChain(@Body() dto: DetectChainDto): Promise<ChainDetectionResult> {
    if (!dto.sourceCode || !dto.sourceCode.trim()) {
      throw new HttpException('Source code is required', HttpStatus.BAD_REQUEST);
    }

    try {
      return this.chainDetector.detectChain(dto.sourceCode);
    } catch (error) {
      throw new HttpException(
        { message: `Detection failed: ${error.message}` },
        HttpStatus.INTERNAL_SERVER_ERROR,
      );
    }
  }

  // ── POST /migration/compatibility — Analyze compatibility between chains ──
  @Post('compatibility')
  async checkCompatibility(@Body() dto: CompatibilityCheckDto): Promise<CompatibilityReport> {
    if (!dto.sourceChain || !dto.targetChain) {
      throw new HttpException('Both sourceChain and targetChain are required', HttpStatus.BAD_REQUEST);
    }
    if (!CHAIN_REGISTRY[dto.sourceChain]) {
      throw new HttpException(`Unsupported source chain: ${dto.sourceChain}`, HttpStatus.BAD_REQUEST);
    }
    if (!CHAIN_REGISTRY[dto.targetChain]) {
      throw new HttpException(`Unsupported target chain: ${dto.targetChain}`, HttpStatus.BAD_REQUEST);
    }

    try {
      // If source code is provided, analyze it; otherwise use generic analysis
      if (dto.sourceCode) {
        const detection = this.chainDetector.detectChain(dto.sourceCode);
        detection.detectedChain = dto.sourceChain;
        detection.detectedLanguage = CHAIN_REGISTRY[dto.sourceChain].language;
        return this.migrationService.analyzeCompatibility(detection, CHAIN_REGISTRY[dto.targetChain]);
      }

      // Generic compatibility check (no source code)
      const genericDetection: ChainDetectionResult = {
        detectedChain: dto.sourceChain,
        detectedLanguage: CHAIN_REGISTRY[dto.sourceChain].language,
        confidence: 100,
        indicators: [],
        contractType: 'General Smart Contract',
        features: CHAIN_REGISTRY[dto.sourceChain].features,
        imports: [],
        complexity: 'moderate',
      };
      return this.migrationService.analyzeCompatibility(genericDetection, CHAIN_REGISTRY[dto.targetChain]);
    } catch (error) {
      throw new HttpException(
        { message: `Compatibility check failed: ${error.message}` },
        HttpStatus.INTERNAL_SERVER_ERROR,
      );
    }
  }

  // ── GET /migration/chains — List all supported blockchains ──
  @Get('chains')
  getSupportedChains() {
    return {
      chains: this.migrationService.getSupportedChains(),
      total: Object.keys(CHAIN_REGISTRY).length,
      categories: {
        evm: Object.values(CHAIN_REGISTRY).filter((c) => c.vmType === 'EVM').map((c) => c.ecosystem),
        movevm: Object.values(CHAIN_REGISTRY).filter((c) => c.vmType === 'MoveVM').map((c) => c.ecosystem),
        rust: Object.values(CHAIN_REGISTRY).filter((c) => c.language === 'rust').map((c) => c.ecosystem),
        other: Object.values(CHAIN_REGISTRY).filter((c) => !['EVM', 'MoveVM'].includes(c.vmType) && c.language !== 'rust').map((c) => c.ecosystem),
      },
    };
  }

  // ── GET /migration/quick-check — Quick feasibility check ──
  @Get('quick-check')
  quickCheck(
    @Query('source') source: BlockchainEcosystem,
    @Query('target') target: BlockchainEcosystem,
  ) {
    if (!source || !target) {
      throw new HttpException('Both source and target query params are required', HttpStatus.BAD_REQUEST);
    }
    if (!CHAIN_REGISTRY[source] || !CHAIN_REGISTRY[target]) {
      throw new HttpException('Invalid chain identifier', HttpStatus.BAD_REQUEST);
    }
    return this.migrationService.quickCompatibilityCheck(source, target);
  }

  // ── GET /migration/matrix — Full compatibility matrix ──
  @Get('matrix')
  getCompatibilityMatrix() {
    const chains = Object.keys(CHAIN_REGISTRY) as BlockchainEcosystem[];
    const matrix: Record<string, Record<string, { difficulty: string; sameVM: boolean }>> = {};

    for (const source of chains) {
      matrix[source] = {};
      for (const target of chains) {
        if (source === target) {
          matrix[source][target] = { difficulty: 'N/A — same chain', sameVM: true };
        } else {
          matrix[source][target] = this.migrationService.quickCompatibilityCheck(source, target);
        }
      }
    }

    return { matrix, chains: chains.map((c) => ({ id: c, ...CHAIN_REGISTRY[c] })) };
  }

  // ══════════════════════════════════════════════════════════════════════════
  // POST-MIGRATION DEPLOYMENT ENDPOINTS
  // ══════════════════════════════════════════════════════════════════════════

  // ── GET /migration/deploy-info?chain=ethereum — Get deployment info for a chain ──
  @Get('deploy-info')
  getDeploymentInfo(
    @Query('chain') chain: BlockchainEcosystem,
  ): MigrationDeploymentInfo {
    if (!chain) {
      throw new HttpException('chain query param is required', HttpStatus.BAD_REQUEST);
    }
    if (!CHAIN_REGISTRY[chain]) {
      throw new HttpException(`Unsupported chain: ${chain}`, HttpStatus.BAD_REQUEST);
    }

    return this.migrationService.getDeploymentInfo(chain);
  }

  // ── POST /migration/deploy — Deploy migrated contract (EVM) or get instructions (non-EVM) ──
  @Post('deploy')
  async deployMigratedContract(@Body() dto: DeployMigratedContractDto): Promise<MigrationDeployResponse> {
    this.logger.log(`🚀 Post-migration deploy: target=${dto.targetChain}, network=${dto.network || 'auto'}`);

    if (!dto.migratedCode || !dto.migratedCode.trim()) {
      throw new HttpException('migratedCode is required', HttpStatus.BAD_REQUEST);
    }
    if (!dto.targetChain) {
      throw new HttpException('targetChain is required', HttpStatus.BAD_REQUEST);
    }
    if (!CHAIN_REGISTRY[dto.targetChain]) {
      throw new HttpException(`Unsupported target chain: ${dto.targetChain}`, HttpStatus.BAD_REQUEST);
    }

    try {
      return await this.migrationService.deployMigratedContract({
        migrationId: dto.migrationId,
        migratedCode: dto.migratedCode,
        targetChain: dto.targetChain,
        abi: dto.abi,
        bytecode: dto.bytecode,
        network: dto.network,
        privateKey: dto.privateKey,
        constructorArgs: dto.constructorArgs,
      });
    } catch (error) {
      this.logger.error(`❌ Post-migration deployment failed: ${error.message}`);
      throw new HttpException(
        { message: `Deployment failed: ${error.message}`, error: 'DEPLOYMENT_ERROR' },
        HttpStatus.INTERNAL_SERVER_ERROR,
      );
    }
  }

  // ── GET /migration/deploy-networks — List all deployable networks ──
  @Get('deploy-networks')
  getDeployableNetworks() {
    const chains = Object.keys(CHAIN_REGISTRY) as BlockchainEcosystem[];
    const result = chains.map((chain) => {
      const info = this.migrationService.getDeploymentInfo(chain);
      return {
        chain,
        displayName: CHAIN_REGISTRY[chain].displayName,
        vmType: CHAIN_REGISTRY[chain].vmType,
        canDeployDirectly: info.canDeployDirectly,
        availableTestnets: info.availableTestnets,
        requiredTools: info.requiredTools,
        documentationUrl: info.documentationUrl,
      };
    });

    return {
      total: result.length,
      evmDeployable: result.filter((r) => r.canDeployDirectly).length,
      nonEVMGuided: result.filter((r) => !r.canDeployDirectly).length,
      chains: result,
    };
  }
}
