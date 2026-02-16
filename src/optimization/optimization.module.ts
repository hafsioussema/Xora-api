import { Module } from '@nestjs/common';
import { GasOptimizationService } from './gas-optimization.service';
import { GasOptimizationController } from './gas-optimization.controller';

@Module({
  controllers: [GasOptimizationController],
  providers: [GasOptimizationService],
  exports: [GasOptimizationService],
})
export class OptimizationModule {}
