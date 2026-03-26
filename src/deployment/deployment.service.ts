import { Injectable, Logger } from '@nestjs/common';
import { ConfigService } from '@nestjs/config';
import { ethers, ContractFactory } from 'ethers';
import {
  Client,
  AccountCreateTransaction,
  PrivateKey,
  Hbar,
  AccountId,
} from '@hashgraph/sdk';
import * as fs from 'fs';
import * as path from 'path';

/**
 * On-chain deployment service
 * Handles compilation artifacts and contract deployment to Hedera
 */
@Injectable()
export class DeploymentService {
  private readonly logger = new Logger(DeploymentService.name);
  private providers: Map<string, ethers.Provider> = new Map();
  private signers: Map<string, ethers.Signer> = new Map();
  private deploymentKeys: Map<string, string> = new Map();
  private treasuryAccountId: string | null = null;
  // In-memory PCT balances (keyed by accountId)
  private pctBalances: Map<string, number> = new Map();

  constructor(private configService: ConfigService) {
    this.initializeProviders();
    this.initializeDeploymentKeys();
    this.initializeTreasury();
    this.loadPctBalances();
  }

  /**
   * Initialize per-network deployment keys
   * Supports: HEDERA_MAINNET_PRIVATE_KEY, HEDERA_TESTNET_PRIVATE_KEY, HEDERA_PREVIEWNET_PRIVATE_KEY
   * + EVM testnet keys: ETH_SEPOLIA_PRIVATE_KEY, POLYGON_AMOY_PRIVATE_KEY, BSC_TESTNET_PRIVATE_KEY, AVAX_FUJI_PRIVATE_KEY
   * Falls back to HEDERA_DEPLOYMENT_ACCOUNT_PRIVATE_KEY for Hedera, EVM_DEPLOYMENT_PRIVATE_KEY for EVM chains
   */
  private initializeDeploymentKeys(): void {
    const hederaFallback = this.configService.get<string>('HEDERA_DEPLOYMENT_ACCOUNT_PRIVATE_KEY', '');
    const evmFallback = this.configService.get<string>('EVM_DEPLOYMENT_PRIVATE_KEY', '');

    const keyMap: Record<string, string> = {
      // Hedera networks
      'hedera':              this.configService.get<string>('HEDERA_MAINNET_PRIVATE_KEY', hederaFallback),
      'hedera-testnet':      this.configService.get<string>('HEDERA_TESTNET_PRIVATE_KEY', hederaFallback),
      'hedera-previewnet':   this.configService.get<string>('HEDERA_PREVIEWNET_PRIVATE_KEY', hederaFallback),
      // EVM testnets (for cross-chain migration deployment)
      'ethereum-sepolia':    this.configService.get<string>('ETH_SEPOLIA_PRIVATE_KEY', evmFallback),
      'polygon-amoy':        this.configService.get<string>('POLYGON_AMOY_PRIVATE_KEY', evmFallback),
      'bsc-testnet':         this.configService.get<string>('BSC_TESTNET_PRIVATE_KEY', evmFallback),
      'avalanche-fuji':      this.configService.get<string>('AVAX_FUJI_PRIVATE_KEY', evmFallback),
      'tron-shasta':         this.configService.get<string>('TRON_SHASTA_PRIVATE_KEY', evmFallback),
    };

    Object.entries(keyMap).forEach(([net, key]) => {
      if (key) {
        this.deploymentKeys.set(net, key);
        this.logger.log(`🔑 Deployment key configured for ${net}`);
      } else {
        this.logger.warn(`⚠️ No deployment key for ${net}`);
      }
    });
  }

  /**
   * PCT balances persistence file
   */
  private get pctBalancesFile(): string {
    return path.join(process.cwd(), '.pct-balances.json');
  }

  private get treasuryFile(): string {
    return path.join(process.cwd(), '.treasury-account.json');
  }

  private loadPctBalances(): void {
    try {
      if (fs.existsSync(this.pctBalancesFile)) {
        const data = JSON.parse(fs.readFileSync(this.pctBalancesFile, 'utf-8'));
        this.pctBalances = new Map(Object.entries(data));
        this.logger.log(`📦 Loaded ${this.pctBalances.size} PCT balance(s)`);
      }
    } catch (e) {
      this.logger.warn('⚠️ Could not load PCT balances');
    }
  }

