import { Prop, Schema, SchemaFactory } from '@nestjs/mongoose';
import { Document } from 'mongoose';

export type DealerDocument = DealerRecord & Document;

@Schema({ timestamps: true, collection: 'dealers' })
export class DealerRecord {
  @Prop({ required: true, unique: true, index: true })
  id: number;

  @Prop()
  storeCode?: string;

  @Prop()
  acctgStoreNo?: string;

  @Prop({ required: true })
  name: string;

  @Prop()
  shortName?: string;

  @Prop({ default: 'ALL' })
  make?: string;

  @Prop()
  accountEmail?: string;

  @Prop({ default: 'BOO' })
  groupCode?: string;

  @Prop({ default: 'Active' })
  status?: string;

  @Prop({ default: '2027-06-01' })
  licenceExpiry?: string;

  @Prop({ default: '2027-07-01' })
  parentExpiry?: string;

  @Prop({ default: false })
  isGroup: boolean;

  @Prop()
  parentId?: number;
}

export const DealerSchema = SchemaFactory.createForClass(DealerRecord);
