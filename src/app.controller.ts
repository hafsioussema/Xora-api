import { Controller, Get } from '@nestjs/common';
import { ApiOperation, ApiResponse } from '@nestjs/swagger';
import { AppService } from './app.service';

@Controller()
export class AppController {
  constructor(private readonly appService: AppService) {}

  @Get()
  @ApiOperation({
    summary: 'Endpoint racine API',
    description: 'Retourne un message de bienvenue',
  })
  @ApiResponse({
    status: 200,
    description: 'Message de bienvenue',
  })
  getHello(): string {
    return this.appService.getHello();
  }

  @Get('health')
  @ApiOperation({
    summary: 'Vérifier la santé du serveur',
    description: 'Retourne le statut du serveur et l\'horodatage actuel',
  })
  @ApiResponse({
    status: 200,
    description: 'Serveur en bon état',
    schema: {
      properties: {
        status: { type: 'string' },
        timestamp: { type: 'string', format: 'date-time' },
      },
    },
  })
  health() {
    return { status: 'ok', timestamp: new Date() };
  }
}
