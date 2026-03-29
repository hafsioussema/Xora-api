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
import { MigrationCostService } from './services/migration-cost.service';
import { DeploymentModule } from '../deployment/deployment.module';
import { CodegenModule } from '../codegen/codegen.module';
import { UsersModule } from '../users/users.module';

@Module({
  imports: [ConfigModule, DeploymentModule, CodegenModule, UsersModule],
  controllers: [MigrationController],
  providers: [ChainMigrationService, ChainDetectorService, MigrationCostService],
  exports: [ChainMigrationService, ChainDetectorService, MigrationCostService],
})
export class MigrationModule {}
