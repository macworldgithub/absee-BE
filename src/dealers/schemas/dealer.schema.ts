import { Prop, Schema, SchemaFactory } from '@nestjs/mongoose';
import { Document } from 'mongoose';

export type DealerDocument = DealerRecord & Document;

@Schema({ timestamps: true, collection: 'dealers' })
export class DealerRecord {
  @Prop({ required: true, unique: true, index: true })
  id: number;

  @Prop()
  storeCode?: string;

  @Prop({ required: true })
  name: string;

  @Prop()
  shortName?: string;

  @Prop({ default: false })
  isGroup: boolean;

  @Prop()
  parentId?: number;
}

export const DealerSchema = SchemaFactory.createForClass(DealerRecord);

