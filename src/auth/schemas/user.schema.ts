import { Prop, Schema, SchemaFactory } from '@nestjs/mongoose';
import { Document } from 'mongoose';

export type UserDocument = User & Document;

@Schema({ timestamps: true, collection: 'users' })
export class User {
  @Prop({ required: true, trim: true })
  name: string;

  @Prop({ required: true, unique: true, lowercase: true, trim: true, index: true })
  email: string;

  @Prop({ required: true })
  password: string;

  @Prop({ default: 'ADMIN' })
  role: string;

  @Prop({ default: 'Booran Cheltenham Group' })
  dealership: string;

  @Prop({ default: 783 })
  dealerId: number;

  @Prop({ default: true })
  isActive: boolean;

  @Prop({ default: false })
  twoFactorEnabled: boolean;

  @Prop({ default: 'Home' })
  defaultView: string;

  @Prop({ default: true })
  serviceAccess: boolean;

  @Prop({ default: true })
  partsAccess: boolean;

  @Prop({ type: Date, default: null })
  lastLogin: Date;
}

export const UserSchema = SchemaFactory.createForClass(User);
