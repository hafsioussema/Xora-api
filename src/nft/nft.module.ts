import { Module } from '@nestjs/common';
import { MongooseModule } from '@nestjs/mongoose';
import { ConfigModule } from '@nestjs/config';
import { BullModule } from '@nestjs/bullmq';
import { NFTController } from './nft.controller';
import { NFTService } from './nft.service';
import { NFTProcessor } from './nft.processor';
import { NFT, NFTSchema } from './schemas/nft.schema';
import { User, UserSchema } from '../users/schemas/user.schema';
import { UsersModule } from '../users/users.module';

@Module({
  imports: [
    ConfigModule,
    UsersModule,
    MongooseModule.forFeature([
      { name: NFT.name, schema: NFTSchema },
      { name: User.name, schema: UserSchema },
    ]),
    BullModule.registerQueue({
      name: 'nft-generation',
    }),
  ],
  controllers: [NFTController],
  providers: [NFTService, NFTProcessor],
  exports: [NFTService],
})
export class NFTModule { }

