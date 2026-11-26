import { Controller, Get, Post, Patch, Param, Query, Body } from '@nestjs/common';
import { ReportsService } from './reports.service';

@Controller('reports')
export class ReportsController {
  constructor(private readonly reportsService: ReportsService) {}

  @Get('periods')
  getPeriods() {
    return this.reportsService.getPeriods();
  }

  @Get('tech-wip')
  getTechWip(
    @Query('dealerId') dealerId?: string,
    @Query('period') period?: string,
    @Query() query?: Record<string, string>,
  ) {
    const id = dealerId ? parseInt(dealerId, 10) : undefined;
    return this.reportsService.getTechWip(id, period, query);
  }

  @Get('technician-performance')
  getTechnicianPerformance(
    @Query('dealerId') dealerId?: string,
    @Query('period') period?: string,
    @Query() query?: Record<string, string>,
  ) {
    const id = dealerId ? parseInt(dealerId, 10) : undefined;
    return this.reportsService.getTechnicianPerformance(id, period, query);
  }

  @Get('advisor-reports')
  getAdvisorReports(
    @Query('dealerId') dealerId?: string,
    @Query('period') period?: string,
    @Query() query?: Record<string, string>,
  ) {
    const id = dealerId ? parseInt(dealerId, 10) : undefined;
    return this.reportsService.getAdvisorReports(id, period, query);
  }

  @Get('open-ro')
  getOpenRo(
    @Query('dealerId') dealerId?: string,
    @Query('period') period?: string,
    @Query() query?: Record<string, string>,
  ) {
    const id = dealerId ? parseInt(dealerId, 10) : undefined;
    return this.reportsService.getOpenRo(id, period, query);
  }

  @Get('open-wty')
  getOpenWty(
    @Query('dealerId') dealerId?: string,
    @Query('period') period?: string,
    @Query() query?: Record<string, string>,
  ) {
    const id = dealerId ? parseInt(dealerId, 10) : undefined;
    return this.reportsService.getOpenWty(id, period, query);
  }

  @Get('dept-labour')
  getDeptLabour(
    @Query('dealerId') dealerId?: string,
    @Query('period') period?: string,
    @Query() query?: Record<string, string>,
  ) {
    const id = dealerId ? parseInt(dealerId, 10) : undefined;
    return this.reportsService.getDeptLabour(id, period, query);
  }

  @Get('non-prod')
  getNonProd(
    @Query('dealerId') dealerId?: string,
    @Query('period') period?: string,
    @Query() query?: Record<string, string>,
  ) {
    const id = dealerId ? parseInt(dealerId, 10) : undefined;
    return this.reportsService.getNonProd(id, period, query);
  }

  @Get('parts-dept-performance')
  getPartsDeptPerformance(
    @Query('dealerId') dealerId?: string,
    @Query('period') period?: string,
    @Query() query?: Record<string, string>,
  ) {
    const id = dealerId ? parseInt(dealerId, 10) : undefined;
    return this.reportsService.getPartsDeptPerformance(id, period, query);
  }

  @Get('parts-franchise-performance')
  getPartsFranchisePerformance(
    @Query('dealerId') dealerId?: string,
    @Query('period') period?: string,
    @Query() query?: Record<string, string>,
  ) {
    const id = dealerId ? parseInt(dealerId, 10) : undefined;
    return this.reportsService.getPartsFranchisePerformance(id, period, query);
  }

  @Get('parts-pending')
  getPartsPending(
    @Query('dealerId') dealerId?: string,
    @Query('period') period?: string,
    @Query() query?: Record<string, string>,
  ) {
    const id = dealerId ? parseInt(dealerId, 10) : undefined;
    return this.reportsService.getPartsPending(id, period, query);
  }

  @Get('parts-customer-sales')
  getPartsCustomerSales(
    @Query('dealerId') dealerId?: string,
    @Query('period') period?: string,
    @Query() query?: Record<string, string>,
  ) {
    const id = dealerId ? parseInt(dealerId, 10) : undefined;
    return this.reportsService.getPartsCustomerSales(id, period, query);
  }

  @Get('parts-inventory')
  getPartsInventory(
    @Query('dealerId') dealerId?: string,
    @Query('period') period?: string,
    @Query() query?: Record<string, string>,
  ) {
    const id = dealerId ? parseInt(dealerId, 10) : undefined;
    return this.reportsService.getPartsInventory(id, period, query);
  }

  @Patch('open-ro/:roNo')
  saveOpenRoNote(@Param('roNo') roNo: string, @Body() body: any) {
    return this.reportsService.saveOpenRoNote(roNo, body);
  }

  @Get('targets')
  getTarget(
    @Query('dealerId') dealerId?: string,
    @Query('period') period?: string,
  ) {
    const id = dealerId ? parseInt(dealerId, 10) : 783;
    return this.reportsService.getTarget(id, period);
  }

  @Post('targets')
  saveTarget(@Body() body: any) {
    return this.reportsService.saveTarget(body);
  }

  @Post('sync')
  syncData(@Body() body: any) {
    return this.reportsService.syncFromSource(body);
  }
}
