import { Prop, Schema, SchemaFactory } from '@nestjs/mongoose';
import { Document } from 'mongoose';

export type ReportDocument = Report & Document;

@Schema({ timestamps: true, collection: 'reports' })
export class Report {
  @Prop({ required: true, index: true })
  reportType: string;

  @Prop({ required: true, index: true })
  dealerId: number;

  @Prop({ required: true, index: true })
  period: string;

  @Prop()
  dateStart?: string;

  @Prop()
  dateEnd?: string;

  @Prop({ default: 'eraPower' })
  source: string;

  @Prop({ type: Object, required: true })
  data: Record<string, any>;
}

export const ReportSchema = SchemaFactory.createForClass(Report);
ReportSchema.index({ reportType: 1, dealerId: 1, period: 1 }, { unique: true });

export type SyncLogDocument = SyncLog & Document;

@Schema({ collection: 'sync_logs' })
export class SyncLog {
  @Prop({ default: 'eraPower' })
  source: string;

  @Prop()
  period: string;

  @Prop({ type: [String], default: [] })
  stores: string[];

  @Prop({ default: 0 })
  reportDocsUpserted: number;

  @Prop({ default: 0 })
  rawRecordsFetched: number;

  @Prop({ type: Object, default: {} })
  details: Record<string, any>;

  @Prop({ default: 'Synchronized' })
  status: string;

  @Prop({ type: Date, default: Date.now })
  syncedAt: Date;
}

export const SyncLogSchema = SchemaFactory.createForClass(SyncLog);

export type OpenRoNoteDocument = OpenRoNote & Document;

@Schema({ timestamps: true, collection: 'open_ro_notes' })
export class OpenRoNote {
  @Prop({ required: true, index: true })
  dealerId: number;

  @Prop({ required: true, index: true })
  roNo: string;

  @Prop()
  expected_close_date?: string;

  @Prop()
  category?: string;

  @Prop()
  wty_dept?: string;

  @Prop()
  advisor_notes?: string;

  @Prop()
  last_update?: string;

  @Prop()
  date_updated?: string;
}

export const OpenRoNoteSchema = SchemaFactory.createForClass(OpenRoNote);
OpenRoNoteSchema.index({ dealerId: 1, roNo: 1 }, { unique: true });

export type MonthlyTargetDocument = MonthlyTarget & Document;

@Schema({ timestamps: true, collection: 'targets' })
export class MonthlyTarget {
  @Prop({ required: true, index: true })
  dealerId: number;

  @Prop({ required: true, index: true })
  period: string;

  @Prop({ default: 0 })
  targetGrossProfitTotal: number;

  @Prop({ default: 0 })
  targetLabourGpTotal: number;
}

export const MonthlyTargetSchema = SchemaFactory.createForClass(MonthlyTarget);
MonthlyTargetSchema.index({ dealerId: 1, period: 1 }, { unique: true });
