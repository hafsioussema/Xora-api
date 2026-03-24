// ═══════════════════════════════════════════════════════════════════════════════
// PromptChain — Chain Detector Service
// Automatically detects source blockchain & language from smart contract code
// ═══════════════════════════════════════════════════════════════════════════════

import { Injectable, Logger } from '@nestjs/common';
import {
  BlockchainEcosystem,
  SmartContractLanguage,
  ChainDetectionResult,
  ChainIndicator,
  CHAIN_REGISTRY,
} from '../interfaces/migration.interface';

@Injectable()
export class ChainDetectorService {
  private readonly logger = new Logger(ChainDetectorService.name);

  // ── Main detection entry point ──
  detectChain(sourceCode: string): ChainDetectionResult {
    this.logger.log('🔍 Analyzing source code to detect blockchain...');
    const indicators = this.collectIndicators(sourceCode);
    const scores = this.calculateChainScores(indicators);
    const sorted = Object.entries(scores).sort(([, a], [, b]) => b - a);
    const [topChain, topScore] = sorted[0] || ['ethereum', 0];
    const detectedChain = topChain as BlockchainEcosystem;
    const detectedLanguage = CHAIN_REGISTRY[detectedChain]?.language || 'solidity';
    const confidence = Math.min(100, Math.round(topScore * 100));

    const contractType = this.detectContractType(sourceCode, detectedLanguage);
    const features = this.extractFeatures(sourceCode, detectedLanguage);
    const imports = this.extractImports(sourceCode);
    const complexity = this.assessComplexity(sourceCode);

    this.logger.log(`✅ Detected: ${detectedChain} (${detectedLanguage}) — ${confidence}% confidence`);

    return {
      detectedChain,
      detectedLanguage,
      confidence,
      indicators,
      contractType,
      features,
      imports,
      complexity,
    };
  }

