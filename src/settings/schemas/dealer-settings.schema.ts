import { Prop, Schema, SchemaFactory } from '@nestjs/mongoose';
import { Document } from 'mongoose';

export type DealerSettingsDocument = DealerSettings & Document;

@Schema({ timestamps: true, collection: 'dealer_settings' })
export class DealerSettings {
  @Prop({ required: true, unique: true, index: true })
  dealerId: number;

  @Prop({ type: Object, default: {} })
  service: Record<string, any>;

  @Prop({ type: Object, default: {} })
  parts: Record<string, any>;
}

export const DealerSettingsSchema = SchemaFactory.createForClass(DealerSettings);

