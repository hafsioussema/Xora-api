import { Body, Controller, Get, Param, Post, Query, UseGuards, Logger } from '@nestjs/common';
import { SecurityAuditService, SecurityAuditResult } from './security-audit.service';
import { ApiTags, ApiOperation, ApiResponse, ApiBearerAuth } from '@nestjs/swagger';
import { IsString, IsOptional } from 'class-validator';
import { JwtAuthGuard } from '../auth/guards/jwt-auth.guard';
import { ContractStorageService } from '../contracts/services/contract-storage.service';

class FixedVulnDto {
  category: string;
  title: string;
  description?: string;
}

class AuditContractDto {
  @IsString()
  code: string;

  @IsOptional()
  @IsString()
  contractName?: string;

  @IsOptional()
  forceRefresh?: boolean;

  @IsOptional()
  fixedVulnerabilities?: FixedVulnDto[];
}

@ApiTags('Security Audit')
@Controller('security-audit')
@UseGuards(JwtAuthGuard)
@ApiBearerAuth('JWT')
export class SecurityAuditController {
  private readonly logger = new Logger(SecurityAuditController.name);

  constructor(
    private readonly securityAuditService: SecurityAuditService,
    private readonly contractStorageService: ContractStorageService,
  ) { }

  @Post('audit')
  @ApiOperation({ summary: 'Run a full security audit on Solidity code' })
  @ApiResponse({ status: 201, description: 'The security audit result.' })
  async auditContract(@Body() dto: AuditContractDto): Promise<SecurityAuditResult> {
    this.logger.log(`🔒 Audit request — fixedVulnerabilities: ${dto.fixedVulnerabilities?.length ?? 0}`);
    return this.securityAuditService.auditContract(
      dto.code,
      dto.contractName,
      dto.forceRefresh ?? false,
      dto.fixedVulnerabilities,
    );
  }

  @Post('audit/:contractId')
  @ApiOperation({ summary: 'Run audit on a stored contract by ID and persist result' })
  @ApiResponse({ status: 201, description: 'Audit result saved on the contract.' })
  async auditStoredContract(
    @Param('contractId') contractId: string,
  ): Promise<SecurityAuditResult> {
    this.logger.log(`🔒 Auditing stored contract: ${contractId}`);

    const contract = await this.contractStorageService.getContractById(contractId);
    if (!contract) {
      throw new Error(`Contract not found: ${contractId}`);
    }

    const result = await this.securityAuditService.auditContract(
      contract.solidityCode,
      contract.contractName,
    );

    // Persist result on the contract document
    await this.contractStorageService.saveAuditResult(contractId, result as any);
    this.logger.log(`✅ Audit saved for ${contract.contractName} — Score: ${result.overallScore}/100`);

    return result;
  }

  @Get('history')
  @ApiOperation({ summary: 'Get contracts that have been audited' })
  @ApiResponse({ status: 200, description: 'List of audited contracts.' })
  async getAuditHistory(
    @Query('limit') limit: string = '20',
    @Query('skip') skip: string = '0',
  ): Promise<any> {
    this.logger.log(`📋 Getting audit history`);
    return this.contractStorageService.getAuditedContracts(
      parseInt(limit),
      parseInt(skip),
    );
  }
}
