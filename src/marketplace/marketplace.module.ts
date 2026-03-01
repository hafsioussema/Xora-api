import { Module } from '@nestjs/common';
import { MongooseModule } from '@nestjs/mongoose';
import { ConfigModule } from '@nestjs/config';
import { MarketplaceController } from './marketplace.controller';
import { ImageProxyController } from './image-proxy.controller';
import { MarketplaceService } from './marketplace.service';
import { Listing, ListingSchema } from './schemas/listing.schema';
import { Offer, OfferSchema } from './schemas/offer.schema';

@Module({
    imports: [
        ConfigModule,
        MongooseModule.forFeature([
            { name: Listing.name, schema: ListingSchema },
            { name: Offer.name, schema: OfferSchema },
        ]),
    ],
    controllers: [MarketplaceController, ImageProxyController],
    providers: [MarketplaceService],
    exports: [MarketplaceService],
})
export class MarketplaceModule { }
