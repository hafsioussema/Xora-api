// ═══════════════════════════════════════════════════════════════════════════════
// PromptChain — Cross-Chain Smart Contract Migration Engine
// Interfaces & Types for blockchain-to-blockchain contract translation
// ═══════════════════════════════════════════════════════════════════════════════

export type BlockchainEcosystem =
  | 'ethereum'
  | 'hedera'
  | 'solana'
  | 'aptos'
  | 'sui'
  | 'starknet'
  | 'algorand'
  | 'polygon'
  | 'bsc'
  | 'avalanche'
  | 'tron'
  | 'near'
  | 'cosmos'
  | 'polkadot'
  | 'cardano'
  | 'ton';

export type SmartContractLanguage =
  | 'solidity'
  | 'vyper'
  | 'rust'
  | 'move'
  | 'cairo'
  | 'teal'
  | 'clarity'
  | 'ink'
  | 'func'
  | 'plutus'
  | 'ligo';

export interface ChainInfo {
  ecosystem: BlockchainEcosystem;
  language: SmartContractLanguage;
  displayName: string;
  icon: string; // emoji
  color: string;
  vmType: 'EVM' | 'SVM' | 'MoveVM' | 'CairoVM' | 'AVM' | 'WASM' | 'TVM' | 'EUTXO' | 'CosmWasm';
  tokenStandards: Record<string, string>; // e.g. { 'ERC20': 'SPL Token', 'ERC721': 'Metaplex NFT' }
  features: string[];
}

// ── Detection Result ──
export interface ChainDetectionResult {
  detectedChain: BlockchainEcosystem;
  detectedLanguage: SmartContractLanguage;
  confidence: number; // 0-100
  indicators: ChainIndicator[];
  contractType: string; // e.g. 'ERC20 Token', 'NFT Collection', 'DEX', 'Governance'
  features: string[];
  imports: string[];
  complexity: 'simple' | 'moderate' | 'complex' | 'advanced';
}

export interface ChainIndicator {
  type: 'pragma' | 'import' | 'syntax' | 'pattern' | 'library' | 'keyword' | 'annotation';
  value: string;
  chain: BlockchainEcosystem;
  weight: number; // 0-1
}

// ── Compatibility Analysis ──
export interface CompatibilityReport {
  sourceChain: ChainInfo;
  targetChain: ChainInfo;
  overallScore: number; // 0-100
  feasibility: 'seamless' | 'straightforward' | 'moderate' | 'complex' | 'experimental';
  estimatedEffort: string; // e.g. 'Low', 'Medium', 'High'
  featureMapping: FeatureMapping[];
  breakingChanges: BreakingChange[];
  warnings: MigrationWarning[];
  recommendations: string[];
}

export interface FeatureMapping {
  sourceFeature: string;
  targetEquivalent: string | null;
  status: 'direct' | 'adapted' | 'workaround' | 'unsupported';
  notes: string;
}

export interface BreakingChange {
  feature: string;
  reason: string;
  severity: 'critical' | 'high' | 'medium' | 'low';
  suggestedFix: string;
}

export interface MigrationWarning {
  category: 'security' | 'gas' | 'functionality' | 'compatibility' | 'performance';
  message: string;
  severity: 'high' | 'medium' | 'low';
}

// ── Migration Request / Response ──
export interface MigrationRequest {
  sourceCode: string;
  sourceChain?: BlockchainEcosystem; // auto-detected if not provided
  targetChain: BlockchainEcosystem;
  preserveComments?: boolean; // keep original comments as context
  optimizeForTarget?: boolean; // apply target-chain best practices
  includeTests?: boolean;
  customInstructions?: string;
}

export interface MigrationResponse {
  success: boolean;
  migrationId: string;
  sourceAnalysis: ChainDetectionResult;
  targetChain: ChainInfo;
  compatibility: CompatibilityReport;
  migratedCode: string;
  /** Echo of the input contract — used by UIs (e.g. Omni-Chain → Migration Hub handoff) */
  originalSourceCode?: string;
  testCode?: string;
  migrationNotes: MigrationNote[];
  codeMapping: CodeMapping[];
  stats: MigrationStats;
  timestamp: string;
}

export interface MigrationNote {
  type: 'info' | 'warning' | 'change' | 'manual-review';
  section: string;
  message: string;
  lineRange?: { start: number; end: number };
}

export interface CodeMapping {
  sourceSection: string;
  targetSection: string;
  sourceLines: { start: number; end: number };
  targetLines: { start: number; end: number };
  transformation: string;
}

export interface MigrationStats {
  sourceLinesOfCode: number;
  targetLinesOfCode: number;
  featuresPreserved: number;
  featuresAdapted: number;
  featuresUnsupported: number;
  migrationTime: number; // ms
  aiIterations: number;
  confidenceScore: number; // 0-100
}