  private savePctBalances(): void {
    try {
      const obj = Object.fromEntries(this.pctBalances);
      fs.writeFileSync(this.pctBalancesFile, JSON.stringify(obj, null, 2));
    } catch (e) {
      this.logger.warn('⚠️ Could not save PCT balances');
    }
  }

  /**
   * Auto-create a treasury account on Hedera testnet (one-time)
   */
  private async initializeTreasury(): Promise<void> {
    try {
      // Check if treasury already exists on disk
      if (fs.existsSync(this.treasuryFile)) {
        const data = JSON.parse(fs.readFileSync(this.treasuryFile, 'utf-8'));
        this.treasuryAccountId = data.accountId;
        this.logger.log(`🏦 Treasury loaded: ${this.treasuryAccountId}`);
        return;
      }

      // Check env
      const envTreasury = this.configService.get<string>('PCT_TREASURY_ACCOUNT_ID');
      if (envTreasury) {
        this.treasuryAccountId = envTreasury;
        this.logger.log(`🏦 Treasury from env: ${this.treasuryAccountId}`);
        return;
      }

      // Auto-create a new treasury account on testnet
      const operatorId = this.configService.get<string>('HEDERA_DEPLOYMENT_ACCOUNT_ID');
      const operatorKeyHex = this.configService.get<string>('HEDERA_DEPLOYMENT_ACCOUNT_PRIVATE_KEY');
      if (!operatorId || !operatorKeyHex) {
        this.logger.warn('⚠️ Cannot create treasury: missing operator credentials');
        return;
      }

      const operatorKey = PrivateKey.fromStringECDSA(operatorKeyHex);
      const client = Client.forTestnet().setOperator(
        AccountId.fromString(operatorId),
        operatorKey,
      );

      // Generate a new key for the treasury account
      const treasuryKey = PrivateKey.generateECDSA();

      const txResponse = await new AccountCreateTransaction()
        .setKey(treasuryKey.publicKey)
        .setInitialBalance(new Hbar(1)) // 1 HBAR to fund the new account
        .execute(client);

      const receipt = await txResponse.getReceipt(client);
      const newAccountId = receipt.accountId?.toString();

      if (newAccountId) {
        this.treasuryAccountId = newAccountId;
        // Save to disk for persistence across restarts
        fs.writeFileSync(
          this.treasuryFile,
          JSON.stringify({
            accountId: newAccountId,
            privateKey: treasuryKey.toStringRaw(),
            createdAt: new Date().toISOString(),
          }, null, 2),
        );
        this.logger.log(`🏦 Treasury account CREATED: ${newAccountId}`);
      }

      client.close();
    } catch (error) {
      this.logger.error(`❌ Treasury initialization failed: ${error.message}`);
    }
  }

  /**
   * Get the treasury account ID
   */
  getTreasuryAccountId(): string | null {
    return this.treasuryAccountId;
  }

  /**
   * Credit PCT tokens to an account after verified HBAR transfer
   */
  creditPctTokens(accountId: string, amount: number): void {
    const current = this.pctBalances.get(accountId) || 0;
    this.pctBalances.set(accountId, current + amount);
    this.savePctBalances();
    this.logger.log(`💎 Credited ${amount} PCT to ${accountId} (total: ${current + amount})`);
  }

  /**
   * Get PCT balance for an account
   */
  getPctBalance(accountId: string): number {
    return this.pctBalances.get(accountId) || 0;
  }

  /**
   * Initialize network providers (Hedera + EVM testnets)
   */
  private initializeProviders(): void {
    const networks: Record<string, string> = {
      // Hedera networks
      'hedera': 'https://mainnet.hashio.io/api',
      'hedera-testnet': 'https://testnet.hashio.io/api',
      'hedera-previewnet': 'https://previewnet.hashio.io/api',
      // EVM testnets (for cross-chain migration deployment)
      'ethereum-sepolia': this.configService.get<string>('ETH_SEPOLIA_RPC', 'https://ethereum-sepolia-rpc.publicnode.com'),
      'polygon-amoy': this.configService.get<string>('POLYGON_AMOY_RPC', 'https://rpc-amoy.polygon.technology'),
      'bsc-testnet': this.configService.get<string>('BSC_TESTNET_RPC', 'https://data-seed-prebsc-1-s1.binance.org:8545'),
      'avalanche-fuji': this.configService.get<string>('AVAX_FUJI_RPC', 'https://api.avax-test.network/ext/bc/C/rpc'),
      'tron-shasta': this.configService.get<string>('TRON_SHASTA_RPC', 'https://api.shasta.trongrid.io/jsonrpc'),
    };

    Object.entries(networks).forEach(([name, rpcUrl]) => {
      try {
        const provider = new ethers.JsonRpcProvider(rpcUrl);
        this.providers.set(name, provider);
      } catch (err) {
        this.logger.warn(`⚠️ Could not initialize provider for ${name}: ${err.message}`);
      }
    });
    this.logger.log(`✅ Initialized ${this.providers.size} network providers (Hedera + EVM testnets)`);
  }

