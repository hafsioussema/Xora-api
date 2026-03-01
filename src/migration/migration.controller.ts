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
  HttpException,
  HttpStatus,
  Logger,
  UseGuards,
} from '@nestjs/common';
import { ChainMigrationService } from './services/chain-migration.service';
import { ChainDetectorService } from './services/chain-detector.service';
import { IsString, IsOptional, IsBoolean, IsEnum } from 'class-validator';
import {
  BlockchainEcosystem,
  MigrationRequest,
  MigrationResponse,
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

@Controller('migration')
export class MigrationController {
  private readonly logger = new Logger(MigrationController.name);

  constructor(
    private readonly migrationService: ChainMigrationService,
    private readonly chainDetector: ChainDetectorService,
  ) {}

  // ── POST /migration/migrate — Full migration pipeline ──
  @Post('migrate')
  async migrateContract(@Body() dto: MigrateContractDto): Promise<MigrationResponse> {
    this.logger.log(`🌐 Migration request: ${dto.sourceChain || 'auto-detect'} → ${dto.targetChain}`);

    if (!dto.sourceCode || !dto.sourceCode.trim()) {
      throw new HttpException('Source code is required', HttpStatus.BAD_REQUEST);
    }
    if (!dto.targetChain) {
      throw new HttpException('Target chain is required', HttpStatus.BAD_REQUEST);
    }
    if (!CHAIN_REGISTRY[dto.targetChain]) {
      throw new HttpException(`Unsupported target chain: ${dto.targetChain}`, HttpStatus.BAD_REQUEST);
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

      return result;
    } catch (error) {
      this.logger.error(`❌ Migration failed: ${error.message}`);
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
}
