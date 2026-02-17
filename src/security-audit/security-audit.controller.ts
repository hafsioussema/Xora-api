import { Body, Controller, Post, UseGuards } from '@nestjs/common';
import { SecurityAuditService, SecurityAuditResult } from './security-audit.service';
import { ApiTags, ApiOperation, ApiResponse, ApiBearerAuth } from '@nestjs/swagger';
import { IsString, IsOptional } from 'class-validator';
import { JwtAuthGuard } from '../auth/guards/jwt-auth.guard';

class AuditContractDto {
  @IsString()
  code: string;

  @IsOptional()
  @IsString()
  contractName?: string;
}

@ApiTags('Security Audit')
@Controller('security-audit')
@UseGuards(JwtAuthGuard)
@ApiBearerAuth('JWT')
export class SecurityAuditController {
  constructor(private readonly securityAuditService: SecurityAuditService) { }

  @Post('audit')
  @ApiOperation({ summary: 'Run a full security audit on Solidity code' })
  @ApiResponse({ status: 201, description: 'The security audit result.' })
  async auditContract(@Body() dto: AuditContractDto): Promise<SecurityAuditResult> {
    return this.securityAuditService.auditContract(dto.code, dto.contractName);
  }
}