// ── Post-Migration Deployment ──
export interface MigrationDeploymentInfo {
  canDeployDirectly: boolean;
  deploymentNetwork?: string; // e.g. 'ethereum-sepolia', 'hedera-testnet'
  reason: string;
  instructions: string[];
  availableTestnets: { id: string; name: string; ecosystem: string }[];
  requiredTools?: string[]; // CLI tools needed for non-EVM deployment
  documentationUrl?: string;
}

export interface MigrationDeployRequest {
  migrationId?: string;
  migratedCode: string;
  targetChain: BlockchainEcosystem;
  abi?: string; // pre-compiled ABI (for EVM chains)
  bytecode?: string; // pre-compiled bytecode (for EVM chains)
  network?: string; // specific testnet to deploy to
  privateKey?: string; // optional user key
  constructorArgs?: any[];
}

export interface MigrationDeployResponse {
  success: boolean;
  deployed: boolean;
  targetChain: BlockchainEcosystem;
  deploymentInfo: MigrationDeploymentInfo;
  // Present only if deployed === true
  contractAddress?: string;
  transactionHash?: string;
  explorerUrl?: string;
  network?: string;
  // Present only if deployed === false (non-EVM or no compilation)
  compilationRequired?: boolean;
  deploymentGuide?: string;
  error?: string;
}