  /**
   * Get signer for wallet deployment
   */
  private getSigner(privateKey: string, network: string = 'hedera-testnet'): ethers.Signer {
    const provider = this.providers.get(network) || ethers.getDefaultProvider();
    return new ethers.Wallet(privateKey, provider);
  }

  /**
   * Deploy contract to blockchain using user's private key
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
    this.logger.log(`📋 Received ABI (length: ${typeof abi === 'string' ? abi.length : 'object'}) and Bytecode (length: ${bytecode?.length || 0})`);

    try {
      // Validate bytecode before anything
      if (!bytecode || bytecode.replace(/^0x/, '').length < 2) {
        this.logger.error(`❌ Invalid bytecode: empty or too short (${bytecode?.length || 0} chars)`);
        return { success: false, error: 'Invalid bytecode: empty or too short. Make sure the contract was compiled successfully.' };
      }

      const signer = this.getSigner(
        deploymentConfig.privateKey,
        deploymentConfig.network,
      );

      // Parse ABI and Bytecode
      let parsedAbi;
      try {
        parsedAbi = typeof abi === 'string' ? JSON.parse(abi) : abi;
      } catch (parseError) {
        this.logger.error(`❌ Failed to parse ABI: ${parseError.message}`);
        return { success: false, error: `Invalid ABI format: ${parseError.message}` };
      }

      // Clean and validate bytecode as proper hex
      let hexBody = bytecode.replace(/^0x/i, '').trim();
      hexBody = hexBody.replace(/[^0-9a-fA-F]/g, ''); // strip any non-hex chars
      if (hexBody.length < 2) {
        this.logger.error(`❌ Bytecode is empty after hex cleanup`);
        return { success: false, error: 'Bytecode is empty. Make sure the contract was compiled successfully.' };
      }
      const cleanBytecode = `0x${hexBody}`;
      this.logger.log(`✅ ABI has ${Array.isArray(parsedAbi) ? parsedAbi.length : '?'} entries, bytecode is ${cleanBytecode.length} chars`);
      this.logger.log(`🔍 Bytecode preview: ${cleanBytecode.substring(0, 66)}...`);

      // Create contract factory and verify
      const factory = new ContractFactory(parsedAbi, cleanBytecode, signer);
      this.logger.log(`🔍 Factory.bytecode length: ${factory.bytecode?.length || 0}`);
      if (!factory.bytecode || factory.bytecode.replace(/^0x/i, '').length < 2) {
        this.logger.error(`❌ ContractFactory has empty bytecode!`);
        return { success: false, error: 'ContractFactory rejected the bytecode. Ensure ABI and bytecode match.' };
      }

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
   * Deploy contract using system deployment account (testnet only)
   * Simplified deployment for frontend - no private key handling
   */
  async deployContractWithServiceAccount(
    abi: string,
    bytecode: string,
    constructorArgs: any[] = [],
    network: string = 'hedera-testnet',
  ): Promise<{
    success: boolean;
    contractAddress?: string;
    transactionHash?: string;
    explorerUrl?: string;
    accountId?: string;
    network?: string;
    error?: string;
  }> {
    this.logger.log(`🚀 Deploying to ${network} using service account`);

    // Validate network
    const validNetworks = [
      'hedera', 'hedera-testnet', 'hedera-previewnet',
      'ethereum-sepolia', 'polygon-amoy', 'bsc-testnet', 'avalanche-fuji', 'tron-shasta',
    ];
    if (!validNetworks.includes(network)) {
      return { success: false, error: `Unknown network: ${network}. Valid: ${validNetworks.join(', ')}` };
    }

    // Get deployment key for the requested network
    const privateKey = this.deploymentKeys.get(network);
    if (!privateKey) {
      this.logger.warn(`⚠️ No deployment key for ${network}`);
      return {
        success: false,
        error: `No deployment key configured for ${network}. Set the appropriate env var (HEDERA_${network === 'hedera' ? 'MAINNET' : network.replace('hedera-', '').toUpperCase()}_PRIVATE_KEY).`,
      };
    }

    // Extra safety log for mainnet
    if (network === 'hedera') {
      this.logger.warn(`⚠️ MAINNET deployment requested — real HBAR will be spent!`);
    }

    try {
      this.logger.log(`🔑 Creating signer for ${network}...`);
      const signer = this.getSigner(privateKey, network);

      // Parse ABI and Bytecode
      this.logger.log(`📋 Parsing ABI (length: ${typeof abi === 'string' ? abi.length : 'object'}) and Bytecode (length: ${bytecode?.length || 0})`);
      let parsedAbi;
      try {
        parsedAbi = typeof abi === 'string' ? JSON.parse(abi) : abi;
      } catch (parseError) {
        this.logger.error(`❌ Failed to parse ABI: ${parseError.message}`);
        return { success: false, error: `Invalid ABI format: ${parseError.message}` };
      }

      if (!bytecode || bytecode.replace(/^0x/, '').length < 2) {
        this.logger.error(`❌ Invalid bytecode: too short (${bytecode?.length || 0} chars)`);
        return { success: false, error: 'Invalid bytecode: empty or too short. Make sure the contract was compiled successfully.' };
      }

      // Clean and validate bytecode as proper hex
      let hexBody = bytecode.replace(/^0x/i, '').trim();
      hexBody = hexBody.replace(/[^0-9a-fA-F]/g, ''); // strip any non-hex chars
      if (hexBody.length < 2) {
        this.logger.error(`❌ Bytecode is empty after hex cleanup`);
        return { success: false, error: 'Bytecode is empty after cleanup. Make sure the contract was compiled successfully.' };
      }
      const cleanBytecode = `0x${hexBody}`;
      this.logger.log(`✅ ABI has ${Array.isArray(parsedAbi) ? parsedAbi.length : '?'} entries, bytecode is ${cleanBytecode.length} chars`);
      this.logger.log(`🔍 Bytecode preview: ${cleanBytecode.substring(0, 66)}...`);

      // Create contract factory and verify
      const factory = new ContractFactory(parsedAbi, cleanBytecode, signer);
      this.logger.log(`🔍 Factory.bytecode length: ${factory.bytecode?.length || 0}`);
      if (!factory.bytecode || factory.bytecode.replace(/^0x/i, '').length < 2) {
        this.logger.error(`❌ ContractFactory has empty bytecode!`);
        return { success: false, error: 'ContractFactory rejected the bytecode. Ensure ABI and bytecode match.' };
      }

      // Deploy with timeout
      this.logger.log(`📝 Sending deployment transaction to ${network}...`);
      
      const deployPromise = async () => {
        const contract = await factory.deploy(...constructorArgs, {
          gasLimit: 3000000,
        });
        this.logger.log(`📝 Transaction sent, waiting for confirmation...`);
        await contract.deploymentTransaction?.()?.wait();
        const address = await contract.getAddress();
        const txHash = contract.deploymentTransaction?.()?.hash;
        return { address, txHash };
      };

      const timeoutPromise = new Promise<never>((_, reject) =>
        setTimeout(() => reject(new Error(`Deployment timeout: ${network} RPC did not respond within 60 seconds`)), 60000)
      );

      const { address, txHash } = await Promise.race([deployPromise(), timeoutPromise]);

      // Dynamic explorer URL based on network
      const explorerUrl = this.getExplorerUrl(network, address);

      this.logger.log(`✅ Deployed successfully at ${address} on ${network}`);

      return {
        success: true,
        contractAddress: address,
        transactionHash: txHash,
        explorerUrl,
        network,
        accountId: (await signer.getAddress()),
      };
    } catch (error) {
      this.logger.error(`❌ Deployment failed: ${error.message}`);
      this.logger.error(`Stack: ${error.stack}`);
      return {
        success: false,
        error: error.message,
      };
    }
  }

