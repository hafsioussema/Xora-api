import { Module } from '@nestjs/common';
import { MongooseModule } from '@nestjs/mongoose';
import { TeachableController } from './teachable.controller';
import { TeachableService } from './teachable.service';
import { TeachableProject, TeachableProjectSchema } from './schemas/teachable-project.schema';
import { DatasetListing, DatasetListingSchema } from './schemas/dataset-marketplace.schema';
import { UsersModule } from '../users/users.module';

@Module({
    imports: [
        UsersModule,
        MongooseModule.forFeature([
            { name: TeachableProject.name, schema: TeachableProjectSchema },
            { name: DatasetListing.name, schema: DatasetListingSchema },
        ]),
    ],
    controllers: [TeachableController],
    providers: [TeachableService],
    exports: [TeachableService],
})
export class TeachableModule {}
