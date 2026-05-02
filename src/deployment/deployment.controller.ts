import { Controller, Post, Get, Body, Param, Logger, UseGuards } from '@nestjs/common';
import { DeploymentService } from './deployment.service';
import { JwtAuthGuard } from '../auth/guards/jwt-auth.guard';
import { ApiBearerAuth } from '@nestjs/swagger';

@Controller('deployment')
export class DeploymentController {
  private readonly logger = new Logger(DeploymentController.name);

  constructor(private deploymentService: DeploymentService) { }

  /**
   * POST /api/deployment/deploy
   * Deploy contract to blockchain (PUBLIC - No auth required for testnet)
   * 
   * If privateKey is provided, uses user's key; otherwise uses service account (testnet only)
   */
  @Post('deploy')
  async deployContract(
    @Body()
    request: {
      abi: string;
      bytecode: string;
      constructorArgs?: any[];
      network: string;
      privateKey?: string;
      accountId?: string; // For HashPack - not used for direct deployment, just logged
      gasLimit?: number;
      gasPrice?: string;
    },
  ): Promise<any> {
    this.logger.log(`🚀 Deployment request for ${request.network}`);

    // Early validation — reject requests with missing/empty bytecode or ABI
    if (!request.bytecode || request.bytecode.replace(/^0x/, '').trim().length < 2) {
      this.logger.error(`❌ Deployment rejected: bytecode is empty or missing`);
      return {
        success: false,
        error: 'Bytecode is required for deployment. Make sure the contract was compiled successfully before deploying.',
      };
    }
    if (!request.abi) {
      this.logger.error(`❌ Deployment rejected: ABI is missing`);
      return {
        success: false,
        error: 'ABI is required for deployment.',
      };
    }

    // If private key provided, use user key; otherwise use service account
    if (request.privateKey) {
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
    } else {
      // Use service account for testnet
      this.logger.log(`Using service account for deployment. AccountId: ${request.accountId}`);
      return this.deploymentService.deployContractWithServiceAccount(
        request.abi,
        request.bytecode,
        request.constructorArgs || [],
        request.network,
      );
    }
  }

  /**
   * POST /api/deployment/estimate-gas
   * Estimate deployment gas cost (PROTECTED)
   */
  @Post('estimate-gas')
  @UseGuards(JwtAuthGuard)
  @ApiBearerAuth('JWT')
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
   * Get current gas prices (PROTECTED)
   */
  @Get('gas-prices/:network')
  @UseGuards(JwtAuthGuard)
  @ApiBearerAuth('JWT')
  async getGasPrices(@Param('network') network: string = 'hedera-testnet'): Promise<any> {
    this.logger.log(`⛽ Getting gas prices for ${network}`);
    return this.deploymentService.getGasPrices(network);
  }

  /**
   * GET /api/deployment/networks
   * Get supported networks and their availability (PUBLIC)
   */
  @Get('networks')
  async getSupportedNetworks(): Promise<any> {
    return this.deploymentService.getSupportedNetworks();
  }

  /**
   * GET /api/deployment/balance/:address/:network
   * Get contract balance (PROTECTED)
   */
  @Get('balance/:address/:network')
  @UseGuards(JwtAuthGuard)
  @ApiBearerAuth('JWT')
  async getBalance(
    @Param('address') address: string,
    @Param('network') network: string = 'hedera-testnet',
  ): Promise<any> {
    this.logger.log(`💵 Getting balance for ${address}`);
    return this.deploymentService.getContractBalance(address, network);
  }

  /**
   * GET /api/deployment/treasury
   * Get treasury account ID for token purchases (PUBLIC)
   */
  @Get('treasury')
  async getTreasuryAccount(): Promise<any> {
    const treasuryId = this.deploymentService.getTreasuryAccountId();
    // Convert Hedera account ID (0.0.X) to EVM "long-zero" address for WalletConnect
    let treasuryEvmAddress: string | null = null;
    if (treasuryId) {
      const parts = treasuryId.split('.');
      const accountNum = parseInt(parts[parts.length - 1], 10);
      treasuryEvmAddress = '0x' + accountNum.toString(16).padStart(40, '0');
    }
    return { treasuryAccountId: treasuryId, treasuryEvmAddress };
  }

  /**
   * GET /api/deployment/pctt-balance/:accountId
   * Get PCTT token balance for an account from Hedera testnet mirror node (PUBLIC)
   */
  @Get('pctt-balance/:accountId')
  async getPcttBalance(@Param('accountId') accountId: string): Promise<any> {
    const balance = await this.deploymentService.getPcttBalance(accountId);
    return { accountId, pcttBalance: balance };
  }

  /**
   * POST /api/deployment/purchase-tokens
   * Confirm token purchase after HBAR transfer (PUBLIC - HBAR transfer is proof of payment)
   */
  @Post('purchase-tokens')
  async purchaseTokens(
    @Body()
    request: {
      accountId: string;
      amountHbar: number;
      network?: string;
    },
  ): Promise<any> {
    this.logger.log(`💰 Token purchase request: ${request.amountHbar} HBAR from ${request.accountId}`);
    return this.deploymentService.purchaseTokens(
      request.accountId,
      request.amountHbar,
      request.network || 'hedera-testnet',
    );
  }

  /**
   * POST /api/deployment/deduct-coins
   * Deduct PCTT tokens after contract generation (PUBLIC - accountId is proof of ownership)
   */
  @Post('deduct-coins')
  async deductCoins(
    @Body()
    request: {
      accountId: string;
      amount: number;
      reason?: string;
    },
  ): Promise<any> {
    this.logger.log(`💸 Deduct request: ${request.amount} PCTT from ${request.accountId} (${request.reason || 'contract-generation'})`);
    const result = await this.deploymentService.deductPctTokens(request.accountId, request.amount);
    return {
      ...result,
      accountId: request.accountId,
      amountDeducted: result.success ? request.amount : 0,
      pcttBalance: result.newBalance,
    };
  }

  /**
   * GET /api/deployment/account-balance/:accountId/:network
  * Get account HBAR & PCTT balance (PROTECTED)
   */
  @Get('account-balance/:accountId/:network')
  @UseGuards(JwtAuthGuard)
  @ApiBearerAuth('JWT')
  async getAccountBalance(
    @Param('accountId') accountId: string,
    @Param('network') network: string = 'hedera-testnet',
  ): Promise<any> {
    this.logger.log(`💵 Getting account balance for ${accountId}`);
    return this.deploymentService.getAccountBalance(accountId, network);
  }

  /**
   * POST /api/deployment/verify
   * Verify contract on HashScan (PROTECTED)
   */
  @Post('verify')
  @UseGuards(JwtAuthGuard)
  @ApiBearerAuth('JWT')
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
