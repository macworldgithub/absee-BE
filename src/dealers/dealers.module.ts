import { Module } from '@nestjs/common';
import { MongooseModule } from '@nestjs/mongoose';
import { DealersController } from './dealers.controller';
import { DealersService } from './dealers.service';
import { DealerRecord, DealerSchema } from './schemas/dealer.schema';

@Module({
  imports: [
    MongooseModule.forFeature([{ name: DealerRecord.name, schema: DealerSchema }]),
  ],
  controllers: [DealersController],
  providers: [DealersService],
  exports: [DealersService],
})
export class DealersModule {}
