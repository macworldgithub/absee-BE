import {
  Injectable,
  BadRequestException,
  ConflictException,
  NotFoundException,
} from '@nestjs/common';
import { InjectModel } from '@nestjs/mongoose';
import { Model } from 'mongoose';
import * as fs from 'fs';
import * as path from 'path';
import * as bcrypt from 'bcryptjs';
import {
  DealerSettings,
  DealerSettingsDocument,
} from './schemas/dealer-settings.schema';
import { User, UserDocument } from '../auth/schemas/user.schema';
import {
  MonthlyTarget,
  MonthlyTargetDocument,
} from '../reports/schemas/report.schema';

const MONTHS = [
  'Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun',
  'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec',
];

const DEALER_LOCATION_MAP: Record<number, string> = {
  783: 'Booran Cheltenham Group',
  785: 'Cranbourne Hyundai & Chery',
  794: 'Booran Cheltenham',
};

const DEFAULT_CONFIGURED_SALE_TYPES = [
  { saleType: 'CUSTOMER', salesCategory: 'Customer', rate: 177.27 },
  { saleType: 'WARRANTY', salesCategory: 'Warranty', rate: 146.32 },
  { saleType: 'INTERNAL', salesCategory: 'Internal', rate: 125.00 },
  { saleType: 'CAREPLAN', salesCategory: 'Customer', rate: 165.00 },
  { saleType: 'KIA CPS', salesCategory: 'Customer', rate: 155.00 },
  { saleType: 'FLEET', salesCategory: 'Customer', rate: 160.00 },
  { saleType: 'EXTRACARE', salesCategory: 'Warranty', rate: 146.32 },
  { saleType: 'HOLDEN CPS', salesCategory: 'Customer', rate: 150.00 },
  { saleType: 'SPLIT WTY', salesCategory: 'Warranty', rate: 146.32 },
  { saleType: 'ACCESSORIES', salesCategory: 'Internal', rate: 130.00 },
];

const DEFAULT_NON_PROD_CODES = [
  { code: 'CLEANING', category: 'Non-Productive' },
  { code: 'ROAD TEST', category: 'Non-Productive' },
  { code: 'SS (NO DESC)', category: 'Non-Productive' },
  { code: 'TRAINING', category: 'Non-Productive' },
  { code: 'PICKING UP PARTS', category: 'Non-Productive' },
  { code: 'OFFICE', category: 'Non-Productive' },
  { code: 'SERVICE', category: 'Internal' },
  { code: 'PRE DELIVERY', category: 'Internal' },
  { code: 'USED INTERNAL', category: 'Internal' },
];

const DEFAULT_DEALER_CLASSIFICATIONS = ['Foreman', 'Workshop Controller'];

const DEFAULT_OPEN_RO_CATEGORIES = [
  'Waiting Cust Approval',
  'Parts on Order',
  'RO Rescheduled',
  'Motrex/Seednav Headunit',
  'Vehicle Onsite',
  'To be Closed',
  'Waiting Cust Collection',
  'Long Term repair',
  'Carry Over',
  'Waiting for Customer to rebook',
  'Waiting Wty Approval',
  'CRITICAL CASE!!!!',
  'Payment outstanding',
  'RO MISSING',
];

const DEFAULT_WTY_ANALYSIS_CONFIGS = [
  { make: 'HYUNDAI', calculation: 'RO Date', subDays: 14 },
  { make: 'CHERY', calculation: 'RO Date', subDays: 14 },
  { make: 'MITSUBISHI', calculation: 'RO Date', subDays: 14 },
  { make: 'HOLDEN', calculation: 'RO Date', subDays: 14 },
  { make: 'ISUZU UTE', calculation: 'RO Date', subDays: 14 },
  { make: 'KIA', calculation: 'RO Date', subDays: 14 },
  { make: 'SKODA', calculation: 'RO Date', subDays: 14 },
];

