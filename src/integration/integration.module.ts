import { Module } from '@nestjs/common';
import { ConfigModule } from '@nestjs/config';
import { IntegrationService } from './integration.service';
import { IntegrationController } from './integration.controller';
import { AnalysisModule } from '../analysis/analysis.module';
import { CodegenModule } from '../codegen/codegen.module';
import { TemplateModule } from '../templates/template.module';
import { ContractsModule } from '../contracts/contracts.module';
import { SecurityAuditModule } from '../security-audit/security-audit.module';

@Module({
  imports: [ConfigModule, AnalysisModule, CodegenModule, TemplateModule, ContractsModule, SecurityAuditModule],
  controllers: [IntegrationController],
  providers: [IntegrationService],
  exports: [IntegrationService],
})
export class IntegrationModule { }
