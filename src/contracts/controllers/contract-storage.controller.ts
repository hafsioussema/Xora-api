import { Controller, Post, Get, Param, Body, Query, Logger, UseGuards } from '@nestjs/common';
import { ContractStorageService } from '../services/contract-storage.service';
import { JwtAuthGuard } from '../../auth/guards/jwt-auth.guard';
import { ApiBearerAuth } from '@nestjs/swagger';

@Controller('contracts')
@UseGuards(JwtAuthGuard)
@ApiBearerAuth('JWT')
export class ContractStorageController {
  private readonly logger = new Logger(ContractStorageController.name);

  constructor(private storageService: ContractStorageService) { }

  /**
   * GET /api/contracts
   * List all contracts (paginated)
   */
  @Get()
  async listContracts(
    @Query('limit') limit: string = '20',
    @Query('skip') skip: string = '0',
  ): Promise<any> {
    this.logger.log(`📋 Listing contracts (limit: ${limit}, skip: ${skip})`);
    return this.storageService.getAllContracts(parseInt(limit), parseInt(skip));
  }

  /**
   * GET /api/contracts/stats
   * Get global deployment statistics
   */
  @Get('stats')
  async getGlobalStats(): Promise<any> {
    this.logger.log(`📊 Getting global stats`);
    return this.storageService.getDeploymentStats();
  }

  /**
   * GET /api/contracts/:id
   * Get contract by ID
   */
  @Get(':id')
  async getContract(@Param('id') contractId: string): Promise<any> {
    this.logger.log(`📖 Getting contract: ${contractId}`);
    return this.storageService.getContractById(contractId);
  }

  /**
   * GET /api/contracts/user/:userId
   * Get all contracts for a user
   */
  @Get('user/:userId')
  async getUserContracts(
    @Param('userId') userId: string,
    @Query('limit') limit: string = '10',
    @Query('skip') skip: string = '0',
  ): Promise<any> {
    this.logger.log(`👤 Getting contracts for user: ${userId}`);
    return this.storageService.getUserContracts(
      userId,
      parseInt(limit),
      parseInt(skip),
    );
  }

  /**
   * POST /api/contracts/search
   * Search contracts
   */
  @Post('search')
  async searchContracts(
    @Body() request: { query: string; userId?: string; status?: string },
  ): Promise<any> {
    this.logger.log(`🔍 Searching contracts: ${request.query}`);
    return this.storageService.searchContracts(
      request.query,
      request.userId,
      request.status,
    );
  }

  /**
   * POST /api/contracts/:id/code
   * Update contract Solidity source code (manual edits from the editor)
   */
  @Post(':id/code')
  async updateCode(
    @Param('id') contractId: string,
    @Body() request: { solidityCode: string; contractName?: string },
  ): Promise<any> {
    this.logger.log(`✏️ Updating source code for contract: ${contractId}`);
    return this.storageService.updateContractCode(contractId, request.solidityCode, request.contractName);
  }

  /**
   * POST /api/contracts/:id/status
   * Update contract status
   */
  @Post(':id/status')
  async updateStatus(
    @Param('id') contractId: string,
    @Body() request: { status: 'draft' | 'validated' | 'deployed' | 'archived' },
  ): Promise<any> {
    this.logger.log(`✏️ Updating status for ${contractId}: ${request.status}`);
    return this.storageService.updateContractStatus(contractId, request.status);
  }

  /**
   * POST /api/contracts/:id/deploy
   * Mark contract as deployed
   */
  @Post(':id/deploy')
  async markDeployed(
    @Param('id') contractId: string,
    @Body()
    request: {
      address: string;
      network: string;
      txHash: string;
    },
  ): Promise<any> {
    this.logger.log(`🚀 Marking deployed: ${contractId} on ${request.network}`);
    return this.storageService.markDeployed(contractId, request);
  }

  /**
   * GET /api/contracts/user/:userId/stats
   * Get deployment statistics
   */
  @Get('user/:userId/stats')
  async getStats(@Param('userId') userId: string): Promise<any> {
    this.logger.log(`📊 Getting stats for user: ${userId}`);
    return this.storageService.getDeploymentStats(userId);
  }

  /**
   * DELETE /api/contracts/:id
   * Delete contract
   */
  @Post(':id/delete')
  async deleteContract(@Param('id') contractId: string): Promise<any> {
    this.logger.log(`🗑️ Deleting contract: ${contractId}`);
    await this.storageService.deleteContract(contractId);
    return { success: true, message: 'Contract deleted' };
  }
}
