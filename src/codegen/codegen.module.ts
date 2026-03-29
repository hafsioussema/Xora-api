import { Module } from '@nestjs/common';
import { ConfigModule } from '@nestjs/config';
import { UsersModule } from '../users/users.module';
import { CodegenController } from './codegen.controller';
import { VisualEditorController } from './visual-editor.controller';
import { AICodeGenerationOrchestratorService } from './services/ai-codegen-orchestrator.service';
import { BlueprintGeneratorService } from './services/blueprint-generator.service';
import { SolidityCodeGeneratorService } from './services/solidity-generator.service';
import { HardhatCompilerService } from './services/hardhat-compiler.service';
import { VisualEditorService } from './services/visual-editor.service';

@Module({
    imports: [ConfigModule, UsersModule],
    controllers: [CodegenController, VisualEditorController],
    providers: [
        AICodeGenerationOrchestratorService,
        BlueprintGeneratorService,
        SolidityCodeGeneratorService,
        HardhatCompilerService,
        VisualEditorService,
    ],
    exports: [AICodeGenerationOrchestratorService, HardhatCompilerService],
})
export class CodegenModule { }
