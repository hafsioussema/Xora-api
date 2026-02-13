import { Module } from '@nestjs/common';
import { ConfigModule } from '@nestjs/config';
import { IntegrationService } from './integration.service';
import { IntegrationController } from './integration.controller';
import { AnalysisModule } from '../analysis/analysis.module';
import { CodegenModule } from '../codegen/codegen.module';
import { TemplateModule } from '../templates/template.module';

@Module({
  imports: [ConfigModule, AnalysisModule, CodegenModule, TemplateModule],
  controllers: [IntegrationController],
  providers: [IntegrationService],
  exports: [IntegrationService],
})
export class IntegrationModule { }
