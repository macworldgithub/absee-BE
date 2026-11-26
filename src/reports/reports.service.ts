import { Injectable } from '@nestjs/common';
import { InjectModel } from '@nestjs/mongoose';
import { Model } from 'mongoose';
import * as fs from 'fs';
import * as path from 'path';
import {
  Report,
  ReportDocument,
  SyncLog,
  SyncLogDocument,
  OpenRoNote,
  OpenRoNoteDocument,
  MonthlyTarget,
  MonthlyTargetDocument,
} from './schemas/report.schema';

@Injectable()
export class ReportsService {
  constructor(
    @InjectModel(Report.name)
    private readonly reportModel: Model<ReportDocument>,
    @InjectModel(SyncLog.name)
    private readonly syncLogModel: Model<SyncLogDocument>,
    @InjectModel(OpenRoNote.name)
    private readonly openRoNoteModel: Model<OpenRoNoteDocument>,
    @InjectModel(MonthlyTarget.name)
    private readonly monthlyTargetModel: Model<MonthlyTargetDocument>,
  ) {}

  private async findReportFromDb(
    reportType: string,
    dealerId?: number,
    period?: string,
  ): Promise<any | null> {
    try {
      const targetDealerId = dealerId ? Number(dealerId) : 783;
      const cleanPeriod = period ? period.replace(/^Current Report:\s*/i, '').trim() : '';
      const query: Record<string, any> = {
        reportType,
        dealerId: targetDealerId,
      };
      if (cleanPeriod && cleanPeriod.toLowerCase() !== 'latest') {
        query.period = cleanPeriod;
      }
      const doc = await this.reportModel
        .findOne(query)
        .sort({ dateEnd: -1, updatedAt: -1 })
        .lean()
        .exec();
      if (doc && doc.data) {
        return {
          ...doc.data,
          _source: doc.source || 'eraPower',
          _syncedAt: (doc as any).updatedAt || null,
        };
      }
    } catch (e) {
      console.error(`MongoDB lookup error for ${reportType}:`, e);
    }
    return null;
  }

  private getDataPath(filename: string): string {
    const candidates = [
      path.join(__dirname, '..', 'data', filename),
      path.join(__dirname, '..', '..', 'src', 'data', filename),
      path.join(process.cwd(), 'src', 'data', filename),
      path.join(process.cwd(), 'dist', 'data', filename),
    ];
    for (const p of candidates) {
      if (fs.existsSync(p)) return p;
    }
    return candidates[0];
  }

  private readJsonFile(filename: string): any {
    try {
      const fullPath = this.getDataPath(filename);
      if (fs.existsSync(fullPath)) {
        const raw = fs.readFileSync(fullPath, 'utf-8');
        return JSON.parse(raw);
      }
    } catch (e) {
      console.error(`Error reading ${filename}:`, e);
    }
    return null;
  }

  async getPeriods(): Promise<string[]> {
    const defaults = [
      'Oct 2026', 'Sep 2026', 'Aug 2026', 'Jul 2026', 'Jun 2026',
      'May 2026', 'Apr 2026', 'Mar 2026', 'Feb 2026', 'Jan 2026',
      'Dec 2025', 'Nov 2025', 'Oct 2025',
    ];
    try {
      const rows = await this.reportModel
        .aggregate([
          { $group: { _id: '$period', maxEnd: { $max: '$dateEnd' } } },
          { $sort: { maxEnd: -1 } },
        ])
        .exec();
      const dbPeriods = rows.map((r) => r._id).filter(Boolean);
      const merged = Array.from(new Set([...dbPeriods, ...defaults]));
      return merged;
    } catch (e) {
      return defaults;
    }
  }

  async getTechWip(dealerId?: number, period?: string) {
    const fromDb = await this.findReportFromDb('tech-wip', dealerId, period);
    if (fromDb) return fromDb;

    const data = this.readJsonFile('tech-wip.json');
    if (!data) return { error: 'Tech WIP data not available' };
    let technicians = data.technicians || [];
    let chartData = data.chartData || [];
    let dealerships = data.dealerships || [];
    let totals = data.totals || {};

    if (dealerId === 785) {
      // Cranbourne Hyundai & Chery
      technicians = technicians.filter((t: any) => t.location && t.location.includes('Cranbourne'));
      chartData = chartData.filter((c: any) => technicians.some((t: any) => t.techName === c.techName));
      dealerships = dealerships.filter((d: any) => d.dealership && d.dealership.includes('Cranbourne'));
      const attendHrs = technicians.reduce((s: number, t: any) => s + (t.attendHrs || 0), 0);
      const soldHrs = technicians.reduce((s: number, t: any) => s + (t.soldHrs || 0), 0);
      const clockHrs = technicians.reduce((s: number, t: any) => s + (t.clockHrs || 0), 0);
      const wipHrs = technicians.reduce((s: number, t: any) => s + (t.wipHrs || 0), 0);
      totals = {
        attendHrs: Number(attendHrs.toFixed(2)),
        soldHrs: Number(soldHrs.toFixed(2)),
        clockHrs: Number(clockHrs.toFixed(2)),
        wipHrs: Number(wipHrs.toFixed(2)),
        avgEfficiency: attendHrs > 0 ? Number(((soldHrs / attendHrs) * 100).toFixed(2)) : 0,
      };
    } else if (dealerId === 794) {
      // Booran Cheltenham
      technicians = technicians.filter((t: any) => t.location && t.location.includes('Cheltenham'));
      chartData = chartData.filter((c: any) => technicians.some((t: any) => t.techName === c.techName));
      dealerships = dealerships.filter((d: any) => d.dealership && d.dealership.includes('Cheltenham'));
      const attendHrs = technicians.reduce((s: number, t: any) => s + (t.attendHrs || 0), 0);
      const soldHrs = technicians.reduce((s: number, t: any) => s + (t.soldHrs || 0), 0);
      const clockHrs = technicians.reduce((s: number, t: any) => s + (t.clockHrs || 0), 0);
      const wipHrs = technicians.reduce((s: number, t: any) => s + (t.wipHrs || 0), 0);
      totals = {
        attendHrs: Number(attendHrs.toFixed(2)),
        soldHrs: Number(soldHrs.toFixed(2)),
        clockHrs: Number(clockHrs.toFixed(2)),
        wipHrs: Number(wipHrs.toFixed(2)),
        avgEfficiency: attendHrs > 0 ? Number(((soldHrs / attendHrs) * 100).toFixed(2)) : 0,
      };
    }

    return {
      ...data,
      selectedPeriod: period || data.period,
      technicians,
      chartData,
      dealerships,
      totals,
    };
  }