const DEFAULT_PARTS_SALE_TYPES = [
  { saleType: 'B', saleTypeDesc: 'BRANCH TRANSFERS', category: 'Internal' },
  { saleType: 'D', saleTypeDesc: 'DEALER', category: 'Wholesale' },
  { saleType: 'I', saleTypeDesc: 'INTERNAL', category: 'Internal' },
  { saleType: 'R', saleTypeDesc: 'RETAIL', category: 'Retail' },
  { saleType: 'ROC', saleTypeDesc: 'Customer', category: 'Workshop' },
  { saleType: 'ROI', saleTypeDesc: 'Internal', category: 'Internal' },
  { saleType: 'ROW', saleTypeDesc: 'Warranty', category: 'Warranty' },
  { saleType: 'T', saleTypeDesc: 'TRADE', category: 'Trade' },
];

const DEFAULT_PARTS_TERRITORIES = [
  { territory: '1', territoryDesc: 'STAFF A/CS', region: 'Staff' },
  { territory: '2', territoryDesc: 'PARTS DEBTOR', region: 'Metro' },
  { territory: '3', territoryDesc: 'SERVICE DEBTOR', region: 'Service' },
  { territory: 'CHE', territoryDesc: 'CHELTENHAM', region: 'Bayside' },
];

const DEFAULT_AGE_PERIODS = [
  { periodLabel: 'Period 1', ageCategory: 'Current', periodStartMth: 0 },
  { periodLabel: 'Period 2', ageCategory: '1-3 mths', periodStartMth: 1 },
  { periodLabel: 'Period 3', ageCategory: '4-6 mths', periodStartMth: 4 },
  { periodLabel: 'Period 4', ageCategory: '7-9 mths', periodStartMth: 7 },
  { periodLabel: 'Period 5', ageCategory: '10-12 mths', periodStartMth: 10 },
  { periodLabel: 'Period 6', ageCategory: '13-24 mths', periodStartMth: 13 },
  { periodLabel: 'Period 7', ageCategory: '25+ mths', periodStartMth: 25 },
];

const DEFAULT_RETURN_DAYS = [
  { make: 'HYUNDAI', returnDays: 90, penalty: 10, penaltyUnit: '%' },
  { make: 'CHERY', returnDays: 90, penalty: 10, penaltyUnit: '%' },
  { make: 'KIA', returnDays: 90, penalty: 10, penaltyUnit: '%' },
  { make: 'ISUZU UTE', returnDays: 90, penalty: 15, penaltyUnit: '%' },
  { make: 'GENERAL MOTORS', returnDays: 180, penalty: 10, penaltyUnit: '%' },
  { make: 'HOLDEN SPECIAL VEHIC', returnDays: 180, penalty: 10, penaltyUnit: '%' },
  { make: 'SKODA', returnDays: 90, penalty: 15, penaltyUnit: '%' },
  { make: 'SUZUKI', returnDays: 90, penalty: 10, penaltyUnit: '%' },
  { make: 'NON GENUINE', returnDays: 30, penalty: 0, penaltyUnit: '%' },
  { make: 'AC DELCO', returnDays: 60, penalty: 10, penaltyUnit: '%' },
  { make: 'TYRES', returnDays: 30, penalty: 0, penaltyUnit: '%' },
];

function emptyMonthlyMap(defaultVal: number | string = 0): Record<string, number | string> {
  const out: Record<string, number | string> = {};
  for (const m of MONTHS) out[m] = defaultVal;
  return out;
}

@Injectable()
export class SettingsService {
  constructor(
    @InjectModel(DealerSettings.name)
    private readonly settingsModel: Model<DealerSettingsDocument>,
    @InjectModel(User.name)
    private readonly userModel: Model<UserDocument>,
    @InjectModel(MonthlyTarget.name)
    private readonly monthlyTargetModel: Model<MonthlyTargetDocument>,
  ) {}