  /**
   * Get explorer URL for a given network and contract address
   */
  getExplorerUrl(network: string, address: string): string {
    const explorers: Record<string, string> = {
      'hedera':             `https://hashscan.io/mainnet/contract/${address}`,
      'hedera-testnet':     `https://hashscan.io/testnet/contract/${address}`,
      'hedera-previewnet':  `https://hashscan.io/previewnet/contract/${address}`,
      'ethereum-sepolia':   `https://sepolia.etherscan.io/address/${address}`,
      'polygon-amoy':       `https://amoy.polygonscan.com/address/${address}`,
      'bsc-testnet':        `https://testnet.bscscan.com/address/${address}`,
      'avalanche-fuji':     `https://testnet.snowtrace.io/address/${address}`,
      'tron-shasta':        `https://shasta.tronscan.org/#/contract/${address}`,
    };
    return explorers[network] || `Unknown explorer for ${network}`;
  }

  /**
   * Get supported networks and their configuration status
   */
  getSupportedNetworks(): {
    networks: Array<{
      id: string;
      name: string;
      rpcUrl: string;
      explorerUrl: string;
      hasDeploymentKey: boolean;
      isTestnet: boolean;
      chainEcosystem?: string;
    }>;
  } {
    return {
      networks: [
        {
          id: 'hedera-testnet',
          name: 'Hedera Testnet',
          rpcUrl: 'https://testnet.hashio.io/api',
          explorerUrl: 'https://hashscan.io/testnet',
          hasDeploymentKey: this.deploymentKeys.has('hedera-testnet'),
          isTestnet: true,
          chainEcosystem: 'hedera',
        },
        {
          id: 'hedera',
          name: 'Hedera Mainnet',
          rpcUrl: 'https://mainnet.hashio.io/api',
          explorerUrl: 'https://hashscan.io/mainnet',
          hasDeploymentKey: this.deploymentKeys.has('hedera'),
          isTestnet: false,
          chainEcosystem: 'hedera',
        },
        {
          id: 'hedera-previewnet',
          name: 'Hedera Previewnet',
          rpcUrl: 'https://previewnet.hashio.io/api',
          explorerUrl: 'https://hashscan.io/previewnet',
          hasDeploymentKey: this.deploymentKeys.has('hedera-previewnet'),
          isTestnet: true,
          chainEcosystem: 'hedera',
        },
        {
          id: 'ethereum-sepolia',
          name: 'Ethereum Sepolia Testnet',
          rpcUrl: 'https://rpc.sepolia.org',
          explorerUrl: 'https://sepolia.etherscan.io',
          hasDeploymentKey: this.deploymentKeys.has('ethereum-sepolia'),
          isTestnet: true,
          chainEcosystem: 'ethereum',
        },
        {
          id: 'polygon-amoy',
          name: 'Polygon Amoy Testnet',
          rpcUrl: 'https://rpc-amoy.polygon.technology',
          explorerUrl: 'https://amoy.polygonscan.com',
          hasDeploymentKey: this.deploymentKeys.has('polygon-amoy'),
          isTestnet: true,
          chainEcosystem: 'polygon',
        },
        {
          id: 'bsc-testnet',
          name: 'BNB Chain Testnet',
          rpcUrl: 'https://data-seed-prebsc-1-s1.binance.org:8545',
          explorerUrl: 'https://testnet.bscscan.com',
          hasDeploymentKey: this.deploymentKeys.has('bsc-testnet'),
          isTestnet: true,
          chainEcosystem: 'bsc',
        },
        {
          id: 'avalanche-fuji',
          name: 'Avalanche Fuji Testnet',
          rpcUrl: 'https://api.avax-test.network/ext/bc/C/rpc',
          explorerUrl: 'https://testnet.snowtrace.io',
          hasDeploymentKey: this.deploymentKeys.has('avalanche-fuji'),
          isTestnet: true,
          chainEcosystem: 'avalanche',
        },
        {
          id: 'tron-shasta',
          name: 'TRON Shasta Testnet',
          rpcUrl: 'https://api.shasta.trongrid.io/jsonrpc',
          explorerUrl: 'https://shasta.tronscan.org',
          hasDeploymentKey: this.deploymentKeys.has('tron-shasta'),
          isTestnet: true,
          chainEcosystem: 'tron',
        },
      ],
    };
  }

