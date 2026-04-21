import { Module } from '@nestjs/common';
import { ConfigModule } from '@nestjs/config';
import { UsersModule } from '../users/users.module';
import { AuthModule } from '../auth/auth.module';
import { CodegenController } from './codegen.controller';
import { VisualEditorController } from './visual-editor.controller';
import { WebMakerController } from './web-maker.controller';
import { AICodeGenerationOrchestratorService } from './services/ai-codegen-orchestrator.service';
import { BlueprintGeneratorService } from './services/blueprint-generator.service';
import { SolidityCodeGeneratorService } from './services/solidity-generator.service';
import { HardhatCompilerService } from './services/hardhat-compiler.service';
import { VisualEditorService } from './services/visual-editor.service';
import { WebMakerService } from './services/web-maker.service';
import { ProjectExporterService } from './services/project-exporter.service';
import { GeminiService } from './services/gemini.service';
import { GithubPublisherService } from './services/github-publisher.service';
import { WebMakerGateway } from './web-maker.gateway';
import { PctBillingService } from '../billing/pct-billing.service';

@Module({
    imports: [ConfigModule, UsersModule, AuthModule],
    controllers: [CodegenController, VisualEditorController, WebMakerController],
    providers: [
        AICodeGenerationOrchestratorService,
        BlueprintGeneratorService,
        SolidityCodeGeneratorService,
        HardhatCompilerService,
        VisualEditorService,
        WebMakerService,
        ProjectExporterService,
        GeminiService,
        GithubPublisherService,
        WebMakerGateway,
        PctBillingService,
    ],
    exports: [AICodeGenerationOrchestratorService, HardhatCompilerService, GeminiService],
})
export class CodegenModule { }
