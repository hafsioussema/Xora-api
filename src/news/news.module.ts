import { Module } from '@nestjs/common';
import { HttpModule } from '@nestjs/axios';
import { NewsController } from './news.controller';

@Module({
  imports: [HttpModule],
  controllers: [NewsController],
})
export class NewsModule {}
