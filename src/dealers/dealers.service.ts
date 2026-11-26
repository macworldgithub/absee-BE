import { Injectable } from '@nestjs/common';
import { InjectModel } from '@nestjs/mongoose';
import { Model } from 'mongoose';
import { DealerDocument, DealerRecord } from './schemas/dealer.schema';

export interface Dealer {
  id: number;
  name: string;
  shortName?: string;
  storeCode?: string;
  isGroup: boolean;
  parentId?: number;
}

@Injectable()
export class DealersService {
  private readonly defaultDealers: Dealer[] = [
    { id: 783, name: 'Booran Cheltenham Group', isGroup: true },
    { id: 785, name: 'Cranbourne Hyundai & Chery', isGroup: false, parentId: 783 },
    { id: 794, name: 'Booran Cheltenham', isGroup: false, parentId: 783 },
  ];

  constructor(
    @InjectModel(DealerRecord.name)
    private readonly dealerModel: Model<DealerDocument>,
  ) {}

  async findAll(): Promise<Dealer[]> {
    try {
      const docs = await this.dealerModel.find().sort({ isGroup: -1, id: 1 }).lean().exec();
      if (docs && docs.length > 0) {
        return docs.map((d) => ({
          id: d.id,
          name: d.name,
          shortName: d.shortName,
          storeCode: d.storeCode,
          isGroup: d.isGroup,
          parentId: d.parentId,
        }));
      }
    } catch (e) {
      console.error('Error loading dealers from MongoDB:', e);
    }
    return this.defaultDealers;
  }

  async findById(id: number): Promise<Dealer | undefined> {
    const all = await this.findAll();
    return all.find((d) => d.id === id);
  }
}