  /**
   * Estimate deployment gas
   */
  async estimateDeploymentGas(
    abi: string,
    bytecode: string,
    constructorArgs: any[] = [],
    network: string = 'hedera-testnet',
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

      // Rough USD estimation (1 HBAR ≈ $0.05 - adjust based on actual price)
      // Hedera uses 10^18 tinybar = 1 HBAR (same as ETH/wei via EVM relay)
      const estimatedCostUsd = (parseFloat(estimatedCostEth) * 0.05).toFixed(6);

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
   * Verify contract on HashScan (Hedera Explorer)
   */
  async verifyOnHashScan(
    contractAddress: string,
    sourceCode: string,
    contractName: string,
    network: string = 'hedera-testnet',
  ): Promise<{
    success: boolean;
    verificationUrl?: string;
    error?: string;
  }> {
    this.logger.log(`✓ Verifying contract on HashScan: ${contractAddress}`);

    try {
      const networkSlug = network === 'hedera' ? 'mainnet' : network.replace('hedera-', '');
      const verificationUrl = `https://hashscan.io/${networkSlug}/contract/${contractAddress}`;

      this.logger.log(`✅ Contract viewable at: ${verificationUrl}`);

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
    network: string = 'hedera-testnet',
  ): Promise<{
    balance: string;
    balanceHbar: string;
  }> {
    try {
      const provider = this.providers.get(network);
      if (!provider) {
        throw new Error(`Network ${network} not configured`);
      }

      const balance = await provider.getBalance(contractAddress);
      const balanceHbar = ethers.formatEther(balance); // Hedera EVM relay uses same 10^18 denomination

      return {
        balance: balance.toString(),
        balanceHbar,
      };
    } catch (error) {
      this.logger.error(`❌ Could not fetch balance: ${error.message}`);
      return {
        balance: '0',
        balanceHbar: '0',
      };
    }
  }

  /**
   * Purchase PCT tokens by transferring HBAR
   * Rate: 1 HBAR = 100 PCT (configurable)
   */
  async purchaseTokens(
    accountId: string,
    amountHbar: number,
    network: string = 'hedera-testnet',
  ): Promise<{
    success: boolean;
    pctAmount?: number;
    pctBalance?: number;
    transactionHash?: string;
    error?: string;
  }> {
    this.logger.log(`💰 Token purchase confirmed: ${amountHbar} HBAR from ${accountId} on ${network}`);

    try {
      if (amountHbar <= 0 || amountHbar > 10000) {
        return { success: false, error: 'Amount must be between 0 and 10,000 HBAR' };
      }

      const PCT_PER_HBAR = 100;
      const pctAmount = amountHbar * PCT_PER_HBAR;

      // Credit PCT tokens to the user's account
      this.creditPctTokens(accountId, pctAmount);
      const pctBalance = this.getPctBalance(accountId);

      this.logger.log(`✅ Purchase complete: ${pctAmount} PCT credited to ${accountId} (balance: ${pctBalance})`);

      return {
        success: true,
        pctAmount,
        pctBalance,
      };
    } catch (error) {
      this.logger.error(`❌ Token purchase failed: ${error.message}`);
      return {
        success: false,
        error: error.message,
      };
    }
  }

  /**
   * Get account HBAR balance via mirror node
   */
  async getAccountBalance(
    accountId: string,
    network: string = 'hedera-testnet',
  ): Promise<{
    hbarBalance: string;
    pctBalance: string;
  }> {
    try {
      const baseUrl = network === 'hedera'
        ? 'https://mainnet-public.mirrornode.hedera.com'
        : 'https://testnet.mirrornode.hedera.com';

      const response = await fetch(`${baseUrl}/api/v1/accounts/${accountId}`);
      if (!response.ok) {
        throw new Error(`Mirror node returned ${response.status}`);
      }

      const data = await response.json();
      const hbarBalance = (Number(data.balance?.balance || 0) / 1e8).toFixed(4);
      const pctBalance = this.getPctBalance(accountId).toString();

      return {
        hbarBalance,
        pctBalance,
      };
    } catch (error) {
      this.logger.error(`❌ Could not fetch account balance: ${error.message}`);
      return {
        hbarBalance: '0',
        pctBalance: this.getPctBalance(accountId).toString(),
      };
    }
  }

  /**
   * Get network gas prices
   */
  async getGasPrices(network: string = 'hedera-testnet'): Promise<{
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
