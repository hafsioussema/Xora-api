import { Module } from '@nestjs/common';
import { MongooseModule } from '@nestjs/mongoose';
import { UsersModule } from '../users/users.module';
import { PctBillingService } from './pct-billing.service';
import { PctIdempotency, PctIdempotencySchema } from './schemas/pct-idempotency.schema';

@Module({
  imports: [
    UsersModule,
    MongooseModule.forFeature([
      { name: PctIdempotency.name, schema: PctIdempotencySchema },
    ]),
  ],
  providers: [PctBillingService],
  exports: [PctBillingService],
})
export class BillingModule {}
