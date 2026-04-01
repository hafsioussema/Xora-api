import 'dotenv/config';
import { Module } from '@nestjs/common';
import { MongooseModule } from '@nestjs/mongoose';
import { ConfigModule, ConfigService } from '@nestjs/config';
import { BullModule } from '@nestjs/bullmq';
import { AppController } from './app.controller';
import { AppService } from './app.service';
import { AuthModule } from './auth/auth.module';
import { UsersModule } from './users/users.module';
import { NFTModule } from './nft/nft.module';
import { AnalysisModule } from './analysis/analysis.module';
import { TemplateModule } from './templates/template.module';
import { CodegenModule } from './codegen/codegen.module';
import { IntegrationModule } from './integration/integration.module';
import { ContractsModule } from './contracts/contracts.module';
import { DeploymentModule } from './deployment/deployment.module';
import { OptimizationModule } from './optimization/optimization.module';
import { SecurityAuditModule } from './security-audit/security-audit.module';
import { MigrationModule } from './migration/migration.module';

/**
 * Module racine de l'application
 */
import { WorkflowsModule } from './workflows/workflows.module';
import { MarketplaceModule } from './marketplace/marketplace.module';
import { ScrapingModule } from './scraping/scraping.module';
import { AIModule } from './ai/ai.module';
import { RagModule } from './rag/rag.module';
import { ChatModule } from './chat/chat.module';
import { BudgetGuardModule } from './budget-guard/budget-guard.module';
import { NewsModule } from './news/news.module';
import { TeachableModule } from './teachable/teachable.module';

const isRedisEnabled = ['true', '1', 'yes', 'on'].includes(
  (process.env.REDIS_ENABLED ?? 'true').toLowerCase(),
);

@Module({
  imports: [
    ConfigModule.forRoot({
      isGlobal: true,
    }),
    MongooseModule.forRootAsync({
      imports: [ConfigModule],
      useFactory: async (configService: ConfigService) => ({
        uri: configService.get<string>('MONGODB_URI'),
      }),
      inject: [ConfigService],
    }),
    ...(isRedisEnabled
      ? [
          BullModule.forRootAsync({
            imports: [ConfigModule],
            useFactory: async (configService: ConfigService) => ({
              connection: {
                host: configService.get<string>('REDIS_HOST') || 'localhost',
                port: configService.get<string>('REDIS_PORT')
                  ? parseInt(configService.get<string>('REDIS_PORT') as string, 10)
                  : 6379,
              },
            }),
            inject: [ConfigService],
          }),
        ]
      : []),
    AuthModule,
    UsersModule,
    ...(isRedisEnabled ? [NFTModule] : []),
    WorkflowsModule,
    AnalysisModule,
    TemplateModule,
    CodegenModule,
    IntegrationModule,
    ContractsModule,
    DeploymentModule,
    OptimizationModule,
    SecurityAuditModule,
    MarketplaceModule,
    MigrationModule,
    ScrapingModule,
    AIModule,
    RagModule,
    ChatModule,
    BudgetGuardModule,
    NewsModule,
    TeachableModule,
  ],
  controllers: [AppController],
  providers: [AppService],
})
export class AppModule { }
