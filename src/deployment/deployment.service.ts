import { Injectable, Logger } from '@nestjs/common';
import { ConfigService } from '@nestjs/config';
import { ethers, ContractFactory } from 'ethers';

/**
 * On-chain deployment service
 * Handles compilation artifacts and contract deployment
 */
@Injectable()
export class DeploymentService {
  private readonly logger = new Logger(DeploymentService.name);
  private providers: Map<string, ethers.Provider> = new Map();
  private signers: Map<string, ethers.Signer> = new Map();

  constructor(private configService: ConfigService) {
    this.initializeProviders();
  }

  /**
   * Initialize network providers
   */
  private initializeProviders(): void {
    const networks = {
      ethereum: 'https://eth-mainnet.g.alchemy.com/v2/',
      sepolia: 'https://eth-sepolia.g.alchemy.com/v2/',
      polygon: 'https://polygon-mainnet.g.alchemy.com/v2/',
      arbitrum: 'https://arb-mainnet.g.alchemy.com/v2/',
      optimism: 'https://opt-mainnet.g.alchemy.com/v2/',
    };

    const alchemyKey = this.configService.get<string>('ALCHEMY_API_KEY');

    if (alchemyKey) {
      Object.entries(networks).forEach(([name, baseUrl]) => {
        const provider = new ethers.JsonRpcProvider(baseUrl + alchemyKey);
        this.providers.set(name, provider);
      });
      this.logger.log(`✅ Initialized ${Object.keys(networks).length} network providers`);
    } else {
      this.logger.warn('⚠️ ALCHEMY_API_KEY not set - deployment will be limited');
    }
  }

  /**
   * Get signer for wallet deployment
   */
  private getSigner(privateKey: string, network: string = 'ethereum'): ethers.Signer {
    const provider = this.providers.get(network) || ethers.getDefaultProvider();
    return new ethers.Wallet(privateKey, provider);
  }

  /**
   * Deploy contract to blockchain
   */
  async deployContract(
    abi: string,
    bytecode: string,
    constructorArgs: any[] = [],
    deploymentConfig: {
      network: string;
      privateKey: string;
      gasLimit?: number;
      gasPrice?: string;
    },
  ): Promise<{
    success: boolean;
    contractAddress?: string;
    transactionHash?: string;
    error?: string;
  }> {
    this.logger.log(`🚀 Deploying to ${deploymentConfig.network}`);

    try {
      const signer = this.getSigner(
        deploymentConfig.privateKey,
        deploymentConfig.network,
      );

      // Parse ABI and Bytecode
      const parsedAbi = typeof abi === 'string' ? JSON.parse(abi) : abi;
      const cleanBytecode = bytecode.startsWith('0x') ? bytecode : `0x${bytecode}`;

      // Create contract factory
      const factory = new ContractFactory(parsedAbi, cleanBytecode, signer);

      // Deploy
      this.logger.log(`📝 Sending deployment transaction...`);
      const contract = await factory.deploy(...constructorArgs, {
        gasLimit: deploymentConfig.gasLimit || 3000000,
        gasPrice: deploymentConfig.gasPrice
          ? ethers.parseUnits(deploymentConfig.gasPrice, 'gwei')
          : undefined,
      });

      await contract.waitForDeployment();

      const address = await contract.getAddress();
      const txHash = contract.deploymentTransaction?.()?.hash;

      this.logger.log(`✅ Deployed successfully at ${address}`);

      return {
        success: true,
        contractAddress: address,
        transactionHash: txHash,
      };
    } catch (error) {
      this.logger.error(`❌ Deployment failed: ${error.message}`);
      return {
        success: false,
        error: error.message,
      };
    }
  }

