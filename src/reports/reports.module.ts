import { Module } from '@nestjs/common';
import { MongooseModule } from '@nestjs/mongoose';
import { ReportsController } from './reports.controller';
import { ReportsService } from './reports.service';
import {
  Report,
  ReportSchema,
  SyncLog,
  SyncLogSchema,
  OpenRoNote,
  OpenRoNoteSchema,
  MonthlyTarget,
  MonthlyTargetSchema,
} from './schemas/report.schema';
import {
  DealerSettings,
  DealerSettingsSchema,
} from '../settings/schemas/dealer-settings.schema';

@Module({
  imports: [
    MongooseModule.forFeature([
      { name: Report.name, schema: ReportSchema },
      { name: SyncLog.name, schema: SyncLogSchema },
      { name: OpenRoNote.name, schema: OpenRoNoteSchema },
      { name: MonthlyTarget.name, schema: MonthlyTargetSchema },
      { name: DealerSettings.name, schema: DealerSettingsSchema },
    ]),
  ],
  controllers: [ReportsController],
  providers: [ReportsService],
  exports: [ReportsService],
})
export class ReportsModule {}
