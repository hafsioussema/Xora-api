import { Controller, Post, Body, Logger, UseGuards, Req, HttpException, HttpStatus } from '@nestjs/common';
import { UsersService } from '../users/users.service';
import {
  VisualEditorService,
  ContractStructure,
  EditResult,
} from './services/visual-editor.service';
import { IsString, IsNotEmpty, IsOptional, IsNumber, IsArray, ValidateNested } from 'class-validator';
import { Type } from 'class-transformer';
import { JwtAuthGuard } from '../auth/guards/jwt-auth.guard';
import { ApiBearerAuth } from '@nestjs/swagger';

class ParseStructureDto {
  @IsString()
  @IsNotEmpty()
  code: string;
}

class AiEditDto {
  @IsString()
  @IsNotEmpty()
  code: string;

  @IsString()
  @IsNotEmpty()
  instruction: string;

  @IsOptional()
  selection?: { startLine: number; endLine: number };
}

class CompileCheckDto {
  @IsString()
  @IsNotEmpty()
  code: string;
}

class CompileFullDto {
  @IsString()
  @IsNotEmpty()
  code: string;

  @IsString()
  @IsOptional()
  contractName?: string;
}

class VulnerabilityDto {
  @IsString() title: string;
  @IsString() description: string;
  @IsString() recommendation: string;
  @IsOptional() lineNumbers?: number[];
}

class BatchFixDto {
  @IsString()
  @IsNotEmpty()
  code: string;

  @IsArray()
  vulnerabilities: VulnerabilityDto[];
}

@Controller('codegen/editor')
@UseGuards(JwtAuthGuard)
@ApiBearerAuth('JWT')
export class VisualEditorController {
  private readonly logger = new Logger(VisualEditorController.name);

  constructor(
    private visualEditorService: VisualEditorService,
    private usersService: UsersService,
  ) { }

  /**
   * POST /api/codegen/editor/parse-structure
   * Parse Solidity code into structured representation
   */
  @Post('parse-structure')
  parseStructure(@Body() dto: ParseStructureDto): ContractStructure {
    this.logger.log('📐 Parsing contract structure');
    return this.visualEditorService.parseStructure(dto.code);
  }

  /**
   * POST /api/codegen/editor/ai-edit
   * AI-assisted code editing — charges PCTT on-chain via Hedera allowance
   */
  @Post('ai-edit')
  async aiEdit(@Req() req: any, @Body() dto: AiEditDto): Promise<EditResult> {
    this.logger.log(`✏️ AI edit request: "${dto.instruction.substring(0, 50)}..."`);
    
    const userId = req.user.sub || req.user.userId;
    const lines = dto.code.split('\n').filter(l => l.trim()).length;
    const cost = Math.max(5, Math.ceil(lines * 0.05));

    // Check live on-chain PCTT balance from Hedera testnet mirror node
    const pcttBalance = await this.usersService.getPcttBalanceById(userId);
    if (pcttBalance < cost) {
      throw new HttpException({
        message: 'Insufficient PCTT balance for AI edit',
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
      const result = await this.visualEditorService.aiEdit({
        instruction: dto.instruction,
        code: dto.code,
        selection: dto.selection,
      });
      result.pcttCost = cost;
      result.pcttNewBalance = await this.usersService.getPcttBalanceById(userId);
      return result;
    } catch (err) {
      await this.usersService.refundPcttBalanceById(userId, cost);
      throw err;
    }
  }

  /**
   * POST /api/codegen/editor/batch-fix
   * Fix ALL vulnerabilities in a single AI call + single compile — charges PCTT on-chain
   */
  @Post('batch-fix')
  async batchFix(@Req() req: any, @Body() dto: BatchFixDto): Promise<EditResult> {
    this.logger.log(`🔧 Batch-fix request: ${dto.vulnerabilities.length} vulnerabilities`);
    
    const userId = req.user.sub || req.user.userId;
    const lines = dto.code.split('\n').filter(l => l.trim()).length;
    const cost = Math.max(5, Math.ceil(lines * 0.05));

    // Check live on-chain PCTT balance from Hedera testnet mirror node
    const pcttBalance = await this.usersService.getPcttBalanceById(userId);
    if (pcttBalance < cost) {
      throw new HttpException({
        message: 'Insufficient PCTT balance for Auto-Fix',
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
      const result = await this.visualEditorService.aiBatchFix(dto.code, dto.vulnerabilities);
      result.pcttCost = cost;
      result.pcttNewBalance = await this.usersService.getPcttBalanceById(userId);
      return result;
    } catch (err) {
      await this.usersService.refundPcttBalanceById(userId, cost);
      throw err;
    }
  }

  /**
   * POST /api/codegen/editor/compile-check
   * Quick compilation check
   */
  @Post('compile-check')
  async compileCheck(@Body() dto: CompileCheckDto): Promise<{
    success: boolean;
    errors: { message: string; line?: number; severity: string }[];
    warnings: string[];
  }> {
    this.logger.log('🔨 Compile check request');
    return this.visualEditorService.compileCheck(dto.code);
  }

  /**
   * POST /api/codegen/editor/compile-full
   * Full compilation — returns ABI + bytecode for deployment
   */
  @Post('compile-full')
  async compileFull(@Body() dto: CompileFullDto): Promise<{
    success: boolean;
    abi: string;
    bytecode: string;
    contractName: string;
    errors: { message: string; line?: number; severity: string }[];
    warnings: string[];
  }> {
    this.logger.log('🔨 Full compilation request (for deployment)');
    return this.visualEditorService.compileFull(dto.code, dto.contractName);
  }
}
