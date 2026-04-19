import { Module } from '@nestjs/common';
import { MongooseModule } from '@nestjs/mongoose';
import { ExchangeController } from './exchange.controller';
import { ExchangeService } from './exchange.service';
import { HederaMirrorService } from './hedera-mirror.service';
import { ExchangeOrder, ExchangeOrderSchema } from './schemas/exchange-order.schema';
import { UsersModule } from '../users/users.module';

@Module({
  imports: [
    MongooseModule.forFeature([
      { name: ExchangeOrder.name, schema: ExchangeOrderSchema },
    ]),
    UsersModule,
  ],
  controllers: [ExchangeController],
  providers: [ExchangeService, HederaMirrorService],
  exports: [ExchangeService, HederaMirrorService],
})
export class ExchangeModule {}