// ── Chain Registry ──
export const CHAIN_REGISTRY: Record<BlockchainEcosystem, ChainInfo> = {
  ethereum: {
    ecosystem: 'ethereum',
    language: 'solidity',
    displayName: 'Ethereum',
    icon: '⟠',
    color: '#627EEA',
    vmType: 'EVM',
    tokenStandards: { ERC20: 'ERC-20', ERC721: 'ERC-721', ERC1155: 'ERC-1155' },
    features: ['payable', 'modifiers', 'inheritance', 'events', 'require/revert', 'mapping', 'struct', 'enum', 'library', 'interface', 'abstract'],
  },
  hedera: {
    ecosystem: 'hedera',
    language: 'solidity',
    displayName: 'Hedera',
    icon: 'ℏ',
    color: '#00ECBD',
    vmType: 'EVM',
    tokenStandards: { ERC20: 'HTS Fungible', ERC721: 'HTS NFT', ERC1155: 'HTS Multi' },
    features: ['HTS precompile', 'HCS topics', 'scheduled transactions', 'auto-renew', 'memo', 'custom fees', 'token association'],
  },
  solana: {
    ecosystem: 'solana',
    language: 'rust',
    displayName: 'Solana',
    icon: '◎',
    color: '#9945FF',
    vmType: 'SVM',
    tokenStandards: { ERC20: 'SPL Token', ERC721: 'Metaplex NFT', ERC1155: 'Token-2022 + Metaplex' },
    features: ['accounts model', 'PDAs', 'CPIs', 'rent-exemption', 'borsh serialization', 'instruction data', 'sysvars'],
  },
  aptos: {
    ecosystem: 'aptos',
    language: 'move',
    displayName: 'Aptos',
    icon: '🅰',
    color: '#2DD8A3',
    vmType: 'MoveVM',
    tokenStandards: { ERC20: 'Aptos Coin', ERC721: 'Aptos Token v2', ERC1155: 'Token Objects' },
    features: ['resources', 'abilities', 'modules', 'scripts', 'generics', 'formal verification', 'object model'],
  },
  sui: {
    ecosystem: 'sui',
    language: 'move',
    displayName: 'Sui',
    icon: '🌊',
    color: '#6FBCF0',
    vmType: 'MoveVM',
    tokenStandards: { ERC20: 'Coin<T>', ERC721: 'NFT Object', ERC1155: 'Collection' },
    features: ['object-centric', 'shared objects', 'owned objects', 'dynamic fields', 'transfer policies', 'kiosk', 'clock'],
  },
  starknet: {
    ecosystem: 'starknet',
    language: 'cairo',
    displayName: 'StarkNet',
    icon: '⬡',
    color: '#FF4F00',
    vmType: 'CairoVM',
    tokenStandards: { ERC20: 'ERC-20 Cairo', ERC721: 'ERC-721 Cairo', ERC1155: 'ERC-1155 Cairo' },
    features: ['felt252', 'storage', 'contract interface', 'components', 'events', 'L1-L2 messaging', 'account abstraction'],
  },
  algorand: {
    ecosystem: 'algorand',
    language: 'teal',
    displayName: 'Algorand',
    icon: 'Ⱥ',
    color: '#000000',
    vmType: 'AVM',
    tokenStandards: { ERC20: 'ASA Fungible', ERC721: 'ASA NFT (ARC-3)', ERC1155: 'ASA Multi' },
    features: ['stateless contracts', 'stateful contracts', 'inner transactions', 'box storage', 'ABI routing', 'opcode budget'],
  },
  polygon: {
    ecosystem: 'polygon',
    language: 'solidity',
    displayName: 'Polygon',
    icon: '⬡',
    color: '#8247E5',
    vmType: 'EVM',
    tokenStandards: { ERC20: 'ERC-20', ERC721: 'ERC-721', ERC1155: 'ERC-1155' },
    features: ['payable', 'modifiers', 'inheritance', 'events', 'ChildChain bridge', 'FxPortal', 'meta-transactions'],
  },
  bsc: {
    ecosystem: 'bsc',
    language: 'solidity',
    displayName: 'BNB Chain',
    icon: '🔶',
    color: '#F0B90B',
    vmType: 'EVM',
    tokenStandards: { ERC20: 'BEP-20', ERC721: 'BEP-721', ERC1155: 'BEP-1155' },
    features: ['payable', 'modifiers', 'inheritance', 'events', 'BEP standards', 'validator staking'],
  },
  avalanche: {
    ecosystem: 'avalanche',
    language: 'solidity',
    displayName: 'Avalanche',
    icon: '🔺',
    color: '#E84142',
    vmType: 'EVM',
    tokenStandards: { ERC20: 'ERC-20', ERC721: 'ERC-721', ERC1155: 'ERC-1155' },
    features: ['payable', 'modifiers', 'inheritance', 'events', 'subnets', 'Warp messaging', 'teleporter'],
  },
  tron: {
    ecosystem: 'tron',
    language: 'solidity',
    displayName: 'TRON',
    icon: '⚡',
    color: '#FF0013',
    vmType: 'EVM',
    tokenStandards: { ERC20: 'TRC-20', ERC721: 'TRC-721', ERC1155: 'TRC-1155' },
    features: ['energy/bandwidth', 'TRC standards', 'multisig', 'shielded transactions'],
  },
  near: {
    ecosystem: 'near',
    language: 'rust',
    displayName: 'NEAR Protocol',
    icon: 'Ⓝ',
    color: '#00C08B',
    vmType: 'WASM',
    tokenStandards: { ERC20: 'NEP-141', ERC721: 'NEP-171', ERC1155: 'NEP-245' },
    features: ['named accounts', 'cross-contract calls', 'storage staking', 'access keys', 'promises', 'borsh'],
  },
  cosmos: {
    ecosystem: 'cosmos',
    language: 'rust',
    displayName: 'Cosmos (CosmWasm)',
    icon: '⚛',
    color: '#2E3148',
    vmType: 'CosmWasm',
    tokenStandards: { ERC20: 'CW-20', ERC721: 'CW-721', ERC1155: 'CW-1155' },
    features: ['instantiate/execute/query', 'IBC', 'bank module', 'staking', 'governance', 'submessages'],
  },
  polkadot: {
    ecosystem: 'polkadot',
    language: 'ink',
    displayName: 'Polkadot (ink!)',
    icon: '●',
    color: '#E6007A',
    vmType: 'WASM',
    tokenStandards: { ERC20: 'PSP-22', ERC721: 'PSP-34', ERC1155: 'PSP-37' },
    features: ['ink! macros', 'substrate integration', 'cross-chain via XCM', 'upgradeable', 'chain extensions'],
  },
  cardano: {
    ecosystem: 'cardano',
    language: 'plutus',
    displayName: 'Cardano',
    icon: '₳',
    color: '#0033AD',
    vmType: 'EUTXO',
    tokenStandards: { ERC20: 'Native Token', ERC721: 'NFT (CIP-25)', ERC1155: 'Multi-asset' },
    features: ['EUTXO model', 'datum/redeemer', 'validators', 'minting policies', 'Plutus scripts', 'reference inputs'],
  },
  ton: {
    ecosystem: 'ton',
    language: 'func',
    displayName: 'TON',
    icon: '💎',
    color: '#0098EA',
    vmType: 'TVM',
    tokenStandards: { ERC20: 'Jetton', ERC721: 'NFT Item', ERC1155: 'SBT Collection' },
    features: ['actor model', 'internal messages', 'masterchain/workchains', 'TL-B', 'cells/slices', 'gas model'],
  },
};

// Convenience helpers
export function getChainInfo(chain: BlockchainEcosystem): ChainInfo {
  return CHAIN_REGISTRY[chain];
}

export function isEVMCompatible(chain: BlockchainEcosystem): boolean {
  return CHAIN_REGISTRY[chain].vmType === 'EVM';
}

export function getSupportedChains(): ChainInfo[] {
  return Object.values(CHAIN_REGISTRY);
}

export function getChainsByLanguage(language: SmartContractLanguage): ChainInfo[] {
  return Object.values(CHAIN_REGISTRY).filter((c) => c.language === language);
}
