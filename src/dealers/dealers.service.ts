import { Injectable } from '@nestjs/common';

export interface Dealer {
  id: number;
  name: string;
  isGroup: boolean;
  parentId?: number;
}

@Injectable()
export class DealersService {
  private readonly dealers: Dealer[] = [
    { id: 783, name: 'Booran Cheltenham Group', isGroup: true },
    { id: 785, name: 'Cranbourne Hyundai & Chery', isGroup: false, parentId: 783 },
    { id: 794, name: 'Booran Cheltenham', isGroup: false, parentId: 783 },
  ];

  findAll(): Dealer[] {
    return this.dealers;
  }

  findById(id: number): Dealer | undefined {
    return this.dealers.find(d => d.id === id);
  }
}
