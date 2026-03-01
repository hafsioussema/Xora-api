// ═══════════════════════════════════════════════════════════════════════════════
// PromptChain — Migration Module
// Cross-Chain Smart Contract Migration Engine (NestJS Module)
// ═══════════════════════════════════════════════════════════════════════════════

import { Module } from '@nestjs/common';
import { ConfigModule } from '@nestjs/config';
import { MigrationController } from './migration.controller';
import { ChainMigrationService } from './services/chain-migration.service';
import { ChainDetectorService } from './services/chain-detector.service';

@Module({
  imports: [ConfigModule],
  controllers: [MigrationController],
  providers: [ChainMigrationService, ChainDetectorService],
  exports: [ChainMigrationService, ChainDetectorService],
})
export class MigrationModule {}
