import { Body, Controller, Get, Param, Post, Query, UseGuards, Logger, Req, HttpException, HttpStatus } from '@nestjs/common';
import { SecurityAuditService, SecurityAuditResult } from './security-audit.service';
import { ApiTags, ApiOperation, ApiResponse, ApiBearerAuth } from '@nestjs/swagger';
import { IsString, IsOptional } from 'class-validator';
import { JwtAuthGuard } from '../auth/guards/jwt-auth.guard';
import { ContractStorageService } from '../contracts/services/contract-storage.service';
import { UsersService } from '../users/users.service';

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
    private readonly usersService: UsersService,
  ) { }

  @Post('audit')
  @ApiOperation({ summary: 'Run a full security audit on Solidity code' })
  @ApiResponse({ status: 201, description: 'The security audit result.' })
  async auditContract(@Req() req: any, @Body() dto: AuditContractDto): Promise<SecurityAuditResult> {
    const userId = req.user.sub || req.user.userId;
    const lines = dto.code.split('\n').filter(l => l.trim()).length;
    const cost = Math.max(10, Math.ceil(lines * 0.10));

    // Check balance first
    const user = await this.usersService.findById(userId);
    if (!user || user.pctBalance < cost) {
      this.logger.warn(`❌ Audit rejected: User ${userId} has insufficient PCT (needed ${cost}, has ${user?.pctBalance})`);
      throw new HttpException({
        message: 'Insufficient PCT balance for security audit',
        required: cost,
        balance: user?.pctBalance || 0
      }, HttpStatus.PAYMENT_REQUIRED);
    }

    this.logger.log(`🔒 Audit request — Cost: ${cost} PCT, lines: ${lines}`);
    const result = await this.securityAuditService.auditContract(
      dto.code,
      dto.contractName,
      dto.forceRefresh ?? false,
      dto.fixedVulnerabilities,
    );

    // Deduct
    const deduction = await this.usersService.deductPctBalanceById(userId, cost);
    result.pctCost = cost;
    result.pctNewBalance = deduction.newBalance;
    
    return result;
  }

  @Post('audit/:contractId')
  @ApiOperation({ summary: 'Run audit on a stored contract by ID and persist result' })
  @ApiResponse({ status: 201, description: 'Audit result saved on the contract.' })
  async auditStoredContract(
    @Req() req: any,
    @Param('contractId') contractId: string,
  ): Promise<SecurityAuditResult> {
    const userId = req.user.sub || req.user.userId;
    this.logger.log(`🔒 Auditing stored contract: ${contractId}`);

    const contract = await this.contractStorageService.getContractById(contractId);
    if (!contract) {
      throw new Error(`Contract not found: ${contractId}`);
    }

    const lines = contract.solidityCode.split('\n').filter(l => l.trim()).length;
    const cost = Math.max(10, Math.ceil(lines * 0.10));

    // Check balance
    const user = await this.usersService.findById(userId);
    if (!user || user.pctBalance < cost) {
      throw new HttpException({
        message: 'Insufficient PCT balance for security audit',
        required: cost,
        balance: user?.pctBalance || 0
      }, HttpStatus.PAYMENT_REQUIRED);
    }

    const result = await this.securityAuditService.auditContract(
      contract.solidityCode,
      contract.contractName,
    );

    // Persist result on the contract document
    await this.contractStorageService.saveAuditResult(contractId, result as any);
    this.logger.log(`✅ Audit saved for ${contract.contractName} — Score: ${result.overallScore}/100`);

    // Deduct
    const deduction = await this.usersService.deductPctBalanceById(userId, cost);
    result.pctCost = cost;
    result.pctNewBalance = deduction.newBalance;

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
