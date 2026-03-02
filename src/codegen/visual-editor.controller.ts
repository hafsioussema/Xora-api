import { Controller, Post, Body, Logger, UseGuards } from '@nestjs/common';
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

  constructor(private visualEditorService: VisualEditorService) { }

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
   * AI-assisted code editing
   */
  @Post('ai-edit')
  async aiEdit(@Body() dto: AiEditDto): Promise<EditResult> {
    this.logger.log(`✏️ AI edit request: "${dto.instruction.substring(0, 50)}..."`);
    return this.visualEditorService.aiEdit({
      instruction: dto.instruction,
      code: dto.code,
      selection: dto.selection,
    });
  }

  /**
   * POST /api/codegen/editor/batch-fix
   * Fix ALL vulnerabilities in a single AI call + single compile
   */
  @Post('batch-fix')
  async batchFix(@Body() dto: BatchFixDto): Promise<EditResult> {
    this.logger.log(`🔧 Batch-fix request: ${dto.vulnerabilities.length} vulnerabilities`);
    return this.visualEditorService.aiBatchFix(dto.code, dto.vulnerabilities);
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
