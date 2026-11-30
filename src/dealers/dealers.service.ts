import { Injectable, OnModuleInit } from '@nestjs/common';
import { InjectModel } from '@nestjs/mongoose';
import { Model } from 'mongoose';
import { DealerDocument, DealerRecord } from './schemas/dealer.schema';

export interface Dealer {
  id: number;
  name: string;
  shortName?: string;
  storeCode?: string;
  acctgStoreNo?: string;
  make?: string;
  accountEmail?: string;
  groupCode?: string;
  status?: string;
  licenceExpiry?: string;
  parentExpiry?: string;
  isGroup: boolean;
  parentId?: number;
}

@Injectable()
export class DealersService implements OnModuleInit {
  private readonly defaultDealers: Dealer[] = [
    {
      id: 783,
      name: 'Booran Cheltenham Group',
      shortName: 'Cheltenham Group',
      storeCode: 'S01',
      acctgStoreNo: 'S01',
      make: 'ALL',
      accountEmail: 'briant@booran.com.au',
      groupCode: 'BOO',
      status: 'Active',
      licenceExpiry: '2027-06-01',
      parentExpiry: '2027-07-01',
      isGroup: true,
    },
    {
      id: 785,
      name: 'Cranbourne Hyundai & Chery',
      shortName: 'Cranbourne',
      storeCode: '20',
      acctgStoreNo: '20',
      make: 'HYU, CHE',
      accountEmail: 'briant@booran.com.au',
      groupCode: 'BOO',
      status: 'Active',
      licenceExpiry: '2027-06-01',
      parentExpiry: '2027-07-01',
      isGroup: false,
      parentId: 783,
    },
    {
      id: 794,
      name: 'Booran Cheltenham',
      shortName: 'Cheltenham',
      storeCode: '01',
      acctgStoreNo: '01',
      make: 'ALL',
      accountEmail: 'briant@booran.com.au',
      groupCode: 'BOO',
      status: 'Active',
      licenceExpiry: '2027-06-01',
      parentExpiry: '2027-07-01',
      isGroup: false,
      parentId: 783,
    },
  ];

  constructor(
    @InjectModel(DealerRecord.name)
    private readonly dealerModel: Model<DealerDocument>,
  ) {}

  async onModuleInit() {
    try {
      for (const d of this.defaultDealers) {
        const existing = await this.dealerModel.findOne({ id: d.id }).lean().exec();
        if (!existing) {
          await this.dealerModel.create(d);
        } else {
          // Backfill missing setup metadata without overwriting user edits
          const patch: Record<string, any> = {};
          if (!existing.storeCode) patch.storeCode = d.storeCode;
          if (!existing.acctgStoreNo) patch.acctgStoreNo = d.acctgStoreNo;
          if (!existing.make) patch.make = d.make;
          if (!existing.accountEmail) patch.accountEmail = d.accountEmail;
          if (!existing.groupCode) patch.groupCode = d.groupCode;
          if (!existing.status) patch.status = d.status;
          if (!existing.licenceExpiry) patch.licenceExpiry = d.licenceExpiry;
          if (!existing.parentExpiry) patch.parentExpiry = d.parentExpiry;
          if (Object.keys(patch).length > 0) {
            await this.dealerModel.updateOne({ id: d.id }, { $set: patch }).exec();
          }
        }
      }
    } catch (e) {
      console.error('Error seeding dealers:', e);
    }
  }

  private mapDealer(d: any, fallback?: Dealer): Dealer {
    return {
      id: d.id,
      name: d.name,
      shortName: d.shortName ?? fallback?.shortName,
      storeCode: d.storeCode ?? fallback?.storeCode ?? 'S01',
      acctgStoreNo: d.acctgStoreNo ?? fallback?.acctgStoreNo ?? d.storeCode ?? 'S01',
      make: d.make ?? fallback?.make ?? 'ALL',
      accountEmail: d.accountEmail ?? fallback?.accountEmail ?? 'briant@booran.com.au',
      groupCode: d.groupCode ?? fallback?.groupCode ?? 'BOO',
      status: d.status ?? fallback?.status ?? 'Active',
      licenceExpiry: d.licenceExpiry ?? fallback?.licenceExpiry ?? '2027-06-01',
      parentExpiry: d.parentExpiry ?? fallback?.parentExpiry ?? '2027-07-01',
      isGroup: d.isGroup,
      parentId: d.parentId,
    };
  }

  async findAll(): Promise<Dealer[]> {
    try {
      const docs = await this.dealerModel.find().sort({ isGroup: -1, id: 1 }).lean().exec();
      if (docs && docs.length > 0) {
        return docs.map((d) => {
          const fb = this.defaultDealers.find((def) => def.id === d.id);
          return this.mapDealer(d, fb);
        });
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

  async updateDealer(id: number, body: Partial<Dealer>): Promise<Dealer | undefined> {
    const fb = this.defaultDealers.find((d) => d.id === id);
    const allowed: Record<string, any> = {};
    if (body.name !== undefined) allowed.name = String(body.name).trim();
    if (body.shortName !== undefined) allowed.shortName = String(body.shortName).trim();
    if (body.storeCode !== undefined) allowed.storeCode = String(body.storeCode).trim();
    if (body.acctgStoreNo !== undefined) allowed.acctgStoreNo = String(body.acctgStoreNo).trim();
    if (body.make !== undefined) allowed.make = String(body.make).trim();
    if (body.accountEmail !== undefined) allowed.accountEmail = String(body.accountEmail).trim();
    if (body.groupCode !== undefined) allowed.groupCode = String(body.groupCode).trim();
    if (body.status !== undefined) allowed.status = String(body.status).trim();
    if (body.licenceExpiry !== undefined) allowed.licenceExpiry = String(body.licenceExpiry).trim();
    if (body.parentExpiry !== undefined) allowed.parentExpiry = String(body.parentExpiry).trim();
    if (body.parentId !== undefined) {
      allowed.parentId = body.parentId === null || body.parentId === ('' as any) ? undefined : Number(body.parentId);
    }

    const updated = await this.dealerModel
      .findOneAndUpdate(
        { id },
        {
          $set: allowed,
          $setOnInsert: {
            id,
            name: fb?.name || `Dealer ${id}`,
            isGroup: fb?.isGroup ?? false,
          },
        },
        { upsert: true, new: true },
      )
      .lean()
      .exec();

    return this.mapDealer(updated, fb);
  }
}
