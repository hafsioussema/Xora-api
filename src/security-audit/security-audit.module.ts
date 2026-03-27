import { Module } from '@nestjs/common';
import { ConfigModule } from '@nestjs/config';
import { MongooseModule } from '@nestjs/mongoose';
import { SecurityAuditController } from './security-audit.controller';
import { SecurityAuditService } from './security-audit.service';
import { GeneratedContract, GeneratedContractSchema } from '../contracts/schemas/generated-contract.schema';
import { ContractStorageService } from '../contracts/services/contract-storage.service';
import { UsersModule } from '../users/users.module';

@Module({
  imports: [
    ConfigModule,
    MongooseModule.forFeature([
      { name: GeneratedContract.name, schema: GeneratedContractSchema },
    ]),
    UsersModule,
  ],
  controllers: [SecurityAuditController],
  providers: [SecurityAuditService, ContractStorageService],
  exports: [SecurityAuditService],
})
export class SecurityAuditModule {}
