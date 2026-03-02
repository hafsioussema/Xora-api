// ═══════════════════════════════════════════════════════════════════════════════
// PromptChain — Migration Module
// Cross-Chain Smart Contract Migration Engine (NestJS Module)
// Includes post-migration deployment support for EVM + guided deployment for non-EVM
// ═══════════════════════════════════════════════════════════════════════════════

import { Module } from '@nestjs/common';
import { ConfigModule } from '@nestjs/config';
import { MigrationController } from './migration.controller';
import { ChainMigrationService } from './services/chain-migration.service';
import { ChainDetectorService } from './services/chain-detector.service';
import { DeploymentModule } from '../deployment/deployment.module';
import { CodegenModule } from '../codegen/codegen.module';

@Module({
  imports: [ConfigModule, DeploymentModule, CodegenModule],
  controllers: [MigrationController],
  providers: [ChainMigrationService, ChainDetectorService],
  exports: [ChainMigrationService, ChainDetectorService],
})
export class MigrationModule {}
