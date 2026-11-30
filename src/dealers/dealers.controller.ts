import { Controller, Get, Patch, Param, Body, ParseIntPipe, UseGuards } from '@nestjs/common';
import { DealersService } from './dealers.service';
import type { Dealer } from './dealers.service';
import { JwtAuthGuard } from '../auth/jwt-auth.guard';

@Controller('dealers')
export class DealersController {
  constructor(private readonly dealersService: DealersService) {}

  @Get()
  getDealers(): Promise<Dealer[]> {
    return this.dealersService.findAll();
  }

  @Get(':id')
  getDealerById(@Param('id', ParseIntPipe) id: number): Promise<Dealer | undefined> {
    return this.dealersService.findById(id);
  }

  @Patch(':id')
  @UseGuards(JwtAuthGuard)
  updateDealer(
    @Param('id', ParseIntPipe) id: number,
    @Body() body: Partial<Dealer>,
  ): Promise<Dealer | undefined> {
    return this.dealersService.updateDealer(id, body);
  }
}
