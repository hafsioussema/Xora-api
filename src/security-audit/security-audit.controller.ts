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

    // Check live on-chain PCTT balance from Hedera testnet mirror node
    const pcttBalance = await this.usersService.getPcttBalanceById(userId);
    if (pcttBalance < cost) {
      this.logger.warn(`❌ Audit rejected: User ${userId} has insufficient PCTT (needed ${cost}, has ${pcttBalance})`);
      throw new HttpException({
        message: 'Insufficient PCTT balance for security audit',
        required: cost,
        pcttBalance,
      }, HttpStatus.PAYMENT_REQUIRED);
    }

    this.logger.log(`🔒 Audit request — Cost: ${cost} PCTT, lines: ${lines}`);

    const deduction = await this.usersService.deductPcttBalanceById(userId, cost);
    if (!deduction.success) {
      throw new HttpException(
        {
          message: deduction.error || 'PCTT payment failed',
          required: cost,
          pcttBalance: deduction.newBalance,
        },
        HttpStatus.PAYMENT_REQUIRED,
      );
    }

    try {
      const result = await this.securityAuditService.auditContract(
        dto.code,
        dto.contractName,
        dto.forceRefresh ?? false,
        dto.fixedVulnerabilities,
      );
      result.pcttCost = cost;
      result.pcttNewBalance = await this.usersService.getPcttBalanceById(userId);
      return result;
    } catch (err) {
      await this.usersService.refundPcttBalanceById(userId, cost);
      throw err;
    }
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

    // Check live on-chain PCTT balance from Hedera testnet mirror node
    const pcttBalance = await this.usersService.getPcttBalanceById(userId);
    if (pcttBalance < cost) {
      throw new HttpException({
        message: 'Insufficient PCTT balance for security audit',
        required: cost,
        pcttBalance,
      }, HttpStatus.PAYMENT_REQUIRED);
    }

    const deduction = await this.usersService.deductPcttBalanceById(userId, cost);
    if (!deduction.success) {
      throw new HttpException(
        {
          message: deduction.error || 'PCTT payment failed',
          required: cost,
          pcttBalance: deduction.newBalance,
        },
        HttpStatus.PAYMENT_REQUIRED,
      );
    }

    try {
      const result = await this.securityAuditService.auditContract(
        contract.solidityCode,
        contract.contractName,
      );

      await this.contractStorageService.saveAuditResult(contractId, result as any);
      this.logger.log(`✅ Audit saved for ${contract.contractName} — Score: ${result.overallScore}/100`);

      result.pcttCost = cost;
      result.pcttNewBalance = await this.usersService.getPcttBalanceById(userId);
      return result;
    } catch (err) {
      await this.usersService.refundPcttBalanceById(userId, cost);
      throw err;
    }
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