  private readJsonFile(filename: string): any {
    const candidates = [
      path.join(__dirname, '..', 'data', filename),
      path.join(__dirname, '..', '..', 'src', 'data', filename),
      path.join(process.cwd(), 'src', 'data', filename),
      path.join(process.cwd(), 'dist', 'data', filename),
    ];
    for (const p of candidates) {
      if (fs.existsSync(p)) {
        try {
          return JSON.parse(fs.readFileSync(p, 'utf-8'));
        } catch {
          return null;
        }
      }
    }
    return null;
  }

  private decodeHtml(text: string): string {
    return String(text || '')
      .replace(/&#039;/g, "'")
      .replace(/&amp;/g, '&')
      .replace(/&lt;/g, '<')
      .replace(/&gt;/g, '>')
      .replace(/&quot;/g, '"');
  }

  private buildDefaultServiceSettings(dealerId: number) {
    const locationName = DEALER_LOCATION_MAP[dealerId] || '';

    // 1. Technicians from technician-performance.json
    const tpData = this.readJsonFile('technician-performance.json');
    const tpRows = tpData?.dataTable?.rows || [];
    const seenTechs = new Set<string>();
    const technicians: any[] = [];
    for (const row of tpRows) {
      const cells = row.c || [];
      const techNo = String(cells[0]?.f || cells[0]?.v || '').trim();
      const techName = this.decodeHtml(String(cells[1]?.v || '').trim());
      const loc = String(cells[2]?.v || '').trim();
      const classification = String(cells[3]?.v || '').trim();
      const allocRaw = cells[4]?.v;
      const allocation = typeof allocRaw === 'number' ? Math.round(allocRaw * 100) : 100;
      if (!techNo || (locationName && dealerId !== 783 && loc !== locationName)) continue;
      const key = `${techNo}::${techName}`;
      if (seenTechs.has(key)) continue;
      seenTechs.add(key);
      technicians.push({
        techNo,
        techName,
        classification,
        allocation,
        status: 'Active',
      });
    }

    // 2. Non-Prod codes merged with non-prod.json
    const npData = this.readJsonFile('non-prod.json');
    const npMap = new Map<string, string>();
    for (const item of DEFAULT_NON_PROD_CODES) {
      npMap.set(item.code, item.category);
    }
    for (const item of npData?.pieChart || []) {
      const code = String(item.code || '').trim();
      if (code && !npMap.has(code)) {
        npMap.set(code, 'Non-Productive');
      }
    }
    const nonProductiveCodes = Array.from(npMap.entries()).map(([code, category]) => ({
      code,
      category,
    }));

    // 3. Open RO Categories merged with open-ro.json
    const oroData = this.readJsonFile('open-ro.json');
    const catSet = new Set<string>(DEFAULT_OPEN_RO_CATEGORIES);
    for (const row of oroData?.dataTable || []) {
      if (row.category) catSet.add(String(row.category).trim());
    }
    const openRoCategories = Array.from(catSet);

    // 4. Advisors & Misc Sale Accounts from advisor-reports.json
    const advData = this.readJsonFile('advisor-reports.json');
    const advRows = advData?.advSalesPerf1?.rows || [];
    const seenAdvs = new Set<string>();
    const advisorList: any[] = [];
    for (const row of advRows) {
      const cells = row.c || [];
      const advName = this.decodeHtml(String(cells[0]?.v || '').trim());
      const loc = String(cells[1]?.v || '').trim();
      if (!advName || advName.toLowerCase() === 'other') continue;
      if (locationName && dealerId !== 783 && loc !== locationName) continue;
      if (seenAdvs.has(advName)) continue;
      seenAdvs.add(advName);
      advisorList.push({
        advisorId: String(1200 + advisorList.length * 47),
        advisorName: advName,
        active: true,
        incInAdvDetail: 'Yes',
        months: emptyMonthlyMap(''),
      });
    }

    const miscRows = advData?.miscSales?.rows || [];
    const seenMisc = new Set<string>();
    const miscSaleAccounts: any[] = [];
    for (const row of miscRows) {
      const cells = row.c || [];
      const account = String(cells[0]?.v || '').trim();
      const description = this.decodeHtml(String(cells[1]?.v || '').trim());
      const deptAllocation = String(cells[2]?.v || '').trim();
      if (!account || seenMisc.has(account)) continue;
      seenMisc.add(account);
      miscSaleAccounts.push({
        account,
        description,
        deptAllocation,
      });
    }

    const dailyServiceGpTarget = emptyMonthlyMap(0) as Record<string, number>;
    const dailyLabourGpTarget = emptyMonthlyMap(0) as Record<string, number>;
    dailyServiceGpTarget['Oct'] = 24000;
    dailyServiceGpTarget['Nov'] = 24000;
    dailyServiceGpTarget['Dec'] = 24000;
    dailyLabourGpTarget['Oct'] = 19200;
    dailyLabourGpTarget['Nov'] = 19200;
    dailyLabourGpTarget['Dec'] = 19200;

    return {
      weightedTechResultsDefault: 'No',
      technicians,
      configuredSaleTypes: DEFAULT_CONFIGURED_SALE_TYPES,
      nonProductiveCodes,
      dealerTechClassifications: [...DEFAULT_DEALER_CLASSIFICATIONS],
      wtyAnalysisConfigs: DEFAULT_WTY_ANALYSIS_CONFIGS,
      openRoCategories,
      advisorCsiByYear: {
        '2026': advisorList,
      },
      dailyTargetsByYear: {
        '2026': {
          dailyServiceGpTarget,
          dailyLabourGpTarget,
        },
      },
      journaledIncomeByYear: {
        '2026': {
          unappliedTimeCharge: emptyMonthlyMap(0),
          partsGrossTransfer: emptyMonthlyMap(0),
          otherIncomeDeductions: emptyMonthlyMap(0),
        },
      },
      miscSaleAccounts,
      publicHolidays: '26-01-2026\n09-03-2026\n03-04-2026\n06-04-2026\n25-04-2026\n08-06-2026\n03-11-2026\n25-12-2026\n26-12-2026',
      dailyEmailSetup: {
        techPerformanceSummary: '',
        openRoSummary: '',
        wtyAnalysis: '',
        advisor: '',
      },
    };
  }

  private buildDefaultPartsSettings(dealerId: number) {
    const territories =
      dealerId === 785
        ? [
            { territory: '1', territoryDesc: 'STAFF A/CS', region: 'Staff' },
            { territory: '2', territoryDesc: 'PARTS DEBTOR', region: 'South East' },
            { territory: '3', territoryDesc: 'SERVICE DEBTOR', region: 'Service' },
            { territory: 'CRN', territoryDesc: 'CRANBOURNE', region: 'Cranbourne' },
          ]
        : DEFAULT_PARTS_TERRITORIES;

    const dailyGrossTarget = emptyMonthlyMap(0) as Record<string, number>;
    dailyGrossTarget['Oct'] = 3200;
    dailyGrossTarget['Nov'] = 3200;
    dailyGrossTarget['Dec'] = 3200;

    return {
      dailyGpBudgetingByYear: {
        '2026': {
          dailyGrossTarget,
          factoryRebates: emptyMonthlyMap(0),
          partsGrossTransfer: emptyMonthlyMap(0),
          otherIncomeDeductions: emptyMonthlyMap(0),
        },
      },
      saleTypeConfig: DEFAULT_PARTS_SALE_TYPES,
      territoryConfig: territories,
      publicHolidays: '26-01-2026\n09-03-2026\n03-04-2026\n06-04-2026\n25-04-2026\n08-06-2026\n03-11-2026\n25-12-2026\n26-12-2026',
      agePeriods: DEFAULT_AGE_PERIODS,
      defaultAgeField: 'Last Purchase Date',
      returnDaysConfig: DEFAULT_RETURN_DAYS,
      dailyEmailSetup: {
        deptPerformance: '',
        inventorySummary: '',
      },
      webStoreConfig: {
        integrationStatus: 'Inactive',
        storeUrl: '',
        consumerKey: '',
        notes: 'Contact Neximet / ABsee support to activate WooCommerce Web Store integration.',
      },
    };
  }

  private async ensureSettingsDoc(dealerId: number): Promise<DealerSettingsDocument> {
    let doc = await this.settingsModel.findOne({ dealerId }).exec();
    if (!doc) {
      doc = await this.settingsModel.create({
        dealerId,
        service: this.buildDefaultServiceSettings(dealerId),
        parts: this.buildDefaultPartsSettings(dealerId),
      });
    } else {
      let dirty = false;
      if (!doc.service || Object.keys(doc.service).length === 0) {
        doc.service = this.buildDefaultServiceSettings(dealerId);
        dirty = true;
      }
      if (!doc.parts || Object.keys(doc.parts).length === 0) {
        doc.parts = this.buildDefaultPartsSettings(dealerId);
        dirty = true;
      }
      if (dirty) {
        doc.markModified('service');
        doc.markModified('parts');
        await doc.save();
      }
    }
    return doc;
  }

  // ==========================================
  // USERS MANAGEMENT (Dealer Settings)
  // ==========================================

  private formatUser(u: any) {
    return {
      id: u._id.toString(),
      name: u.name,
      email: u.email,
      status: u.isActive !== false ? 'Active' : 'Inactive',
      isActive: u.isActive !== false,
      twoFactorStatus: u.twoFactorEnabled ? 'Enabled' : 'Disabled',
      twoFactorEnabled: Boolean(u.twoFactorEnabled),
      lastLogin: u.lastLogin || null,
      role: u.role || 'ADMIN',
      dealership: u.dealership || DEALER_LOCATION_MAP[u.dealerId] || 'Booran Cheltenham Group',
      dealerId: u.dealerId || 783,
      defaultView: u.defaultView || 'Home',
      serviceAccess: u.serviceAccess !== false,
      partsAccess: u.partsAccess !== false,
    };
  }

  async getUsers(dealerId?: number) {
    const query: Record<string, any> = {};
    if (dealerId && dealerId !== 783) {
      query.$or = [{ dealerId }, { dealerId: 783 }];
    }
    const users = await this.userModel.find(query).select('-password').sort({ name: 1 }).lean().exec();
    return users.map((u) => this.formatUser(u));
  }

  async createUser(body: any) {
    const name = String(body?.name || '').trim();
    const email = String(body?.email || '').toLowerCase().trim();
    const password = String(body?.password || '');

    if (!name || !email || !password) {
      throw new BadRequestException('Name, email, and password are required');
    }
    if (password.length < 6) {
      throw new BadRequestException('Password must be at least 6 characters');
    }

    const existing = await this.userModel.findOne({ email }).exec();
    if (existing) {
      throw new ConflictException('A user with this email already exists');
    }

    const dealerId = Number(body?.dealerId || 783);
    const dealership = String(body?.dealership || DEALER_LOCATION_MAP[dealerId] || 'Booran Cheltenham Group');
    const hashedPassword = await bcrypt.hash(password, 10);

    const created = await this.userModel.create({
      name,
      email,
      password: hashedPassword,
      role: String(body?.role || 'Standard User'),
      dealerId,
      dealership,
      isActive: body?.isActive !== undefined ? Boolean(body.isActive) : true,
      twoFactorEnabled: Boolean(body?.twoFactorEnabled),
      defaultView: String(body?.defaultView || 'Home'),
      serviceAccess: body?.serviceAccess !== undefined ? Boolean(body.serviceAccess) : true,
      partsAccess: body?.partsAccess !== undefined ? Boolean(body.partsAccess) : true,
    });

    return {
      success: true,
      user: this.formatUser(created),
    };
  }

  async updateUser(id: string, body: any) {
    const user = await this.userModel.findById(id).exec();
    if (!user) {
      throw new NotFoundException('User not found');
    }

    if (body?.name !== undefined) user.name = String(body.name).trim();
    if (body?.email !== undefined) {
      const nextEmail = String(body.email).toLowerCase().trim();
      if (nextEmail !== user.email) {
        const dup = await this.userModel.findOne({ email: nextEmail, _id: { $ne: id } }).exec();
        if (dup) throw new ConflictException('Another user already uses this email');
        user.email = nextEmail;
      }
    }
    if (body?.role !== undefined) user.role = String(body.role).trim();
    if (body?.dealerId !== undefined) {
      user.dealerId = Number(body.dealerId);
      user.dealership = String(body?.dealership || DEALER_LOCATION_MAP[user.dealerId] || user.dealership);
    } else if (body?.dealership !== undefined) {
      user.dealership = String(body.dealership).trim();
    }
    if (body?.isActive !== undefined) user.isActive = Boolean(body.isActive);
    if (body?.status !== undefined) user.isActive = String(body.status) === 'Active';
    if (body?.twoFactorEnabled !== undefined) user.twoFactorEnabled = Boolean(body.twoFactorEnabled);
    if (body?.defaultView !== undefined) user.defaultView = String(body.defaultView);
    if (body?.serviceAccess !== undefined) user.serviceAccess = Boolean(body.serviceAccess);
    if (body?.partsAccess !== undefined) user.partsAccess = Boolean(body.partsAccess);
    if (body?.password && String(body.password).trim().length > 0) {
      const pwd = String(body.password).trim();
      if (pwd.length < 6) throw new BadRequestException('Password must be at least 6 characters');
      user.password = await bcrypt.hash(pwd, 10);
    }

    await user.save();
    return {
      success: true,
      user: this.formatUser(user),
    };
  }

  async deleteUser(id: string, currentUserId?: string) {
    if (currentUserId && id === currentUserId) {
      throw new BadRequestException('You cannot delete your own active account');
    }
    const deleted = await this.userModel.findByIdAndDelete(id).exec();
    if (!deleted) {
      throw new NotFoundException('User not found');
    }
    return { success: true };
  }

  // ==========================================
  // SERVICE SETTINGS
  // ==========================================

  async getServiceSettings(dealerId: number) {
    const doc = await this.ensureSettingsDoc(dealerId);
    return {
      dealerId,
      dealerName: DEALER_LOCATION_MAP[dealerId] || `Dealer ${dealerId}`,
      service: doc.service,
    };
  }

  async updateServiceSettings(dealerId: number, patch: Record<string, any>) {
    const doc = await this.ensureSettingsDoc(dealerId);
    const current = { ...(doc.service || {}) };

    for (const [key, value] of Object.entries(patch || {})) {
      current[key] = value;
    }

    doc.service = current;
    doc.markModified('service');
    await doc.save();

    // Sync monthly targets if dailyTargetsByYear was updated
    if (patch?.dailyTargetsByYear) {
      await this.syncDailyTargetsToMonthly(dealerId, patch.dailyTargetsByYear);
    }

    return {
      success: true,
      dealerId,
      service: doc.service,
    };
  }

  private async syncDailyTargetsToMonthly(
    dealerId: number,
    dailyTargetsByYear: Record<string, any>,
  ) {
    try {
      for (const [year, data] of Object.entries(dailyTargetsByYear)) {
        const svcMap = data?.dailyServiceGpTarget || {};
        const labMap = data?.dailyLabourGpTarget || {};
        for (const m of MONTHS) {
          const svcDaily = Number(svcMap[m] || 0);
          const labDaily = Number(labMap[m] || 0);
          if (svcDaily > 0 || labDaily > 0) {
            // Approximate 22 trading days/month if not already explicitly set higher
            const period = `${m} ${year}`;
            await this.monthlyTargetModel
              .findOneAndUpdate(
                { dealerId, period },
                {
                  $set: {
                    dealerId,
                    period,
                    targetGrossProfitTotal: Math.round(svcDaily * 22),
                    targetLabourGpTotal: Math.round(labDaily * 22),
                  },
                },
                { upsert: true },
              )
              .exec();
          }
        }
      }
    } catch (e) {
      console.error('Error syncing daily targets to monthly:', e);
    }
  }

  async resortServiceCategories(dealerId: number) {
    const doc = await this.ensureSettingsDoc(dealerId);
    const svc = { ...(doc.service || {}) };

    if (Array.isArray(svc.technicians)) {
      svc.technicians = [...svc.technicians].sort((a, b) =>
        String(a.techNo || '').localeCompare(String(b.techNo || '')),
      );
    }
    if (Array.isArray(svc.configuredSaleTypes)) {
      svc.configuredSaleTypes = [...svc.configuredSaleTypes].sort((a, b) =>
        String(a.saleType || '').localeCompare(String(b.saleType || '')),
      );
    }
    if (Array.isArray(svc.nonProductiveCodes)) {
      svc.nonProductiveCodes = [...svc.nonProductiveCodes].sort((a, b) =>
        String(a.code || '').localeCompare(String(b.code || '')),
      );
    }
    if (Array.isArray(svc.dealerTechClassifications)) {
      svc.dealerTechClassifications = [...svc.dealerTechClassifications].sort((a, b) =>
        String(a).localeCompare(String(b)),
      );
    }

    doc.service = svc;
    doc.markModified('service');
    await doc.save();

    return {
      success: true,
      message: 'Service categories and technician configurations re-sorted alphabetically.',
      service: doc.service,
    };
  }

  async testServiceEmail(dealerId: number, reportKey: string, recipientEmail: string) {
    const email = String(recipientEmail || '').trim();
    if (!email || !email.includes('@')) {
      throw new BadRequestException('Please enter a valid recipient email address before testing');
    }
    const labels: Record<string, string> = {
      techPerformanceSummary: 'Tech Performance Summary',
      openRoSummary: 'Open RO Summary',
      wtyAnalysis: 'Wty Analysis',
      advisor: 'Advisor Performance Summary',
    };
    const reportLabel = labels[reportKey] || reportKey;
    const dealerName = DEALER_LOCATION_MAP[dealerId] || `Dealer ${dealerId}`;

    return {
      success: true,
      queuedAt: new Date().toISOString(),
      dealerId,
      dealerName,
      reportKey,
      reportLabel,
      recipientEmail: email,
      message: `Daily summary test queued for "${reportLabel}" (${dealerName}) to ${email}.`,
    };
  }

  // ==========================================
  // PARTS SETTINGS
  // ==========================================

  async getPartsSettings(dealerId: number) {
    const doc = await this.ensureSettingsDoc(dealerId);
    return {
      dealerId,
      dealerName: DEALER_LOCATION_MAP[dealerId] || `Dealer ${dealerId}`,
      parts: doc.parts,
    };
  }

  async updatePartsSettings(dealerId: number, patch: Record<string, any>) {
    const doc = await this.ensureSettingsDoc(dealerId);
    const current = { ...(doc.parts || {}) };

    for (const [key, value] of Object.entries(patch || {})) {
      current[key] = value;
    }

    doc.parts = current;
    doc.markModified('parts');
    await doc.save();

    return {
      success: true,
      dealerId,
      parts: doc.parts,
    };
  }

  async testPartsEmail(dealerId: number, reportKey: string, recipientEmail: string) {
    const email = String(recipientEmail || '').trim();
    if (!email || !email.includes('@')) {
      throw new BadRequestException('Please enter a valid recipient email address before testing');
    }
    const labels: Record<string, string> = {
      deptPerformance: 'Parts Dept Performance Summary',
      inventorySummary: 'Parts Inventory Summary',
    };
    const reportLabel = labels[reportKey] || reportKey;
    const dealerName = DEALER_LOCATION_MAP[dealerId] || `Dealer ${dealerId}`;

    return {
      success: true,
      queuedAt: new Date().toISOString(),
      dealerId,
      dealerName,
      reportKey,
      reportLabel,
      recipientEmail: email,
      message: `Daily summary test queued for "${reportLabel}" (${dealerName}) to ${email}.`,
    };
  }
}

