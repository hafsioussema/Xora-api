import { Module } from '@nestjs/common';
import { ConfigModule } from '@nestjs/config';
import { CodegenController } from './codegen.controller';
import { BlueprintGeneratorService } from './services/blueprint-generator.service';
import { SolidityCodeGeneratorService } from './services/solidity-generator.service';
import { HardhatCompilerService } from './services/hardhat-compiler.service';
import { AICodeGenerationOrchestratorService } from './services/ai-codegen-orchestrator.service';

@Module({
  imports: [ConfigModule],
  controllers: [CodegenController],
  providers: [
    BlueprintGeneratorService,
    SolidityCodeGeneratorService,
    HardhatCompilerService,
    AICodeGenerationOrchestratorService,
  ],
  exports: [
    BlueprintGeneratorService,
    SolidityCodeGeneratorService,
    HardhatCompilerService,
    AICodeGenerationOrchestratorService,
  ],
})
export class CodegenModule {}
