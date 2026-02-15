import { Module } from '@nestjs/common';
import { MongooseModule } from '@nestjs/mongoose';
import { GeneratedContract, GeneratedContractSchema } from './schemas/generated-contract.schema';
import { ContractStorageService } from './services/contract-storage.service';
import { ContractStorageController } from './controllers/contract-storage.controller';

@Module({
  imports: [
    MongooseModule.forFeature([
      { name: GeneratedContract.name, schema: GeneratedContractSchema },
    ]),
  ],
  controllers: [ContractStorageController],
  providers: [ContractStorageService],
  exports: [ContractStorageService],
})
export class ContractsModule {}