  // ── Indicator Collection ──
  private collectIndicators(code: string): ChainIndicator[] {
    const indicators: ChainIndicator[] = [];
    const lines = code.split('\n');

    // ─── Solidity / EVM chains ───
    if (/pragma\s+solidity/i.test(code)) {
      indicators.push({ type: 'pragma', value: 'pragma solidity', chain: 'ethereum', weight: 0.6 });
    }

    // Hedera-specific
    if (/HederaTokenService|IHederaTokenService|HTS\b|hedera/i.test(code)) {
      indicators.push({ type: 'import', value: 'Hedera Token Service', chain: 'hedera', weight: 0.95 });
    }
    if (/0x167|precompile|HederaResponseCodes/i.test(code)) {
      indicators.push({ type: 'pattern', value: 'HTS Precompile address', chain: 'hedera', weight: 0.9 });
    }
    if (/createFungibleToken|createNonFungibleToken|associateToken|transferToken/i.test(code)) {
      indicators.push({ type: 'keyword', value: 'HTS functions', chain: 'hedera', weight: 0.85 });
    }

    // Polygon-specific
    if (/FxBaseChildTunnel|FxBaseRootTunnel|ChildChainManager|RootChainManager|polygon/i.test(code)) {
      indicators.push({ type: 'import', value: 'Polygon FxPortal/Bridge', chain: 'polygon', weight: 0.9 });
    }

    // BSC-specific
    if (/BEP20|IBEP20|pancake|bsc/i.test(code)) {
      indicators.push({ type: 'keyword', value: 'BEP-20/BSC patterns', chain: 'bsc', weight: 0.85 });
    }

    // Avalanche-specific
    if (/IWarpMessenger|Teleporter|subnet|avalanche/i.test(code)) {
      indicators.push({ type: 'keyword', value: 'Avalanche Warp/Teleporter', chain: 'avalanche', weight: 0.9 });
    }

    // TRON-specific
    if (/trc20|tronbox|tron\b/i.test(code)) {
      indicators.push({ type: 'keyword', value: 'TRC/TRON patterns', chain: 'tron', weight: 0.85 });
    }

    // ─── Rust / Solana ───
    if (/use\s+anchor_lang|use\s+solana_program|#\[program\]|declare_id!/i.test(code)) {
      indicators.push({ type: 'import', value: 'Solana/Anchor imports', chain: 'solana', weight: 0.95 });
    }
    if (/AccountInfo|ProgramAccount|Signer.*<'info>|#\[account/i.test(code)) {
      indicators.push({ type: 'pattern', value: 'Solana account model', chain: 'solana', weight: 0.9 });
    }
    if (/invoke_signed|CpiContext|system_program|token::transfer/i.test(code)) {
      indicators.push({ type: 'keyword', value: 'Solana CPI patterns', chain: 'solana', weight: 0.85 });
    }

    // ─── Rust / NEAR ───
    if (/use\s+near_sdk|#\[near_bindgen\]|#\[near\(/i.test(code)) {
      indicators.push({ type: 'import', value: 'NEAR SDK', chain: 'near', weight: 0.95 });
    }
    if (/Promise::new|env::predecessor_account_id|AccountId/i.test(code)) {
      indicators.push({ type: 'pattern', value: 'NEAR patterns', chain: 'near', weight: 0.85 });
    }

    // ─── Rust / CosmWasm ───
    if (/use\s+cosmwasm_std|#\[entry_point\]|InstantiateMsg|ExecuteMsg|QueryMsg/i.test(code)) {
      indicators.push({ type: 'import', value: 'CosmWasm SDK', chain: 'cosmos', weight: 0.95 });
    }
    if (/Deps|DepsMut|MessageInfo|Response|SubMsg|CosmosMsg/i.test(code)) {
      indicators.push({ type: 'pattern', value: 'CosmWasm types', chain: 'cosmos', weight: 0.85 });
    }

    // ─── Move / Aptos ───
    if (/module\s+\w+::\w+/i.test(code) && /use\s+(aptos_framework|aptos_std|aptos_token)/i.test(code)) {
      indicators.push({ type: 'import', value: 'Aptos Move framework', chain: 'aptos', weight: 0.95 });
    }
    if (/move_to|borrow_global|exists<|acquires\b/i.test(code)) {
      indicators.push({ type: 'keyword', value: 'Move resource operations', chain: 'aptos', weight: 0.7 });
    }

    // ─── Move / Sui ───
    if (/use\s+sui::|module\s+\w+::\w+.*{/i.test(code) && /sui::object|sui::transfer|sui::tx_context/i.test(code)) {
      indicators.push({ type: 'import', value: 'Sui Move framework', chain: 'sui', weight: 0.95 });
    }
    if (/has\s+(key|store|copy|drop)/i.test(code) && /object::new|transfer::(public_)?transfer/i.test(code)) {
      indicators.push({ type: 'pattern', value: 'Sui object model', chain: 'sui', weight: 0.85 });
    }

    // ─── Cairo / StarkNet ───
    if (/#\[starknet::contract\]|#\[starknet::interface\]|use\s+starknet/i.test(code)) {
      indicators.push({ type: 'annotation', value: 'StarkNet contract macro', chain: 'starknet', weight: 0.95 });
    }
    if (/felt252|ContractAddress|StorageAccess|#\[storage\]|#\[external\(v0\)\]|#\[abi\(embed_v0\)\]/i.test(code)) {
      indicators.push({ type: 'keyword', value: 'Cairo types', chain: 'starknet', weight: 0.85 });
    }

    // ─── TEAL / Algorand ───
    if (/^#pragma\s+version\s+\d+/m.test(code) || /txn\s+ApplicationID|app_global_get|app_local_get/i.test(code)) {
      indicators.push({ type: 'pragma', value: 'TEAL version pragma', chain: 'algorand', weight: 0.95 });
    }
    if (/itxn_begin|itxn_field|itxn_submit|btoi|itob|byte\s+"[^"]+"/i.test(code)) {
      indicators.push({ type: 'keyword', value: 'TEAL opcodes', chain: 'algorand', weight: 0.85 });
    }
    // PyTeal
    if (/from\s+pyteal|Seq\(|App\.globalGet|InnerTxnBuilder/i.test(code)) {
      indicators.push({ type: 'import', value: 'PyTeal framework', chain: 'algorand', weight: 0.95 });
    }

    // ─── ink! / Polkadot ───
    if (/#\[ink::contract\]|#\[ink\(message\)\]|use\s+ink/i.test(code)) {
      indicators.push({ type: 'annotation', value: 'ink! macros', chain: 'polkadot', weight: 0.95 });
    }
    if (/ink::env|Balance|AccountId.*ink/i.test(code)) {
      indicators.push({ type: 'keyword', value: 'ink! types', chain: 'polkadot', weight: 0.85 });
    }

    // ─── FunC / TON ───
    if (/recv_internal|cell\s|slice\s|builder\s|send_raw_message|load_uint|store_uint/i.test(code)) {
      indicators.push({ type: 'keyword', value: 'FunC/TON primitives', chain: 'ton', weight: 0.9 });
    }
    if (/\(\)\s*(impure|inline|method_id)/i.test(code)) {
      indicators.push({ type: 'syntax', value: 'FunC function specifiers', chain: 'ton', weight: 0.85 });
    }

    // ─── Plutus / Cardano ───
    if (/import\s+PlutusTx|mkValidator|ScriptContext|import\s+Ledger/i.test(code)) {
      indicators.push({ type: 'import', value: 'Plutus imports', chain: 'cardano', weight: 0.95 });
    }
    if (/Datum|Redeemer|TxInfo|valuePaidTo|scriptCurrencySymbol/i.test(code)) {
      indicators.push({ type: 'keyword', value: 'Cardano/Plutus types', chain: 'cardano', weight: 0.85 });
    }

    // Generic Solidity defaults (lower weight)
    if (/pragma\s+solidity/i.test(code) && indicators.filter((i) => i.chain !== 'ethereum').length === 0) {
      indicators.push({ type: 'pragma', value: 'Generic Solidity', chain: 'ethereum', weight: 0.5 });
    }

    // OpenZeppelin → EVM chain
    if (/@openzeppelin/i.test(code)) {
      indicators.push({ type: 'library', value: 'OpenZeppelin', chain: 'ethereum', weight: 0.4 });
    }

    // Vyper detection
    if (/^#\s*@version|@external|@internal|@view|@pure|event\s+\w+:|HashMap\[/m.test(code) && !/pragma solidity/i.test(code)) {
      // Treat vyper as ethereum ecosystem with vyper language
      indicators.push({ type: 'syntax', value: 'Vyper syntax', chain: 'ethereum', weight: 0.9 });
    }

    return indicators;
  }

  // ── Score calculation ──
  private calculateChainScores(indicators: ChainIndicator[]): Record<string, number> {
    const scores: Record<string, number> = {};
    for (const ind of indicators) {
      if (!scores[ind.chain]) scores[ind.chain] = 0;
      scores[ind.chain] += ind.weight;
    }
    // Normalize
    const max = Math.max(...Object.values(scores), 0.01);
    for (const chain of Object.keys(scores)) {
      scores[chain] /= max;
    }
    return scores;
  }

  // ── Contract type detection ──
  private detectContractType(code: string, language: SmartContractLanguage): string {
    const lower = code.toLowerCase();

    // Token patterns
    if (/erc20|bep20|trc20|fungible.*token|totalSupply.*balanceOf|transfer.*approve/i.test(code)) return 'Fungible Token';
    if (/erc721|nft|nonFungible|tokenUri|ownerOf|safeMint/i.test(code)) return 'NFT Collection';
    if (/erc1155|multiToken|balanceOfBatch/i.test(code)) return 'Multi-Token';

    // DeFi patterns
    if (/swap|liquidity|amm|uniswap|pancake|dex|addLiquidity|removeLiquidity/i.test(code)) return 'DEX / AMM';
    if (/stake|staking|unstake|reward.*claim|delegat/i.test(code)) return 'Staking Contract';
    if (/lend|borrow|collateral|liquidat|interest.*rate/i.test(code)) return 'Lending Protocol';
    if (/vault|strategy|yield|harvest|compound/i.test(code)) return 'Yield Vault';

    // Governance patterns
    if (/proposal|vote|quorum|governance|delegate|ballot/i.test(code)) return 'Governance';
    if (/timelock|delay|schedule.*execute/i.test(code)) return 'Timelock Controller';

    // Marketplace
    if (/marketplace|listing|offer|auction|bid|royalt/i.test(code)) return 'Marketplace';
    if (/lottery|random|winner|draw|ticket/i.test(code)) return 'Lottery / Randomness';

    // Bridge / Cross-chain
    if (/bridge|relay|cross.*chain|lockup|wrapped/i.test(code)) return 'Bridge Contract';

    // Multi-signature
    if (/multisig|multi.*sig|threshold|confirm.*transaction/i.test(code)) return 'Multi-Signature Wallet';

    // Access control
    if (/access.*control|role|admin|owner.*only/i.test(code)) return 'Access Control';

    // Generic
    if (/proxy|upgradeable|implementation/i.test(code)) return 'Upgradeable Proxy';
    if (/payment.*splitter|escrow|vesting/i.test(code)) return 'Payment / Vesting';

    return 'General Smart Contract';
  }

  // ── Feature extraction ──
  private extractFeatures(code: string, language: SmartContractLanguage): string[] {
    const features: string[] = [];

    switch (language) {
      case 'solidity':
      case 'vyper':
        if (/mapping\s*\(/i.test(code)) features.push('mappings');
        if (/event\s+\w+/i.test(code)) features.push('events');
        if (/modifier\s+\w+/i.test(code)) features.push('modifiers');
        if (/receive\s*\(\s*\)\s*external\s+payable/i.test(code)) features.push('receive ETH');
        if (/onlyOwner|Ownable/i.test(code)) features.push('ownership');
        if (/ReentrancyGuard|nonReentrant/i.test(code)) features.push('reentrancy guard');
        if (/Pausable|whenNotPaused/i.test(code)) features.push('pausable');
        if (/ERC20|IERC20/i.test(code)) features.push('ERC-20');
        if (/ERC721|IERC721/i.test(code)) features.push('ERC-721');
        if (/ERC1155|IERC1155/i.test(code)) features.push('ERC-1155');
        if (/AccessControl|hasRole/i.test(code)) features.push('role-based access');
        if (/upgradeable|proxy|implementation/i.test(code)) features.push('upgradeability');
        if (/assembly\s*{/i.test(code)) features.push('inline assembly');
        // Hedera HTS-specific
        if (/HederaTokenService|IHederaTokenService/i.test(code)) features.push('HTS token service');
        if (/createFungibleToken/i.test(code)) features.push('HTS fungible token');
        if (/createNonFungibleToken|mintToken/i.test(code)) features.push('HTS NFT');
        if (/associateToken/i.test(code)) features.push('HTS token association');
        if (/transferToken|transferNFT/i.test(code)) features.push('HTS token transfer');
        if (/HederaResponseCodes/i.test(code)) features.push('HTS response codes');
        if (/TokenKey|KeyValue/i.test(code)) features.push('HTS token keys');
        if (/Expiry/i.test(code)) features.push('HTS token expiry');
        if (/external\s+payable/i.test(code)) features.push('payable functions');
        if (/require\s*\(/i.test(code)) features.push('require checks');
        break;

      case 'rust':
        if (/pub\s+fn/i.test(code)) features.push('public functions');
        if (/impl\s+\w+/i.test(code)) features.push('trait implementations');
        if (/enum\s+\w+/i.test(code)) features.push('enums');
        if (/struct\s+\w+/i.test(code)) features.push('structs');
        if (/Result</i.test(code)) features.push('error handling');
        break;

      case 'move':
        if (/struct\s+\w+\s+has/i.test(code)) features.push('resource structs');
        if (/public\s+fun|public\s+entry\s+fun/i.test(code)) features.push('public functions');
        if (/acquires\b/i.test(code)) features.push('resource acquisition');
        if (/assert!/i.test(code)) features.push('assertions');
        break;

      case 'cairo':
        if (/#\[storage\]/i.test(code)) features.push('contract storage');
        if (/#\[event\]/i.test(code)) features.push('events');
        if (/#\[abi\(embed_v0\)\]/i.test(code)) features.push('embedded ABI');
        if (/felt252/i.test(code)) features.push('felt arithmetic');
        break;

      default:
        break;
    }

    return features;
  }

  // ── Import extraction ──
  private extractImports(code: string): string[] {
    const imports: string[] = [];
    const lines = code.split('\n');

    for (const line of lines) {
      const trimmed = line.trim();
      // Solidity
      if (/^import\s+/.test(trimmed)) imports.push(trimmed);
      // Rust
      if (/^use\s+/.test(trimmed)) imports.push(trimmed);
      // Move
      if (/^use\s+/.test(trimmed)) imports.push(trimmed);
      // Cairo
      if (/^use\s+/.test(trimmed)) imports.push(trimmed);
      // Python (PyTeal)
      if (/^from\s+\w+\s+import|^import\s+\w+/.test(trimmed)) imports.push(trimmed);
    }

    return [...new Set(imports)];
  }

  // ── Complexity assessment ──
  private assessComplexity(code: string): 'simple' | 'moderate' | 'complex' | 'advanced' {
    const lines = code.split('\n').filter((l) => l.trim() && !l.trim().startsWith('//') && !l.trim().startsWith('*')).length;
    const functions = (code.match(/function\s+\w+|pub\s+(entry\s+)?fn\s+\w+|#\[ink\(message\)\]|@external/gi) || []).length;
    const inheritances = (code.match(/is\s+\w+/gi) || []).length;
    const modifiers = (code.match(/modifier\s+\w+/gi) || []).length;

    const score = lines * 0.1 + functions * 5 + inheritances * 3 + modifiers * 2;

    if (score < 20) return 'simple';
    if (score < 60) return 'moderate';
    if (score < 120) return 'complex';
    return 'advanced';
  }
}
