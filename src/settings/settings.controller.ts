import {
  Controller,
  Get,
  Post,
  Patch,
  Delete,
  Param,
  Query,
  Body,
  Request,
  ParseIntPipe,
  UseGuards,
} from '@nestjs/common';
import { SettingsService } from './settings.service';
import { JwtAuthGuard } from '../auth/jwt-auth.guard';

@Controller('settings')
@UseGuards(JwtAuthGuard)
export class SettingsController {
  constructor(private readonly settingsService: SettingsService) {}

  // Users Management
  @Get('users')
  getUsers(@Query('dealerId') dealerId?: string) {
    const id = dealerId ? parseInt(dealerId, 10) : undefined;
    return this.settingsService.getUsers(id);
  }

  @Post('users')
  createUser(@Body() body: any) {
    return this.settingsService.createUser(body);
  }

  @Patch('users/:id')
  updateUser(@Param('id') id: string, @Body() body: any) {
    return this.settingsService.updateUser(id, body);
  }

  @Delete('users/:id')
  deleteUser(@Param('id') id: string, @Request() req: any) {
    const currentUserId = req?.user?._id?.toString() || req?.user?.id;
    return this.settingsService.deleteUser(id, currentUserId);
  }

  // Service Settings
  @Get('service/:dealerId')
  getServiceSettings(@Param('dealerId', ParseIntPipe) dealerId: number) {
    return this.settingsService.getServiceSettings(dealerId);
  }

  @Patch('service/:dealerId')
  updateServiceSettings(
    @Param('dealerId', ParseIntPipe) dealerId: number,
    @Body() body: Record<string, any>,
  ) {
    return this.settingsService.updateServiceSettings(dealerId, body);
  }

  @Post('service/:dealerId/resort')
  resortServiceCategories(@Param('dealerId', ParseIntPipe) dealerId: number) {
    return this.settingsService.resortServiceCategories(dealerId);
  }

  @Post('service/:dealerId/test-email')
  testServiceEmail(
    @Param('dealerId', ParseIntPipe) dealerId: number,
    @Body() body: { reportKey: string; recipientEmail: string },
  ) {
    return this.settingsService.testServiceEmail(
      dealerId,
      body?.reportKey,
      body?.recipientEmail,
    );
  }

  // Parts Settings
  @Get('parts/:dealerId')
  getPartsSettings(@Param('dealerId', ParseIntPipe) dealerId: number) {
    return this.settingsService.getPartsSettings(dealerId);
  }

  @Patch('parts/:dealerId')
  updatePartsSettings(
    @Param('dealerId', ParseIntPipe) dealerId: number,
    @Body() body: Record<string, any>,
  ) {
    return this.settingsService.updatePartsSettings(dealerId, body);
  }

  @Post('parts/:dealerId/test-email')
  testPartsEmail(
    @Param('dealerId', ParseIntPipe) dealerId: number,
    @Body() body: { reportKey: string; recipientEmail: string },
  ) {
    return this.settingsService.testPartsEmail(
      dealerId,
      body?.reportKey,
      body?.recipientEmail,
    );
  }
}

