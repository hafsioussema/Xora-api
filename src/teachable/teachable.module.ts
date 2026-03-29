import { Module } from '@nestjs/common';
import { MongooseModule } from '@nestjs/mongoose';
import { TeachableController } from './teachable.controller';
import { TeachableService } from './teachable.service';
import { TeachableProject, TeachableProjectSchema } from './schemas/teachable-project.schema';

@Module({
    imports: [
        MongooseModule.forFeature([
            { name: TeachableProject.name, schema: TeachableProjectSchema },
        ]),
    ],
    controllers: [TeachableController],
    providers: [TeachableService],
    exports: [TeachableService],
})
export class TeachableModule {}
