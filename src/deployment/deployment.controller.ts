import { Controller, Post, Get, Body, Param, Logger, UseGuards } from '@nestjs/common';
import { DeploymentService } from './deployment.service';
import { JwtAuthGuard } from '../auth/guards/jwt-auth.guard';
import { ApiBearerAuth } from '@nestjs/swagger';

@Controller('deployment')
@UseGuards(JwtAuthGuard)
@ApiBearerAuth('JWT')
export class DeploymentController {
  private readonly logger = new Logger(DeploymentController.name);

  constructor(private deploymentService: DeploymentService) { }

  /**
   * POST /api/deployment/deploy
   * Deploy contract to blockchain
   */
  @Post('deploy')
  async deployContract(
    @Body()
    request: {
      abi: string;
      bytecode: string;
      constructorArgs?: any[];
      network: string;
      privateKey: string;
      gasLimit?: number;
      gasPrice?: string;
    },
  ): Promise<any> {
    this.logger.log(`🚀 Deployment request for ${request.network}`);

    return this.deploymentService.deployContract(
      request.abi,
      request.bytecode,
      request.constructorArgs || [],
      {
        network: request.network,
        privateKey: request.privateKey,
        gasLimit: request.gasLimit,
        gasPrice: request.gasPrice,
      },
    );
  }

  /**
   * POST /api/deployment/estimate-gas
   * Estimate deployment gas cost
   */
  @Post('estimate-gas')
  async estimateGas(
    @Body()
    request: {
      abi: string;
      bytecode: string;
      constructorArgs?: any[];
      network?: string;
    },
  ): Promise<any> {
    this.logger.log(`💰 Estimating gas cost`);

    return this.deploymentService.estimateDeploymentGas(
      request.abi,
      request.bytecode,
      request.constructorArgs || [],
      request.network || 'hedera-testnet',
    );
  }

  /**
   * GET /api/deployment/gas-prices/:network
   * Get current gas prices
   */
  @Get('gas-prices/:network')
  async getGasPrices(@Param('network') network: string = 'hedera-testnet'): Promise<any> {
    this.logger.log(`⛽ Getting gas prices for ${network}`);
    return this.deploymentService.getGasPrices(network);
  }

  /**
   * GET /api/deployment/balance/:address/:network
   * Get contract balance
   */
  @Get('balance/:address/:network')
  async getBalance(
    @Param('address') address: string,
    @Param('network') network: string = 'hedera-testnet',
  ): Promise<any> {
    this.logger.log(`💵 Getting balance for ${address}`);
    return this.deploymentService.getContractBalance(address, network);
  }

  /**
   * POST /api/deployment/verify
   * Verify contract on HashScan (Hedera Explorer)
   */
  @Post('verify')
  async verifyContract(
    @Body()
    request: {
      contractAddress: string;
      sourceCode: string;
      contractName: string;
      network?: string;
    },
  ): Promise<any> {
    this.logger.log(`✓ Verifying contract on HashScan: ${request.contractAddress}`);

    return this.deploymentService.verifyOnHashScan(
      request.contractAddress,
      request.sourceCode,
      request.contractName,
      request.network || 'hedera-testnet',
    );
  }
}