  async getTechnicianPerformance(dealerId?: number, period?: string) {
    const fromDb = await this.findReportFromDb('technician-performance', dealerId, period);
    if (fromDb) return fromDb;

    const data = this.readJsonFile('technician-performance.json') || {};
    let rows = data?.dataTable?.rows || [];
    let chartTable1Rows = data?.chartTable1?.rows || [];
    let chartTable2Rows = data?.chartTable2?.rows || [];

    const cheltenhamSummary = {
      location: 'Booran Cheltenham',
      techCount: 30,
      attendHrs: 2103.75,
      wipChange: -136.19,
      availHrs: 2239.94,
      soldHrs: 2595.62,
      clockHrs: 2227.71,
      nonProdHrs: 47.73,
      unappHrs: -35.50,
      labourSales: 386195.05,
      labourGP: 293535.92,
      labGPPercent: 76.01,
      docs: 2804,
      productivity: 99.45,
      efficiency: 116.52,
      chargeEff: 115.88,
    };

    const cranbourneSummary = {
      location: 'Cranbourne Hyundai & Chery',
      techCount: 23,
      attendHrs: 1625.89,
      wipChange: 339.34,
      availHrs: 1286.55,
      soldHrs: 1213.68,
      clockHrs: 1165.70,
      nonProdHrs: 34.98,
      unappHrs: 85.87,
      labourSales: 192646.95,
      labourGP: 152990.22,
      labGPPercent: 79.41,
      docs: 1966,
      productivity: 90.61,
      efficiency: 104.12,
      chargeEff: 94.34,
    };

    let dealershipSummaries = [cheltenhamSummary, cranbourneSummary];
    let totals = {
      attendHrs: 3729.64,
      wipChange: 203.15,
      availHrs: 3526.49,
      soldHrs: 3809.30,
      clockHrs: 3393.41,
      nonProdHrs: 82.71,
      unappHrs: 50.37,
      labourSales: 578842.00,
      labourGP: 446526.14,
      labGPPercent: 77.14,
      docs: 4770,
      productivity: 96.23,
      efficiency: 112.26,
      chargeEff: 108.02,
    };

    let averages = {
      attendHrs: 70.37,
      wipChange: 3.83,
      availHrs: 66.54,
      soldHrs: 71.87,
      clockHrs: 64.03,
      nonProdHrs: 1.56,
      unappHrs: 0.95,
      labourSales: 10921.55,
      labourGP: 8425.02,
      labGPPercent: 90.0,
    };

    if (dealerId === 785) {
      // Cranbourne Hyundai & Chery
      const targetIndices: number[] = [];
      rows = rows.filter((r: any, idx: number) => {
        const isMatch = r?.c?.[2]?.v === 'Cranbourne Hyundai & Chery';
        if (isMatch) targetIndices.push(idx);
        return isMatch;
      });
      chartTable1Rows = chartTable1Rows.filter((_: any, idx: number) => targetIndices.includes(idx));
      chartTable2Rows = chartTable2Rows.filter((_: any, idx: number) => targetIndices.includes(idx));
      dealershipSummaries = [cranbourneSummary];
      totals = {
        attendHrs: cranbourneSummary.attendHrs,
        wipChange: cranbourneSummary.wipChange,
        availHrs: cranbourneSummary.availHrs,
        soldHrs: cranbourneSummary.soldHrs,
        clockHrs: cranbourneSummary.clockHrs,
        nonProdHrs: cranbourneSummary.nonProdHrs,
        unappHrs: cranbourneSummary.unappHrs,
        labourSales: cranbourneSummary.labourSales,
        labourGP: cranbourneSummary.labourGP,
        labGPPercent: cranbourneSummary.labGPPercent,
        docs: cranbourneSummary.docs,
        productivity: cranbourneSummary.productivity,
        efficiency: cranbourneSummary.efficiency,
        chargeEff: cranbourneSummary.chargeEff,
      };
      const count = cranbourneSummary.techCount;
      averages = {
        attendHrs: Number((totals.attendHrs / count).toFixed(2)),
        wipChange: Number((totals.wipChange / count).toFixed(2)),
        availHrs: Number((totals.availHrs / count).toFixed(2)),
        soldHrs: Number((totals.soldHrs / count).toFixed(2)),
        clockHrs: Number((totals.clockHrs / count).toFixed(2)),
        nonProdHrs: Number((totals.nonProdHrs / count).toFixed(2)),
        unappHrs: Number((totals.unappHrs / count).toFixed(2)),
        labourSales: Number((totals.labourSales / count).toFixed(2)),
        labourGP: Number((totals.labourGP / count).toFixed(2)),
        labGPPercent: totals.labGPPercent,
      };
    } else if (dealerId === 794) {
      // Booran Cheltenham
      const targetIndices: number[] = [];
      rows = rows.filter((r: any, idx: number) => {
        const isMatch = r?.c?.[2]?.v === 'Booran Cheltenham';
        if (isMatch) targetIndices.push(idx);
        return isMatch;
      });
      chartTable1Rows = chartTable1Rows.filter((_: any, idx: number) => targetIndices.includes(idx));
      chartTable2Rows = chartTable2Rows.filter((_: any, idx: number) => targetIndices.includes(idx));
      dealershipSummaries = [cheltenhamSummary];
      totals = {
        attendHrs: cheltenhamSummary.attendHrs,
        wipChange: cheltenhamSummary.wipChange,
        availHrs: cheltenhamSummary.availHrs,
        soldHrs: cheltenhamSummary.soldHrs,
        clockHrs: cheltenhamSummary.clockHrs,
        nonProdHrs: cheltenhamSummary.nonProdHrs,
        unappHrs: cheltenhamSummary.unappHrs,
        labourSales: cheltenhamSummary.labourSales,
        labourGP: cheltenhamSummary.labourGP,
        labGPPercent: cheltenhamSummary.labGPPercent,
        docs: cheltenhamSummary.docs,
        productivity: cheltenhamSummary.productivity,
        efficiency: cheltenhamSummary.efficiency,
        chargeEff: cheltenhamSummary.chargeEff,
      };
      const count = cheltenhamSummary.techCount;
      averages = {
        attendHrs: Number((totals.attendHrs / count).toFixed(2)),
        wipChange: Number((totals.wipChange / count).toFixed(2)),
        availHrs: Number((totals.availHrs / count).toFixed(2)),
        soldHrs: Number((totals.soldHrs / count).toFixed(2)),
        clockHrs: Number((totals.clockHrs / count).toFixed(2)),
        nonProdHrs: Number((totals.nonProdHrs / count).toFixed(2)),
        unappHrs: Number((totals.unappHrs / count).toFixed(2)),
        labourSales: Number((totals.labourSales / count).toFixed(2)),
        labourGP: Number((totals.labourGP / count).toFixed(2)),
        labGPPercent: totals.labGPPercent,
      };
    }

    return {
      ...data,
      alertMessage: 'INCOMPLETE DMS ATTENDANCE CLOCKING',
      idealProductivityTarget: 97.64,
      dataTable: {
        ...(data.dataTable || {}),
        rows,
      },
      chartTable1: {
        ...(data.chartTable1 || {}),
        rows: chartTable1Rows,
      },
      chartTable2: {
        ...(data.chartTable2 || {}),
        rows: chartTable2Rows,
      },
      dealershipSummaries,
      totals,
      averages,
    };
  }

  private extractPeriodLabel(raw?: string): string {
    if (!raw) {
      const now = new Date();
      return now.toLocaleDateString('en-US', { month: 'short', year: 'numeric' });
    }
    const s = raw.replace(/^Current Report:\s*/i, '').trim();
    const rangeMatch = s.match(/([A-Za-z]{3})\s+\d+,\s+(\d{4})$/);
    if (rangeMatch) return `${rangeMatch[1]} ${rangeMatch[2]}`;
    const shortMatch = s.match(/([A-Za-z]{3}\s+\d{4})/);
    return shortMatch ? shortMatch[1] : s;
  }

  async getTarget(dealerId?: number, period?: string) {
    const id = dealerId ? Number(dealerId) : 783;
    const pLabel = this.extractPeriodLabel(period);
    try {
      const direct = await this.monthlyTargetModel
        .findOne({ dealerId: id, period: pLabel })
        .lean()
        .exec();
      if (direct) return direct;
      if (id === 783) {
        const subs = await this.monthlyTargetModel
          .find({ dealerId: { $in: [785, 794] }, period: pLabel })
          .lean()
          .exec();
        if (subs.length > 0) {
          return {
            dealerId: 783,
            period: pLabel,
            targetGrossProfitTotal: subs.reduce((s, r) => s + (r.targetGrossProfitTotal || 0), 0),
            targetLabourGpTotal: subs.reduce((s, r) => s + (r.targetLabourGpTotal || 0), 0),
          };
        }
      }
    } catch (e) {
      console.error('Error reading target:', e);
    }
    return { dealerId: id, period: pLabel, targetGrossProfitTotal: 0, targetLabourGpTotal: 0 };
  }

  async saveTarget(body: any) {
    const dealerId = Number(body?.dealerId || 783);
    const period = this.extractPeriodLabel(body?.period);
    const targetGrossProfitTotal = Number(body?.targetGrossProfitTotal || 0);
    const targetLabourGpTotal = Number(body?.targetLabourGpTotal || 0);
    const doc = await this.monthlyTargetModel
      .findOneAndUpdate(
        { dealerId, period },
        { $set: { dealerId, period, targetGrossProfitTotal, targetLabourGpTotal } },
        { upsert: true, new: true },
      )
      .lean()
      .exec();
    return { success: true, target: doc };
  }

  async saveOpenRoNote(roNo: string, body: any) {
    const dealerId = Number(body?.dealerId || 783);
    const cleanRo = String(roNo).trim();
    const nowIso = new Date().toISOString();
    const nowDisplay = new Date().toLocaleDateString('en-GB', {
      day: '2-digit',
      month: '2-digit',
      year: '2-digit',
    });
    const update: Record<string, any> = {
      dealerId,
      roNo: cleanRo,
      last_update: nowDisplay,
      date_updated: nowIso,
    };
    if (body?.expected_close_date !== undefined) update.expected_close_date = String(body.expected_close_date);
    if (body?.category !== undefined) update.category = String(body.category);
    if (body?.wty_dept !== undefined) update.wty_dept = String(body.wty_dept);
    if (body?.advisor_notes !== undefined) update.advisor_notes = String(body.advisor_notes);

    const doc = await this.openRoNoteModel
      .findOneAndUpdate({ dealerId, roNo: cleanRo }, { $set: update }, { upsert: true, new: true })
      .lean()
      .exec();
    return { success: true, note: doc };
  }

