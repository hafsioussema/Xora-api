import { Body, Controller, Post } from '@nestjs/common';
import { SecurityAuditService, SecurityAuditResult } from './security-audit.service';
import { ApiTags, ApiOperation, ApiResponse } from '@nestjs/swagger';
import { IsString, IsOptional } from 'class-validator';

class AuditContractDto {
  @IsString()
  code: string;

  @IsOptional()
  @IsString()
  contractName?: string;
}

@ApiTags('Security Audit')
@Controller('security-audit')
export class SecurityAuditController {
  constructor(private readonly securityAuditService: SecurityAuditService) { }

  @Post('audit')
  @ApiOperation({ summary: 'Run a full security audit on Solidity code' })
  @ApiResponse({ status: 201, description: 'The security audit result.' })
  async auditContract(@Body() dto: AuditContractDto): Promise<SecurityAuditResult> {
    return this.securityAuditService.auditContract(dto.code, dto.contractName);
  }
}
