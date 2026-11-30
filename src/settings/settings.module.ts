import { Module } from '@nestjs/common';
import { MongooseModule } from '@nestjs/mongoose';
import { SettingsController } from './settings.controller';
import { SettingsService } from './settings.service';
import {
  DealerSettings,
  DealerSettingsSchema,
} from './schemas/dealer-settings.schema';
import { User, UserSchema } from '../auth/schemas/user.schema';
import {
  MonthlyTarget,
  MonthlyTargetSchema,
} from '../reports/schemas/report.schema';

@Module({
  imports: [
    MongooseModule.forFeature([
      { name: DealerSettings.name, schema: DealerSettingsSchema },
      { name: User.name, schema: UserSchema },
      { name: MonthlyTarget.name, schema: MonthlyTargetSchema },
    ]),
  ],
  controllers: [SettingsController],
  providers: [SettingsService],
  exports: [SettingsService],
})
export class SettingsModule {}

