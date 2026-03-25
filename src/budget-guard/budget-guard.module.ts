import { Module } from '@nestjs/common';
import { ConfigModule } from '@nestjs/config';
import { BudgetGuardController } from './budget-guard.controller';
import { CostEstimationService } from './services/cost-estimation.service';
import { BudgetControlService } from './services/budget-control.service';
import { BudgetGuardOrchestratorService } from './services/budget-guard-orchestrator.service';
import { CodegenModule } from '../codegen/codegen.module';

@Module({
  imports: [ConfigModule, CodegenModule],
  controllers: [BudgetGuardController],
  providers: [
    CostEstimationService,
    BudgetControlService,
    BudgetGuardOrchestratorService,
  ],
  exports: [BudgetGuardOrchestratorService, CostEstimationService],
})
export class BudgetGuardModule {}