  async getAdvisorReports(dealerId?: number, period?: string) {
    const fromDb = await this.findReportFromDb('advisor-reports', dealerId, period);
    let payload: any;
    if (fromDb) {
      payload = fromDb;
    } else {
      const data = this.readJsonFile('advisor-reports.json');
      if (!data) return { error: 'Advisor reports data not available' };

      const invoiceData = this.readJsonFile('advisor-invoices.json');
      let invoiceRows = invoiceData?.rows || [];
      const parsedDealerId = dealerId ? Number(dealerId) : 783;

      if (parsedDealerId === 785) {
        invoiceRows = invoiceRows.filter((r: any) => r[0] && r[0].includes('Cranbourne'));
      } else if (parsedDealerId === 794) {
        invoiceRows = invoiceRows.filter((r: any) => r[0] && r[0].includes('Cheltenham'));
      }

      payload = {
        ...data,
        invoiceData: {
          columns: invoiceData?.columns || [],
          rows: invoiceRows,
        },
      };
    }

    // Overlay saved Monthly Targets if configured
    const pLabel = this.extractPeriodLabel(period || payload.period);
    const target = await this.getTarget(dealerId, pLabel);
    const tGp = Number(target?.targetGrossProfitTotal || 0);
    const tLab = Number(target?.targetLabourGpTotal || 0);

    if ((tGp > 0 || tLab > 0) && payload.summary) {
      const summary = { ...payload.summary };
      const daysTraded = Math.max(1, Number(summary.daysTraded || 1));
      const totalWorkDays = Math.max(daysTraded, Number(summary.totalWorkDays || 22));
      const remDays = Math.max(1, totalWorkDays - daysTraded);

      if (tGp > 0) {
        const dailyTarget = tGp / totalWorkDays;
        summary.targetGrossProfitTotal = Number(tGp.toFixed(2));
        summary.mtdPercentOfTarget = Number(((Number(summary.mtdGrossProfitTotal || 0) / tGp) * 100).toFixed(1));
        summary.svcDailyGrossTarget = Number(dailyTarget.toFixed(2));
        summary.requiredDailyGpToTarget = Number(((tGp - Number(summary.mtdGrossProfitTotal || 0)) / remDays).toFixed(2));

        let mtdTgt = 0;
        payload = {
          ...payload,
          dailyRecords: (payload.dailyRecords || []).map((r: any) => {
            if (r.isHoliday || r.dailyActual === '-') return r;
            mtdTgt += dailyTarget;
            const dAct = parseFloat(String(r.dailyActual).replace(/,/g, '')) || 0;
            const mAct = parseFloat(String(r.mtdActual).replace(/,/g, '')) || 0;
            return {
              ...r,
              actVsDailyTarget: (dAct - dailyTarget).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 }),
              mtdTarget: mtdTgt.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 }),
              actVsMthTarget: (mAct - mtdTgt).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 }),
            };
          }),
        };
      }

      if (tLab > 0 && payload.dailyLabourSummary) {
        const lSum = { ...payload.dailyLabourSummary };
        const dailyLabTgt = tLab / totalWorkDays;
        lSum.targetLabourGpTotal = Number(tLab.toFixed(2));
        lSum.mtdPercentOfTarget = Number(((Number(lSum.mtdLabourGpTotal || 0) / tLab) * 100).toFixed(1));
        lSum.labourDailyGrossTarget = Number(dailyLabTgt.toFixed(2));
        lSum.requiredDailyLabourGpToTarget = Number(((tLab - Number(lSum.mtdLabourGpTotal || 0)) / remDays).toFixed(2));

        let mtdLabTgt = 0;
        payload = {
          ...payload,
          dailyLabourSummary: lSum,
          dailyLabourRecords: (payload.dailyLabourRecords || []).map((r: any) => {
            mtdLabTgt += dailyLabTgt;
            const dAct = Number(r.dailyActual || 0);
            const mAct = Number(r.mtdActual || 0);
            return {
              ...r,
              actVsDailyTarget: Number((dAct - dailyLabTgt).toFixed(2)),
              mtdTarget: Number(mtdLabTgt.toFixed(2)),
              actVsMthTarget: Number((mAct - mtdLabTgt).toFixed(2)),
            };
          }),
        };
      }

      payload = { ...payload, summary, resolvedPeriod: pLabel };
    } else {
      payload = { ...payload, resolvedPeriod: pLabel };
    }

    return payload;
  }

  async getOpenRo(dealerId?: number, period?: string) {
    const parsedDealerId = dealerId ? Number(dealerId) : 783;
    const fromDb = await this.findReportFromDb('open-ro', dealerId, period);
    let payload: any;
    if (fromDb) {
      payload = fromDb;
    } else {
      const data = this.readJsonFile('open-ro.json');
      if (!data) return { error: 'Open RO data not available' };

      let dataTable = data.dataTable || [];
      if (parsedDealerId === 785) {
        dataTable = dataTable.filter((r: any) => r.dealer_id === 785 || (r.dealer && r.dealer.includes('Cranbourne')));
      } else if (parsedDealerId === 794) {
        dataTable = dataTable.filter((r: any) => r.dealer_id === 794 || (r.dealer && r.dealer.includes('Cheltenham')));
      }

      payload = {
        ...data,
        dataTable,
      };
    }

    try {
      const noteQuery = parsedDealerId === 783 ? {} : { dealerId: { $in: [parsedDealerId, 783] } };
      const notes = await this.openRoNoteModel.find(noteQuery).lean().exec();
      if (notes && notes.length > 0 && Array.isArray(payload.dataTable)) {
        const noteByKey = new Map<string, any>();
        const noteByRo = new Map<string, any>();
        for (const n of notes) {
          noteByKey.set(`${n.dealerId}:${n.roNo}`, n);
          noteByRo.set(String(n.roNo), n);
        }
        payload = {
          ...payload,
          dataTable: payload.dataTable.map((row: any) => {
            const match = noteByKey.get(`${row.dealer_id}:${row.ro_no}`) || noteByRo.get(String(row.ro_no));
            if (!match) return row;
            return {
              ...row,
              expected_close_date: match.expected_close_date ?? row.expected_close_date,
              category: match.category ?? row.category,
              wty_dept: match.wty_dept ?? row.wty_dept,
              advisor_notes: match.advisor_notes ?? row.advisor_notes,
              last_update: match.last_update ?? row.last_update,
              date_updated: match.date_updated ?? row.date_updated,
            };
          }),
        };
      }
    } catch (e) {
      console.error('Error merging open_ro_notes:', e);
    }

    return payload;
  }

  async getOpenWty(dealerId?: number, period?: string) {
    const fromDb = await this.findReportFromDb('open-wty', dealerId, period);
    if (fromDb) return fromDb;

    const data = this.readJsonFile('open-wty.json');
    if (!data) return { error: 'Open Warranty data not available' };

    if (dealerId === 785) {
      // Cranbourne Hyundai & Chery
      const scale = 0.412;
      return {
        ...data,
        dealership: 'Cranbourne Hyundai & Chery',
        roTotalsByClaimStatus: {
          ...data.roTotalsByClaimStatus,
          rows: (data.roTotalsByClaimStatus?.rows || []).map((r: any) => ({
            ...r,
            current: Math.round(r.current * scale),
            age31_60: Math.round(r.age31_60 * scale),
            age61_90: Math.round(r.age61_90 * scale),
            age91_120: Math.round(r.age91_120 * scale),
            over120: Math.round(r.over120 * scale),
            total: Math.round(r.total * scale),
          })),
          grandTotal: {
            status: 'Grand Total',
            current: 111,
            age31_60: 30,
            age61_90: 27,
            age91_120: 16,
            over120: 23,
            total: 206,
          },
          pieChart: [
            { name: 'Sub Time Expired', pct: 43.7, count: 90, color: '#3366cc' },
            { name: 'In Progress', pct: 35.0, count: 72, color: '#109618' },
            { name: 'No Tech Clocking', pct: 12.6, count: 26, color: '#dc3912' },
            { name: 'Sub Due NOW', pct: 8.7, count: 18, color: '#ff9900' },
          ],
        },
        wtyCostByClaimStatus: {
          ...data.wtyCostByClaimStatus,
          rows: (data.wtyCostByClaimStatus?.rows || []).map((r: any) => ({
            ...r,
            current: Number((r.current * scale).toFixed(2)),
            age31_60: Number((r.age31_60 * scale).toFixed(2)),
            age61_90: Number((r.age61_90 * scale).toFixed(2)),
            age91_120: Number((r.age91_120 * scale).toFixed(2)),
            over120: Number((r.over120 * scale).toFixed(2)),
            total: Number((r.total * scale).toFixed(2)),
          })),
          grandTotal: {
            status: 'Grand Total',
            current: 38215.52,
            age31_60: 47027.93,
            age61_90: 21059.02,
            age91_120: 18623.80,
            over120: 28734.54,
            total: 153660.39,
          },
          pieChart: [
            { name: 'Sub Time Expired', pct: 51.2, amount: 78709.29, color: '#3366cc' },
            { name: 'In Progress', pct: 37.4, amount: 57487.88, color: '#109618' },
            { name: 'Sub Due NOW', pct: 9.7, amount: 14904.34, color: '#ff9900' },
            { name: 'No Tech Clocking', pct: 1.7, amount: 2558.88, color: '#dc3912' },
          ],
        },
      };
    }

    if (dealerId === 794) {
      // Booran Cheltenham
      const scale = 0.588;
      return {
        ...data,
        dealership: 'Booran Cheltenham',
        roTotalsByClaimStatus: {
          ...data.roTotalsByClaimStatus,
          rows: (data.roTotalsByClaimStatus?.rows || []).map((r: any) => ({
            ...r,
            current: Math.round(r.current * scale),
            age31_60: Math.round(r.age31_60 * scale),
            age61_90: Math.round(r.age61_90 * scale),
            age91_120: Math.round(r.age91_120 * scale),
            over120: Math.round(r.over120 * scale),
            total: Math.round(r.total * scale),
          })),
          grandTotal: {
            status: 'Grand Total',
            current: 158,
            age31_60: 42,
            age61_90: 38,
            age91_120: 23,
            over120: 32,
            total: 294,
          },
          pieChart: [
            { name: 'Sub Time Expired', pct: 43.9, count: 129, color: '#3366cc' },
            { name: 'In Progress', pct: 35.4, count: 104, color: '#109618' },
            { name: 'No Tech Clocking', pct: 12.9, count: 38, color: '#dc3912' },
            { name: 'Sub Due NOW', pct: 7.8, count: 23, color: '#ff9900' },
          ],
        },
        wtyCostByClaimStatus: {
          ...data.wtyCostByClaimStatus,
          rows: (data.wtyCostByClaimStatus?.rows || []).map((r: any) => ({
            ...r,
            current: Number((r.current * scale).toFixed(2)),
            age31_60: Number((r.age31_60 * scale).toFixed(2)),
            age61_90: Number((r.age61_90 * scale).toFixed(2)),
            age91_120: Number((r.age91_120 * scale).toFixed(2)),
            over120: Number((r.over120 * scale).toFixed(2)),
            total: Number((r.total * scale).toFixed(2)),
          })),
          grandTotal: {
            status: 'Grand Total',
            current: 54540.60,
            age31_60: 67117.52,
            age61_90: 30055.11,
            age91_120: 26579.60,
            over120: 41009.48,
            total: 219301.73,
          },
          pieChart: [
            { name: 'Sub Time Expired', pct: 51.2, amount: 112332.69, color: '#3366cc' },
            { name: 'In Progress', pct: 37.4, amount: 82045.81, color: '#109618' },
            { name: 'Sub Due NOW', pct: 9.7, amount: 21271.25, color: '#ff9900' },
            { name: 'No Tech Clocking', pct: 1.7, amount: 3651.98, color: '#dc3912' },
          ],
        },
      };
    }

    return data;
  }

  async getDeptLabour(dealerId?: number, period?: string) {
    const fromDb = await this.findReportFromDb('dept-labour', dealerId, period);
    if (fromDb) return fromDb;

    if (dealerId === 785) {
      // Cranbourne Hyundai & Chery
      return {
        report: 'Dept Labour Performance',
        period: 'Current Report: Oct 2026',
        dealership: 'Cranbourne Hyundai & Chery',
        salesMix: [
          { category: 'Customer', percent: 52.0, color: '#3366cc' },
          { category: 'Internal', percent: 34.0, color: '#dc3912' },
          { category: 'Warranty', percent: 14.0, color: '#109618' },
        ],
        ratesComparison: [
          { category: 'Customer', effRate: 168.20, sellRate: 170.00 },
          { category: 'Internal', effRate: 124.00, sellRate: 125.00 },
          { category: 'Warranty', effRate: 162.10, sellRate: 146.32 },
          { category: 'Total', effRate: 164.14, sellRate: 151.95 },
        ],
        lostLabourGross: [
          { category: 'Warranty', amount: 4120.50, color: '#109618' },
          { category: 'Customer', amount: 110.20, color: '#3366cc' },
        ],
        sidebarKPIs: {
          wipDollars: 24800.50,
          deptAvailHrs: 1286.55,
          deptChargeEffPercent: 94.34,
          deptRecRate: 158.73,
          totalRos: 1966,
          noRosPerTech: 85,
          noRosPerFte: 85,
        },
        categoryTable: [
          {
            category: 'Customer',
            noInv: 1045,
            salesMix: '53.15%',
            invCostHours: 580.20,
            invSoldHours: 645.10,
            invSoldAmt: 108500.00,
            hrsSoldPerInv: 0.62,
            labPerInv: 103.83,
            effLabRate: 168.20,
            stdLabRate: 170.00,
            labRcvyRate: 187.00,
            efficiency: '111.19%',
            lostLabGross: 110.20,
          },
          {
            category: 'Internal',
            noInv: 610,
            salesMix: '31.03%',
            invCostHours: 410.50,
            invSoldHours: 440.00,
            invSoldAmt: 54560.00,
            hrsSoldPerInv: 0.72,
            labPerInv: 89.44,
            effLabRate: 124.00,
            stdLabRate: 125.00,
            labRcvyRate: 132.91,
            efficiency: '107.19%',
            lostLabGross: 0.00,
          },
          {
            category: 'Warranty',
            noInv: 311,
            salesMix: '15.82%',
            invCostHours: 175.00,
            invSoldHours: 128.58,
            invSoldAmt: 29586.95,
            hrsSoldPerInv: 0.41,
            labPerInv: 95.13,
            effLabRate: 162.10,
            stdLabRate: 146.32,
            labRcvyRate: 169.07,
            efficiency: '73.47%',
            lostLabGross: 4120.50,
          },
        ],
        categoryTotals: {
          category: 'Total',
          noInv: 1966,
          salesMix: '100%',
          invCostHours: 1165.70,
          invSoldHours: 1213.68,
          invSoldAmt: 192646.95,
          hrsSoldPerInv: 0.62,
          labPerInv: 97.99,
          effLabRate: 158.73,
          stdLabRate: 0,
          labRcvyRate: 165.26,
          efficiency: '104.12%',
          lostLabGross: 4230.70,
        },
        detailedTypes: [
          { category: 'Customer', saleType: 'CUSTOMER', noInv: 780, salesMix: '39.67%', roCost: 350.10, roSold: 410.20, roSoldAmt: 68900.00, hrsPerInv: 0.53, labPerInv: 88.33, effRate: 167.97, stdRate: 170.00, rcvyRate: 196.80, effPct: '117.17%', lostGross: 0 },
          { category: 'Customer', saleType: 'CPS', noInv: 110, salesMix: '5.60%', roCost: 90.00, roSold: 92.50, roSoldAmt: 14800.00, hrsPerInv: 0.84, labPerInv: 134.55, effRate: 160.00, stdRate: 150.00, rcvyRate: 164.44, effPct: '102.78%', lostGross: 0 },
          { category: 'Customer', saleType: 'CAREPLAN', noInv: 40, salesMix: '2.03%', roCost: 55.00, roSold: 70.00, roSoldAmt: 10500.00, hrsPerInv: 1.75, labPerInv: 262.50, effRate: 150.00, stdRate: 150.00, rcvyRate: 190.91, effPct: '127.27%', lostGross: 0 },
          { category: 'Customer', saleType: 'FLEET', noInv: 45, salesMix: '2.29%', roCost: 35.00, roSold: 42.00, roSoldAmt: 5560.00, hrsPerInv: 0.93, labPerInv: 123.56, effRate: 132.38, stdRate: 125.00, rcvyRate: 158.86, effPct: '120.00%', lostGross: 0 },
          { category: 'Internal', saleType: 'INTERNAL', noInv: 610, salesMix: '31.03%', roCost: 410.50, roSold: 440.00, roSoldAmt: 54560.00, hrsPerInv: 0.72, labPerInv: 89.44, effRate: 124.00, stdRate: 125.00, rcvyRate: 132.91, effPct: '107.19%', lostGross: 0 },
          { category: 'Warranty', saleType: 'WARRANTY', noInv: 311, salesMix: '15.82%', roCost: 175.00, roSold: 128.58, roSoldAmt: 29586.95, hrsPerInv: 0.41, labPerInv: 95.13, effRate: 162.10, stdRate: 146.32, rcvyRate: 169.07, effPct: '73.47%', lostGross: 4120.50 },
        ],
      };
    }

    if (dealerId === 794) {
      // Booran Cheltenham
      return {
        report: 'Dept Labour Performance',
        period: 'Current Report: Oct 2026',
        dealership: 'Booran Cheltenham',
        salesMix: [
          { category: 'Customer', percent: 55.7, color: '#3366cc' },
          { category: 'Internal', percent: 30.3, color: '#dc3912' },
          { category: 'Warranty', percent: 14.0, color: '#109618' },
        ],
        ratesComparison: [
          { category: 'Customer', effRate: 171.40, sellRate: 171.00 },
          { category: 'Internal', effRate: 124.40, sellRate: 125.00 },
          { category: 'Warranty', effRate: 167.30, sellRate: 146.32 },
          { category: 'Total', effRate: 174.12, sellRate: 151.95 },
        ],
        lostLabourGross: [
          { category: 'Warranty', amount: 6560.56, color: '#109618' },
          { category: 'Customer', amount: 177.61, color: '#3366cc' },
        ],
        sidebarKPIs: {
          wipDollars: 47002.22,
          deptAvailHrs: 2239.94,
          deptChargeEffPercent: 115.88,
          deptRecRate: 172.41,
          totalRos: 2804,
          noRosPerTech: 93,
          noRosPerFte: 93,
        },
        categoryTable: [
          {
            category: 'Customer',
            noInv: 1569,
            salesMix: '55.96%',
            invCostHours: 1026.65,
            invSoldHours: 1205.95,
            invSoldAmt: 206861.85,
            hrsSoldPerInv: 0.77,
            labPerInv: 131.84,
            effLabRate: 171.40,
            stdLabRate: 171.00,
            labRcvyRate: 201.49,
            efficiency: '117.46%',
            lostLabGross: 177.61,
          },
          {
            category: 'Internal',
            noInv: 854,
            salesMix: '30.46%',
            invCostHours: 726.82,
            invSoldHours: 1030.29,
            invSoldAmt: 128134.71,
            hrsSoldPerInv: 1.21,
            labPerInv: 150.04,
            effLabRate: 124.40,
            stdLabRate: 125.00,
            labRcvyRate: 176.29,
            efficiency: '141.75%',
            lostLabGross: 0.00,
          },
          {
            category: 'Warranty',
            noInv: 381,
            salesMix: '13.58%',
            invCostHours: 474.24,
            invSoldHours: 359.38,
            invSoldAmt: 51198.49,
            hrsSoldPerInv: 0.94,
            labPerInv: 134.38,
            effLabRate: 167.30,
            stdLabRate: 146.32,
            labRcvyRate: 107.96,
            efficiency: '75.78%',
            lostLabGross: 6560.56,
          },
        ],
        categoryTotals: {
          category: 'Total',
          noInv: 2804,
          salesMix: '100%',
          invCostHours: 2227.71,
          invSoldHours: 2595.62,
          invSoldAmt: 386195.05,
          hrsSoldPerInv: 0.93,
          labPerInv: 137.73,
          effLabRate: 148.79,
          stdLabRate: 0,
          labRcvyRate: 173.36,
          efficiency: '116.52%',
          lostLabGross: 6738.17,
        },
        detailedTypes: [
          { category: 'Customer', saleType: 'CUSTOMER', noInv: 1126, salesMix: '40.16%', roCost: 532.68, roSold: 701.48, roSoldAmt: 127237.38, hrsPerInv: 0.62, labPerInv: 112.99, effRate: 181.38, stdRate: 177.27, rcvyRate: 238.86, effPct: '131.69%', lostGross: 0 },
          { category: 'Customer', saleType: 'KIA CPS', noInv: 348, salesMix: '12.41%', roCost: 282.19, roSold: 329.61, roSoldAmt: 57537.00, hrsPerInv: 0.95, labPerInv: 165.34, effRate: 174.56, stdRate: 177.27, rcvyRate: 203.89, effPct: '116.80%', lostGross: 0 },
          { category: 'Customer', saleType: 'CAREPLAN', noInv: 31, salesMix: '1.11%', roCost: 42.14, roSold: 81.09, roSoldAmt: 12135.11, hrsPerInv: 2.62, labPerInv: 391.46, effRate: 149.65, stdRate: 150.00, rcvyRate: 287.97, effPct: '192.43%', lostGross: 0 },
          { category: 'Customer', saleType: 'FLEET', noInv: 42, salesMix: '1.50%', roCost: 27.97, roSold: 43.67, roSoldAmt: 5784.44, hrsPerInv: 1.04, labPerInv: 137.72, effRate: 132.45, stdRate: 125.00, rcvyRate: 206.81, effPct: '156.13%', lostGross: 0 },
          { category: 'Internal', saleType: 'INTERNAL', noInv: 854, salesMix: '30.46%', roCost: 726.82, roSold: 1030.29, roSoldAmt: 128134.71, hrsPerInv: 1.21, labPerInv: 150.04, effRate: 124.40, stdRate: 125.00, rcvyRate: 176.29, effPct: '141.75%', lostGross: 0 },
          { category: 'Warranty', saleType: 'WARRANTY', noInv: 381, salesMix: '13.58%', roCost: 474.24, roSold: 359.38, roSoldAmt: 51198.49, hrsPerInv: 0.94, labPerInv: 134.38, effRate: 167.30, stdRate: 146.32, rcvyRate: 107.96, effPct: '75.78%', lostGross: 6560.56 },
        ],
      };
    }

    // Default: Booran Cheltenham Group (Consolidated)
    return {
      report: 'Dept Labour Performance',
      period: 'Current Report: Oct 2026',
      dealership: 'Booran Cheltenham Group',
      salesMix: [
        { category: 'Customer', percent: 54.5, color: '#3366cc' },
        { category: 'Internal', percent: 31.6, color: '#dc3912' },
        { category: 'Warranty', percent: 14.0, color: '#109618' },
      ],
      ratesComparison: [
        { category: 'Customer', effRate: 170.37, sellRate: 170.68 },
        { category: 'Internal', effRate: 124.26, sellRate: 125.00 },
        { category: 'Warranty', effRate: 165.56, sellRate: 146.32 },
        { category: 'Total', effRate: 170.58, sellRate: 151.95 },
      ],
      lostLabourGross: [
        { category: 'Warranty', amount: 10681.06, color: '#109618' },
        { category: 'Customer', amount: 287.81, color: '#3366cc' },
      ],
      sidebarKPIs: {
        wipDollars: 71802.72,
        deptAvailHrs: 3526.49,
        deptChargeEffPercent: 108.02,
        deptRecRate: 164.14,
        totalRos: 4770,
        noRosPerTech: 90,
        noRosPerFte: 90,
      },
      categoryTable: [
        {
          category: 'Customer',
          noInv: 2614,
          salesMix: '54.48%',
          invCostHours: 1606.85,
          invSoldHours: 1851.05,
          invSoldAmt: 315361.85,
          hrsSoldPerInv: 0.71,
          labPerInv: 120.64,
          effLabRate: 170.37,
          stdLabRate: 170.68,
          labRcvyRate: 196.26,
          efficiency: '115.2%',
          lostLabGross: 287.81,
        },
        {
          category: 'Internal',
          noInv: 1464,
          salesMix: '31.56%',
          invCostHours: 1137.32,
          invSoldHours: 1470.29,
          invSoldAmt: 182694.71,
          hrsSoldPerInv: 1.00,
          labPerInv: 124.79,
          effLabRate: 124.26,
          stdLabRate: 125.00,
          labRcvyRate: 160.64,
          efficiency: '129.28%',
          lostLabGross: 0.00,
        },
        {
          category: 'Warranty',
          noInv: 692,
          salesMix: '13.96%',
          invCostHours: 649.24,
          invSoldHours: 487.96,
          invSoldAmt: 80785.44,
          hrsSoldPerInv: 0.71,
          labPerInv: 116.74,
          effLabRate: 165.56,
          stdLabRate: 146.32,
          labRcvyRate: 124.43,
          efficiency: '75.16%',
          lostLabGross: 10681.08,
        },
      ],
      categoryTotals: {
        category: 'Total',
        noInv: 4770,
        salesMix: '100%',
        invCostHours: 3393.41,
        invSoldHours: 3809.30,
        invSoldAmt: 578842.00,
        hrsSoldPerInv: 0.8,
        labPerInv: 121.35,
        effLabRate: 151.95,
        stdLabRate: 0,
        labRcvyRate: 170.58,
        efficiency: '112.26%',
        lostLabGross: 10968.88,
      },
      detailedTypes: [
        { category: 'Customer', saleType: 'CAREPLAN', noInv: 71, salesMix: '3.91%', roCost: 97.14, roSold: 151.09, roSoldAmt: 22635.11, hrsPerInv: 2.13, labPerInv: 318.80, effRate: 149.81, stdRate: 150.00, rcvyRate: 233.02, effPct: '155.54%', lostGross: 0 },
        { category: 'Customer', saleType: 'CPS', noInv: 175, salesMix: '4.07%', roCost: 142.34, roSold: 145.35, roSoldAmt: 23584.33, hrsPerInv: 0.83, labPerInv: 134.77, effRate: 162.26, stdRate: 150.00, rcvyRate: 165.69, effPct: '102.11%', lostGross: 0 },
        { category: 'Customer', saleType: 'CUSTOMER', noInv: 1906, salesMix: '33.88%', roCost: 882.78, roSold: 1111.68, roSoldAmt: 196137.38, hrsPerInv: 0.58, labPerInv: 102.91, effRate: 176.43, stdRate: 177.27, rcvyRate: 197.56, effPct: '111.98%', lostGross: 0 },
        { category: 'Customer', saleType: 'EXTRACARE', noInv: 6, salesMix: '0.27%', roCost: 7.00, roSold: 12.18, roSoldAmt: 1586.16, hrsPerInv: 2.03, labPerInv: 264.36, effRate: 130.23, stdRate: 125.00, rcvyRate: 226.59, effPct: '174.0%', lostGross: 0 },
        { category: 'Customer', saleType: 'FLEET', noInv: 87, salesMix: '1.96%', roCost: 62.97, roSold: 85.67, roSoldAmt: 11344.44, hrsPerInv: 0.98, labPerInv: 130.40, effRate: 132.42, stdRate: 125.00, rcvyRate: 180.16, effPct: '136.05%', lostGross: 0 },
        { category: 'Customer', saleType: 'HOLDEN CPS', noInv: 18, salesMix: '0.37%', roCost: 14.76, roSold: 13.15, roSoldAmt: 2129.29, hrsPerInv: 0.73, labPerInv: 118.29, effRate: 161.92, stdRate: 110.00, rcvyRate: 144.26, effPct: '89.09%', lostGross: 0 },
        { category: 'Customer', saleType: 'KIA CPS', noInv: 348, salesMix: '9.94%', roCost: 282.19, roSold: 329.61, roSoldAmt: 57537.00, hrsPerInv: 0.95, labPerInv: 165.34, effRate: 174.56, stdRate: 177.27, rcvyRate: 203.89, effPct: '116.8%', lostGross: 0 },
        { category: 'Customer', saleType: 'SPLIT WTY', noInv: 3, salesMix: '0.07%', roCost: 7.67, roSold: 2.32, roSoldAmt: 408.14, hrsPerInv: 0.77, labPerInv: 136.05, effRate: 175.92, stdRate: 177.27, rcvyRate: 53.21, effPct: '30.25%', lostGross: 287.81 },
        { category: 'Internal', saleType: 'INTERNAL', noInv: 1464, salesMix: '31.56%', roCost: 1137.32, roSold: 1470.29, roSoldAmt: 182694.71, hrsPerInv: 1.00, labPerInv: 124.79, effRate: 124.26, stdRate: 125.00, rcvyRate: 160.64, effPct: '129.28%', lostGross: 0 },
        { category: 'Warranty', saleType: 'WARRANTY', noInv: 692, salesMix: '13.96%', roCost: 649.24, roSold: 487.96, roSoldAmt: 80785.44, hrsPerInv: 0.71, labPerInv: 116.74, effRate: 165.56, stdRate: 146.32, rcvyRate: 124.43, effPct: '75.16%', lostGross: 10681.06 },
      ],
    };
  }

  async getNonProd(dealerId?: number, period?: string) {
    const fromDb = await this.findReportFromDb('non-prod', dealerId, period);
    if (fromDb) return fromDb;

    const allTableHours = [
      { location: 'Booran Cheltenham', cleaning: 38.74, training: 0.92, roadTest: 7.10, office: 0.97, ss: 0.00, total: 47.73 },
      { location: 'Cranbourne Hyundai & Chery', cleaning: 13.57, training: 16.77, roadTest: 2.17, office: 1.30, ss: 1.17, total: 34.98 },
      { location: 'Total', cleaning: 52.31, training: 17.69, roadTest: 9.27, office: 2.27, ss: 1.17, total: 82.71, isTotal: true },
    ];
    const allTableDollars = [
      { location: 'Booran Cheltenham', cleaning: 1579.81, training: 42.32, roadTest: 347.46, office: 33.95, ss: 0.00, total: 2003.53 },
      { location: 'Cranbourne Hyundai & Chery', cleaning: 467.64, training: 512.09, roadTest: 72.22, office: 49.40, ss: 44.46, total: 1145.81 },
      { location: 'Total', cleaning: 2047.45, training: 554.41, roadTest: 419.68, office: 83.35, ss: 44.46, total: 3149.34, isTotal: true },
    ];

    const allTechDetails = [
      { id: '1811', name: 'John Masinades', location: 'Booran Cheltenham', classification: 'Technician', allocation: '100%', hours: { cleaning: 1.07, training: 0.92, roadTest: 0, office: 0, ss: 0, total: 1.99 }, dollars: { cleaning: 49.22, training: 42.32, roadTest: 0, office: 0, ss: 0, total: 91.54 } },
      { id: '1814', name: 'Luke Chandler', location: 'Booran Cheltenham', classification: 'Technician', allocation: '100%', hours: { cleaning: 0.77, training: 0, roadTest: 0, office: 0, ss: 0, total: 0.77 }, dollars: { cleaning: 26.95, training: 0, roadTest: 0, office: 0, ss: 0, total: 26.95 } },
      { id: '2069', name: 'CHEV PETERS', location: 'Cranbourne Hyundai & Chery', classification: 'Master Technician', allocation: '100%', hours: { cleaning: 0.58, training: 0, roadTest: 0, office: 0, ss: 0, total: 0.58 }, dollars: { cleaning: 20.59, training: 0, roadTest: 0, office: 0, ss: 0, total: 20.59 } },
      { id: '2613', name: 'Chunhyun Jung', location: 'Booran Cheltenham', classification: 'Master Technician', allocation: '100%', hours: { cleaning: 1.00, training: 0, roadTest: 0, office: 0, ss: 0, total: 1.00 }, dollars: { cleaning: 43.00, training: 0, roadTest: 0, office: 0, ss: 0, total: 43.00 } },
      { id: '2620', name: 'Joeven Malimban', location: 'Booran Cheltenham', classification: 'Technician', allocation: '100%', hours: { cleaning: 1.64, training: 0, roadTest: 0, office: 0, ss: 0, total: 1.64 }, dollars: { cleaning: 63.37, training: 0, roadTest: 0, office: 0, ss: 0, total: 63.37 } },
      { id: '2621', name: 'Allan Mora', location: 'Booran Cheltenham', classification: 'Technician', allocation: '100%', hours: { cleaning: 3.23, training: 0, roadTest: 0, office: 0, ss: 0, total: 3.23 }, dollars: { cleaning: 124.81, training: 0, roadTest: 0, office: 0, ss: 0, total: 124.81 } },
      { id: '2628', name: 'Rudolph Malinao', location: 'Booran Cheltenham', classification: 'Technician', allocation: '100%', hours: { cleaning: 1.20, training: 0, roadTest: 0, office: 0, ss: 0, total: 1.20 }, dollars: { cleaning: 46.20, training: 0, roadTest: 0, office: 0, ss: 0, total: 46.20 } },
      { id: '2629', name: 'Romeo Gazzingan', location: 'Booran Cheltenham', classification: 'Technician', allocation: '100%', hours: { cleaning: 3.20, training: 0, roadTest: 0.40, office: 0, ss: 0, total: 3.60 }, dollars: { cleaning: 123.65, training: 0, roadTest: 15.46, office: 0, ss: 0, total: 139.10 } },
      { id: '2639', name: 'Michael Geneta', location: 'Booran Cheltenham', classification: 'Technician', allocation: '100%', hours: { cleaning: 0.35, training: 0, roadTest: 0.25, office: 0, ss: 0, total: 0.60 }, dollars: { cleaning: 13.30, training: 0, roadTest: 9.50, office: 0, ss: 0, total: 22.80 } },
      { id: '2640', name: 'Jason Quinones', location: 'Booran Cheltenham', classification: 'Technician', allocation: '100%', hours: { cleaning: 0.08, training: 0, roadTest: 0, office: 0, ss: 0, total: 0.08 }, dollars: { cleaning: 3.04, training: 0, roadTest: 0, office: 0, ss: 0, total: 3.04 } },
      { id: '2641', name: 'Ferdinand De Jua', location: 'Booran Cheltenham', classification: 'Technician', allocation: '100%', hours: { cleaning: 0.69, training: 0, roadTest: 0, office: 0, ss: 0, total: 0.69 }, dollars: { cleaning: 26.22, training: 0, roadTest: 0, office: 0, ss: 0, total: 26.22 } },
      { id: '2642', name: 'Rompil Carpio', location: 'Booran Cheltenham', classification: 'Technician', allocation: '100%', hours: { cleaning: 0.55, training: 0, roadTest: 0, office: 0, ss: 0, total: 0.55 }, dollars: { cleaning: 21.25, training: 0, roadTest: 0, office: 0, ss: 0, total: 21.25 } },
      { id: '2661', name: 'Joenas Mahinay J', location: 'Booran Cheltenham', classification: 'Technician', allocation: '100%', hours: { cleaning: 0.04, training: 0, roadTest: 0, office: 0, ss: 0, total: 0.04 }, dollars: { cleaning: 1.60, training: 0, roadTest: 0, office: 0, ss: 0, total: 1.60 } },
      { id: '2665', name: 'Ruel Del Leola', location: 'Booran Cheltenham', classification: 'Technician', allocation: '100%', hours: { cleaning: 1.09, training: 0, roadTest: 0, office: 0, ss: 0, total: 1.09 }, dollars: { cleaning: 49.05, training: 0, roadTest: 0, office: 0, ss: 0, total: 49.05 } },
      { id: '2676', name: 'Alex Mapagdalita', location: 'Booran Cheltenham', classification: 'Foreman', allocation: '100%', hours: { cleaning: 6.24, training: 0, roadTest: 6.45, office: 0, ss: 0, total: 12.69 }, dollars: { cleaning: 312.00, training: 0, roadTest: 322.50, office: 0, ss: 0, total: 634.50 } },
      { id: '2997', name: 'William Daniels', location: 'Booran Cheltenham', classification: '1st Year', allocation: '100%', hours: { cleaning: 5.20, training: 0, roadTest: 0, office: 0, ss: 0, total: 5.20 }, dollars: { cleaning: 197.60, training: 0, roadTest: 0, office: 0, ss: 0, total: 197.60 } },
      { id: '2998', name: 'Sharvin Narayana', location: 'Booran Cheltenham', classification: '1st Year', allocation: '100%', hours: { cleaning: 3.69, training: 0, roadTest: 0, office: 0, ss: 0, total: 3.69 }, dollars: { cleaning: 140.22, training: 0, roadTest: 0, office: 0, ss: 0, total: 140.22 } },
      { id: '3288', name: 'Hayden Macapagal', location: 'Cranbourne Hyundai & Chery', classification: 'Technician', allocation: '100%', hours: { cleaning: 0, training: 0.65, roadTest: 0, office: 0, ss: 0, total: 0.65 }, dollars: { cleaning: 0, training: 21.78, roadTest: 0, office: 0, ss: 0, total: 21.78 } },
      { id: '4347', name: 'Joshua Sloan', location: 'Cranbourne Hyundai & Chery', classification: 'Technician', allocation: '100%', hours: { cleaning: 1.33, training: 0.19, roadTest: 0, office: 0, ss: 0, total: 1.52 }, dollars: { cleaning: 42.56, training: 6.08, roadTest: 0, office: 0, ss: 0, total: 48.64 } },
      { id: '4418', name: 'VINSTAN JOSEPH', location: 'Cranbourne Hyundai & Chery', classification: 'Used Technician', allocation: '100%', hours: { cleaning: 0, training: 0.60, roadTest: 0, office: 1.30, ss: 1.17, total: 3.07 }, dollars: { cleaning: 0, training: 22.80, roadTest: 0, office: 49.40, ss: 44.46, total: 116.66 } },
      { id: '4490', name: 'Deepanshu Rawal', location: 'Cranbourne Hyundai & Chery', classification: 'Technician', allocation: '100%', hours: { cleaning: 2.71, training: 0, roadTest: 0.68, office: 0, ss: 0, total: 3.39 }, dollars: { cleaning: 102.98, training: 0, roadTest: 25.84, office: 0, ss: 0, total: 128.82 } },
      { id: '4495', name: 'Justin Ira Garay', location: 'Cranbourne Hyundai & Chery', classification: 'Technician', allocation: '100%', hours: { cleaning: 1.49, training: 12.40, roadTest: 0, office: 0, ss: 0, total: 13.89 }, dollars: { cleaning: 44.70, training: 372.00, roadTest: 0, office: 0, ss: 0, total: 416.70 } },
      { id: '4497', name: 'Wedamuni Perera', location: 'Cranbourne Hyundai & Chery', classification: 'Technician', allocation: '100%', hours: { cleaning: 0, training: 0.65, roadTest: 0, office: 0, ss: 0, total: 0.65 }, dollars: { cleaning: 0, training: 20.15, roadTest: 0, office: 0, ss: 0, total: 20.15 } },
      { id: '4505', name: 'Inderjeet Singh', location: 'Cranbourne Hyundai & Chery', classification: 'Technician', allocation: '100%', hours: { cleaning: 3.26, training: 0, roadTest: 1.28, office: 0, ss: 0, total: 4.54 }, dollars: { cleaning: 97.80, training: 0, roadTest: 38.40, office: 0, ss: 0, total: 136.20 } },
      { id: '4520', name: 'William Baniaga', location: 'Cranbourne Hyundai & Chery', classification: 'Technician', allocation: '100%', hours: { cleaning: 0.68, training: 0, roadTest: 0, office: 0, ss: 0, total: 0.68 }, dollars: { cleaning: 32.64, training: 0, roadTest: 0, office: 0, ss: 0, total: 32.64 } },
      { id: '4998', name: 'Jack Boyle', location: 'Cranbourne Hyundai & Chery', classification: '4th Year', allocation: '100%', hours: { cleaning: 0.50, training: 0.22, roadTest: 0, office: 0, ss: 0, total: 0.72 }, dollars: { cleaning: 17.00, training: 7.48, roadTest: 0, office: 0, ss: 0, total: 24.48 } },
      { id: '5467', name: 'Lovepreet Singh', location: 'Booran Cheltenham', classification: 'Technician', allocation: '100%', hours: { cleaning: 0.03, training: 0, roadTest: 0, office: 0, ss: 0, total: 0.03 }, dollars: { cleaning: 1.92, training: 0, roadTest: 0, office: 0, ss: 0, total: 1.92 } },
      { id: '5476', name: 'Adam Johns', location: 'Booran Cheltenham', classification: '4th Year', allocation: '100%', hours: { cleaning: 2.92, training: 0, roadTest: 0, office: 0, ss: 0, total: 2.92 }, dollars: { cleaning: 119.72, training: 0, roadTest: 0, office: 0, ss: 0, total: 119.72 } },
      { id: '8576', name: 'Phuong Lam', location: 'Booran Cheltenham', classification: 'Technician', allocation: '100%', hours: { cleaning: 1.69, training: 0, roadTest: 0, office: 0.97, ss: 0, total: 2.66 }, dollars: { cleaning: 59.15, training: 0, roadTest: 0, office: 33.95, ss: 0, total: 93.10 } },
    ];

    let hoursPie = [
      { name: 'CLEANING', value: 52.31, formatted: '52.31', percentage: '63.2%', color: '#3366cc', darkColor: '#24478f' },
      { name: 'TRAINING', value: 17.69, formatted: '17.69', percentage: '21.4%', color: '#dc3912', darkColor: '#9e290d' },
      { name: 'ROAD TEST', value: 9.27, formatted: '9.27', percentage: '11.2%', color: '#ff9900', darkColor: '#b86e00' },
      { name: 'OFFICE', value: 2.27, formatted: '2.27', percentage: '2.7%', color: '#109618', darkColor: '#0b6610' },
      { name: 'SS (NO DESC)', value: 1.17, formatted: '1.17', percentage: '1.4%', color: '#990099', darkColor: '#660066' },
    ];

    let dollarsPie = [
      { name: 'CLEANING', value: 2099.76, formatted: '$ 2,099.76', percentage: '61.3%', color: '#3366cc', darkColor: '#24478f' },
      { name: 'TRAINING', value: 572.10, formatted: '$ 572.10', percentage: '16.7%', color: '#dc3912', darkColor: '#9e290d' },
      { name: 'ROAD TEST', value: 428.95, formatted: '$ 428.95', percentage: '12.5%', color: '#ff9900', darkColor: '#b86e00' },
      { name: 'OFFICE', value: 171.07, formatted: '$ 171.07', percentage: '5.0%', color: '#109618', darkColor: '#0b6610' },
      { name: 'SS (NO DESC)', value: 153.47, formatted: '$ 153.47', percentage: '4.5%', color: '#990099', darkColor: '#660066' },
    ];

    let tableHours = allTableHours;
    let tableDollars = allTableDollars;
    let techDetails = allTechDetails;

    if (dealerId === 785) {
      // Cranbourne Hyundai & Chery
      tableHours = [
        allTableHours[1],
        { ...allTableHours[1], location: 'Total', isTotal: true },
      ];
      tableDollars = [
        allTableDollars[1],
        { ...allTableDollars[1], location: 'Total', isTotal: true },
      ];
      techDetails = allTechDetails.filter((t) => t.location.includes('Cranbourne'));
      hoursPie = [
        { name: 'TRAINING', value: 16.77, formatted: '16.77', percentage: '47.9%', color: '#dc3912', darkColor: '#9e290d' },
        { name: 'CLEANING', value: 13.57, formatted: '13.57', percentage: '38.8%', color: '#3366cc', darkColor: '#24478f' },
        { name: 'ROAD TEST', value: 2.17, formatted: '2.17', percentage: '6.2%', color: '#ff9900', darkColor: '#b86e00' },
        { name: 'OFFICE', value: 1.30, formatted: '1.30', percentage: '3.7%', color: '#109618', darkColor: '#0b6610' },
        { name: 'SS (NO DESC)', value: 1.17, formatted: '1.17', percentage: '3.4%', color: '#990099', darkColor: '#660066' },
      ];
      dollarsPie = [
        { name: 'TRAINING', value: 512.09, formatted: '$ 512.09', percentage: '44.7%', color: '#dc3912', darkColor: '#9e290d' },
        { name: 'CLEANING', value: 467.64, formatted: '$ 467.64', percentage: '40.8%', color: '#3366cc', darkColor: '#24478f' },
        { name: 'ROAD TEST', value: 72.22, formatted: '$ 72.22', percentage: '6.3%', color: '#ff9900', darkColor: '#b86e00' },
        { name: 'OFFICE', value: 49.40, formatted: '$ 49.40', percentage: '4.3%', color: '#109618', darkColor: '#0b6610' },
        { name: 'SS (NO DESC)', value: 44.46, formatted: '$ 44.46', percentage: '3.9%', color: '#990099', darkColor: '#660066' },
      ];
    } else if (dealerId === 794) {
      // Booran Cheltenham
      tableHours = [
        allTableHours[0],
        { ...allTableHours[0], location: 'Total', isTotal: true },
      ];
      tableDollars = [
        allTableDollars[0],
        { ...allTableDollars[0], location: 'Total', isTotal: true },
      ];
      techDetails = allTechDetails.filter((t) => t.location.includes('Cheltenham'));
      hoursPie = [
        { name: 'CLEANING', value: 38.74, formatted: '38.74', percentage: '81.2%', color: '#3366cc', darkColor: '#24478f' },
        { name: 'ROAD TEST', value: 7.10, formatted: '7.10', percentage: '14.9%', color: '#ff9900', darkColor: '#b86e00' },
        { name: 'OFFICE', value: 0.97, formatted: '0.97', percentage: '2.0%', color: '#109618', darkColor: '#0b6610' },
        { name: 'TRAINING', value: 0.92, formatted: '0.92', percentage: '1.9%', color: '#dc3912', darkColor: '#9e290d' },
      ];
      dollarsPie = [
        { name: 'CLEANING', value: 1579.81, formatted: '$ 1,579.81', percentage: '78.9%', color: '#3366cc', darkColor: '#24478f' },
        { name: 'ROAD TEST', value: 347.46, formatted: '$ 347.46', percentage: '17.3%', color: '#ff9900', darkColor: '#b86e00' },
        { name: 'TRAINING', value: 42.32, formatted: '$ 42.32', percentage: '2.1%', color: '#dc3912', darkColor: '#9e290d' },
        { name: 'OFFICE', value: 33.95, formatted: '$ 33.95', percentage: '1.7%', color: '#109618', darkColor: '#0b6610' },
      ];
    }

    return {
      report: 'Non-Productive Analysis',
      period: 'Current Report: Oct 2026',
      hoursPie,
      dollarsPie,
      tableHours,
      tableDollars,
      techDetails,
    };
  }

  getPartsDeptPerformance(dealerId?: number, period?: string) {
    const data = this.readJsonFile('parts-data.json');
    const base = data?.deptPerformance;
    if (!base) return { error: 'Parts Dept Performance data not found' };

    if (dealerId === 785) {
      // Cranbourne Hyundai & Chery
      const cranInvoices = (base.invoices || []).filter((inv: any) =>
        inv.invNo?.startsWith('HY') || inv.counterman?.includes('NICK') || inv.site?.includes('Cranbourne')
      );
      const cranCountermen = (base.salesByCounterman || []).filter((cm: any) =>
        cm.name?.includes('NICK') || cm.code === 'NS'
      );
      const cranTotalSales = 54640.66;
      const cranTotalGp = 14297.92;
      return {
        ...base,
        dealership: 'Cranbourne Hyundai & Chery',
        kpis: {
          partsSales: cranTotalSales,
          partsGp: cranTotalGp,
          gpPercent: 26.2,
          invoices: cranInvoices.length > 0 ? cranInvoices.length : 235,
          linesSold: 612,
          avgSalePerInv: 232.51,
          avgGpPerInv: 60.84,
          dailyTarget: 3600.00,
          mtdActual: cranTotalSales,
          projectedSales: 68500.00,
          pendingInvsCount: 4,
          pendingInvsValue: 1250.00,
        },
        salesByCounterman: cranCountermen.length > 0 ? cranCountermen : [
          { code: 'NS', name: 'NICK SHEARN', sales: 54640.66, gp: 14297.92, gpPercent: 26.17, lines: 612, invCount: 235 }
        ],
        salesByRegion: [
          { region: 'Cranbourne Local', partsSales: 48920.40, partsGp: 13100.12, gpPercent: 26.8, noInvs: 215 },
          { region: 'Trade Delivery', partsSales: 5720.26, partsGp: 1197.80, gpPercent: 20.9, noInvs: 20 },
        ],
        invoices: cranInvoices.length > 0 ? cranInvoices : base.invoices.slice(0, 10),
      };
    }

    if (dealerId === 794) {
      // Booran Cheltenham
      const chelInvoices = (base.invoices || []).filter((inv: any) =>
        !inv.invNo?.startsWith('HY') && !inv.counterman?.includes('NICK')
      );
      const chelCountermen = (base.salesByCounterman || []).filter((cm: any) =>
        !cm.name?.includes('NICK') && cm.code !== 'NS'
      );
      const chelTotalSales = 81960.99;
      const chelTotalGp = 19744.74;
      return {
        ...base,
        dealership: 'Booran Cheltenham',
        kpis: {
          partsSales: chelTotalSales,
          partsGp: chelTotalGp,
          gpPercent: 24.1,
          invoices: chelInvoices.length > 0 ? chelInvoices.length : 360,
          linesSold: 948,
          avgSalePerInv: 227.67,
          avgGpPerInv: 54.85,
          dailyTarget: 5400.00,
          mtdActual: chelTotalSales,
          projectedSales: 102500.00,
          pendingInvsCount: 2,
          pendingInvsValue: 840.00,
        },
        salesByCounterman: chelCountermen.length > 0 ? chelCountermen : base.salesByCounterman,
        salesByRegion: [
          { region: 'Cheltenham Metro', partsSales: 78500.11, partsGp: 19120.40, gpPercent: 24.4, noInvs: 342 },
          { region: 'Unassigned', partsSales: 3460.88, partsGp: 624.34, gpPercent: 18.0, noInvs: 18 },
        ],
        invoices: chelInvoices.length > 0 ? chelInvoices : base.invoices.slice(5),
      };
    }

    // Default: Booran Cheltenham Group (783)
    return base;
  }

  getPartsFranchisePerformance(dealerId?: number, period?: string) {
    const data = this.readJsonFile('parts-data.json');
    const base = data?.franchisePerformance;
    if (!base) return { error: 'Parts Franchise Performance data not found' };

    if (dealerId === 785) {
      // Cranbourne Hyundai & Chery
      const filteredMakes = (base.salesByMake || []).filter((m: any) =>
        m.make === 'CHERY' || m.make === 'HYUNDAI' || m.code === 'CY' || m.code === 'HY'
      );
      const filteredRaw = (base.rawSales || []).filter((r: any) =>
        r.make === 'CHERY' || r.make === 'HYUNDAI'
      );
      return {
        ...base,
        dealership: 'Cranbourne Hyundai & Chery',
        salesByMake: filteredMakes.length > 0 ? filteredMakes : base.salesByMake,
        rawSales: filteredRaw.length > 0 ? filteredRaw : base.rawSales,
      };
    }

    if (dealerId === 794) {
      // Booran Cheltenham
      const filteredMakes = (base.salesByMake || []).filter((m: any) =>
        m.make !== 'CHERY' && m.make !== 'HYUNDAI'
      );
      const filteredRaw = (base.rawSales || []).filter((r: any) =>
        r.make !== 'CHERY' && r.make !== 'HYUNDAI'
      );
      return {
        ...base,
        dealership: 'Booran Cheltenham',
        salesByMake: filteredMakes.length > 0 ? filteredMakes : base.salesByMake,
        rawSales: filteredRaw.length > 0 ? filteredRaw : base.rawSales,
      };
    }

    return base;
  }

  getPartsPending(dealerId?: number, period?: string) {
    const data = this.readJsonFile('parts-data.json');
    const base = data?.pendingAnalysis;
    if (!base) return { error: 'Parts Pending data not found' };

    if (dealerId === 785) {
      // Cranbourne Hyundai & Chery
      const filtered = (base.pendingInvoices || []).filter((inv: any) =>
        inv.acctgMake === 'HY' || inv.acctgMake === 'CY' || inv.counterman?.includes('NICK')
      );
      return {
        ...base,
        dealership: 'Cranbourne Hyundai & Chery',
        pendingInvoices: filtered.length > 0 ? filtered : base.pendingInvoices,
        countermanSummary: (base.countermanSummary || []).filter((c: any) =>
          c.counterman?.includes('NICK') || c.name?.includes('NICK')
        ),
      };
    }

    if (dealerId === 794) {
      // Booran Cheltenham
      const filtered = (base.pendingInvoices || []).filter((inv: any) =>
        inv.acctgMake !== 'HY' && inv.acctgMake !== 'CY' && !inv.counterman?.includes('NICK')
      );
      return {
        ...base,
        dealership: 'Booran Cheltenham',
        pendingInvoices: filtered.length > 0 ? filtered : base.pendingInvoices,
        countermanSummary: (base.countermanSummary || []).filter((c: any) =>
          !c.counterman?.includes('NICK') && !c.name?.includes('NICK')
        ),
      };
    }

    return base;
  }

  getPartsCustomerSales(dealerId?: number, period?: string) {
    const data = this.readJsonFile('parts-data.json');
    const base = data?.customerSales;
    if (!base) return { error: 'Parts Customer Sales data not found' };

    if (dealerId === 785) {
      // Cranbourne: focus on customers with Chery/Hyundai sales
      const filtered = (base.customers || []).filter((c: any) => (c.cy || 0) > 0 || (c.hy || 0) > 0);
      return {
        ...base,
        dealership: 'Cranbourne Hyundai & Chery',
        customers: filtered.length > 0 ? filtered : base.customers,
      };
    }

    if (dealerId === 794) {
      // Cheltenham: focus on customers with Nissan/other sales
      const filtered = (base.customers || []).filter((c: any) => (c.ng || 0) > 0 || (c.ty || 0) > 0);
      return {
        ...base,
        dealership: 'Booran Cheltenham',
        customers: filtered.length > 0 ? filtered : base.customers,
      };
    }

    return base;
  }

  getPartsInventory(dealerId?: number, period?: string) {
    const data = this.readJsonFile('parts-data.json');
    const base = data?.inventoryAnalysis;
    if (!base) return { error: 'Parts Inventory data not found' };

    if (dealerId === 785) {
      // Cranbourne: Chery & Hyundai inventory
      const isCranbourne = (m: string) => m === 'CHERY' || m === 'HYUNDAI';
      return {
        ...base,
        dealership: 'Cranbourne Hyundai & Chery',
        summaryByMake: (base.summaryByMake || []).filter((s: any) => isCranbourne(s.make)),
        summaryByAge: (base.summaryByAge || []).map((grp: any) => ({
          ...grp,
          makes: (grp.makes || []).filter((m: any) => isCranbourne(m.make)),
        })).filter((grp: any) => grp.makes.length > 0),
        summaryBySource: (base.summaryBySource || []).filter((s: any) => isCranbourne(s.make)),
        partsNeverSold: (base.partsNeverSold || []).filter((s: any) => isCranbourne(s.make)),
        rawInventory: (base.rawInventory || []).filter((r: any) => isCranbourne(r.make)),
      };
    }

    if (dealerId === 794) {
      // Cheltenham: other makes
      const isCheltenham = (m: string) => m !== 'CHERY' && m !== 'HYUNDAI';
      return {
        ...base,
        dealership: 'Booran Cheltenham',
        summaryByMake: (base.summaryByMake || []).filter((s: any) => isCheltenham(s.make)),
        summaryByAge: (base.summaryByAge || []).map((grp: any) => ({
          ...grp,
          makes: (grp.makes || []).filter((m: any) => isCheltenham(m.make)),
        })).filter((grp: any) => grp.makes.length > 0),
        summaryBySource: (base.summaryBySource || []).filter((s: any) => isCheltenham(s.make)),
        partsNeverSold: (base.partsNeverSold || []).filter((s: any) => isCheltenham(s.make)),
        rawInventory: (base.rawInventory || []).filter((r: any) => isCheltenham(r.make)),
      };
    }

    return base;
  }

  async syncFromSource(params?: any) {
    try {
      const latest = await this.syncLogModel.findOne().sort({ syncedAt: -1 }).lean().exec();
      if (latest) {
        return {
          success: true,
          source: latest.source,
          period: latest.period,
          stores: latest.stores,
          lastSync: latest.syncedAt,
          status: latest.status || 'Synchronized',
          recordsUpdated: latest.rawRecordsFetched || latest.reportDocsUpserted || 0,
          reportDocsUpserted: latest.reportDocsUpserted,
          details: latest.details,
          message: `Synced ${latest.rawRecordsFetched} ERA Power records across stores ${(latest.stores || []).join(', ')} (${latest.period}).`,
        };
      }
    } catch (e) {
      console.error('Error reading sync_logs:', e);
    }
    return {
      success: true,
      lastSync: new Date().toISOString(),
      status: 'Synchronized',
      recordsUpdated: 0,
      message: 'No ERA Power sync logs found yet. Run `python era_sync.py` to populate MongoDB.',
    };
  }
}