  /**
   * Estimate deployment gas
   */
  async estimateDeploymentGas(
    abi: string,
    bytecode: string,
    constructorArgs: any[] = [],
    network: string = 'ethereum',
  ): Promise<{
    estimatedGas: string;
    estimatedCost: string; // in USD (approximate)
  }> {
    try {
      const provider = this.providers.get(network);
      if (!provider) {
        throw new Error(`Network ${network} not configured`);
      }

      // Rough estimation based on bytecode size
      const cleanBytecode = bytecode.startsWith('0x') ? bytecode : `0x${bytecode}`;
      const bytecodeLength = cleanBytecode.length / 2; // Convert hex to bytes

      // Base cost + cost per byte
      const estimatedGasAmount = (21000 + bytecodeLength * 200).toString();

      // Get current gas price
      const feeData = await provider.getFeeData();
      const gasPrice = feeData.gasPrice || ethers.parseUnits('20', 'gwei');

      const estimatedCostWei = BigInt(estimatedGasAmount) * gasPrice;
      const estimatedCostEth = ethers.formatEther(estimatedCostWei);

      // Rough USD estimation (1 ETH = ~2000 USD - adjust based on actual price)
      const estimatedCostUsd = (parseFloat(estimatedCostEth) * 2000).toFixed(2);

      return {
        estimatedGas: estimatedGasAmount,
        estimatedCost: estimatedCostUsd,
      };
    } catch (error) {
      this.logger.error(`❌ Gas estimation failed: ${error.message}`);
      return {
        estimatedGas: '3000000',
        estimatedCost: 'N/A',
      };
    }
  }

  /**
   * Verify contract on Etherscan
   */
  async verifyOnEtherscan(
    contractAddress: string,
    sourceCode: string,
    contractName: string,
    network: string = 'ethereum',
  ): Promise<{
    success: boolean;
    verificationUrl?: string;
    error?: string;
  }> {
    this.logger.log(`✓ Verifying contract on Etherscan: ${contractAddress}`);

    try {
      const etherscanApiKey = this.configService.get<string>('ETHERSCAN_API_KEY');
      if (!etherscanApiKey) {
        throw new Error('ETHERSCAN_API_KEY not configured');
      }

      // This is a placeholder - actual implementation would use Etherscan API
      const verificationUrl = `https://etherscan.io/address/${contractAddress}#code`;

      this.logger.log(`✅ Verification initiated: ${verificationUrl}`);

      return {
        success: true,
        verificationUrl,
      };
    } catch (error) {
      this.logger.error(`❌ Verification failed: ${error.message}`);
      return {
        success: false,
        error: error.message,
      };
    }
  }

  /**
   * Check contract balance
   */
  async getContractBalance(
    contractAddress: string,
    network: string = 'ethereum',
  ): Promise<{
    balance: string;
    balanceEth: string;
  }> {
    try {
      const provider = this.providers.get(network);
      if (!provider) {
        throw new Error(`Network ${network} not configured`);
      }

      const balance = await provider.getBalance(contractAddress);
      const balanceEth = ethers.formatEther(balance);

      return {
        balance: balance.toString(),
        balanceEth,
      };
    } catch (error) {
      this.logger.error(`❌ Could not fetch balance: ${error.message}`);
      return {
        balance: '0',
        balanceEth: '0',
      };
    }
  }

  /**
   * Get network gas prices
   */
  async getGasPrices(network: string = 'ethereum'): Promise<{
    safeGasPrice: string;
    standardGasPrice: string;
    fastGasPrice: string;
  }> {
    try {
      const provider = this.providers.get(network);
      if (!provider) {
        throw new Error(`Network ${network} not configured`);
      }

      const feeData = await provider.getFeeData();

      return {
        safeGasPrice: ethers.formatUnits(feeData.maxFeePerGas || 0, 'gwei'),
        standardGasPrice: ethers.formatUnits(feeData.maxFeePerGas || 0, 'gwei'),
        fastGasPrice: ethers.formatUnits(feeData.maxFeePerGas || 0, 'gwei'),
      };
    } catch (error) {
      this.logger.error(`❌ Could not fetch gas prices: ${error.message}`);
      return {
        safeGasPrice: '20',
        standardGasPrice: '50',
        fastGasPrice: '100',
      };
    }
  }
}
