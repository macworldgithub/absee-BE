import { Controller, Get, Param, ParseIntPipe } from '@nestjs/common';
import { DealersService } from './dealers.service';
import type { Dealer } from './dealers.service';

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
}
