// ═══════════════════════════════════════════════════════════════════════════════
// PromptChain — Cross-Chain Smart Contract Migration Service
// AI-powered translation engine for blockchain-to-blockchain contract migration
// ═══════════════════════════════════════════════════════════════════════════════

import { Injectable, Logger } from '@nestjs/common';
import { ConfigService } from '@nestjs/config';
import { GoogleGenerativeAI } from '@google/generative-ai';
import axios from 'axios';
import {
  BlockchainEcosystem,
  MigrationRequest,
  MigrationResponse,
  MigrationNote,
  CodeMapping,
  MigrationStats,
  CompatibilityReport,
  FeatureMapping,
  BreakingChange,
  MigrationWarning,
  ChainInfo,
  ChainDetectionResult,
  MigrationDeploymentInfo,
  MigrationDeployRequest,
  MigrationDeployResponse,
  CHAIN_REGISTRY,
  isEVMCompatible,
} from '../interfaces/migration.interface';
import { ChainDetectorService } from './chain-detector.service';
import { DeploymentService } from '../../deployment/deployment.service';
import { HardhatCompilerService } from '../../codegen/services/hardhat-compiler.service';

@Injectable()
export class ChainMigrationService {
  private genAI: GoogleGenerativeAI;
  private ollamaUrl: string;
  private ollamaModel: string;
  private aiProvider: 'gemini' | 'ollama' | 'mock';
  private readonly logger = new Logger(ChainMigrationService.name);

  constructor(
    private configService: ConfigService,
    private chainDetector: ChainDetectorService,
    private deploymentService: DeploymentService,
    private hardhatCompiler: HardhatCompilerService,
  ) {
    this.aiProvider = this.configService.get<string>('AI_PROVIDER', 'ollama') as any;
    this.ollamaUrl = this.configService.get<string>('OLLAMA_API_URL', 'http://localhost:11434');
    this.ollamaModel = this.configService.get<string>('OLLAMA_MODEL', 'llama2');

    if (this.aiProvider === 'gemini') {
      const apiKey = this.configService.get<string>('GEMINI_API_KEY');
      if (apiKey) {
        this.genAI = new GoogleGenerativeAI(apiKey);
      } else {
        this.logger.warn('GEMINI_API_KEY not set, falling back to Ollama');
        this.aiProvider = 'ollama';
      }
    }

    this.logger.log(`🌐 ChainMigration initialized with AI provider: ${this.aiProvider}`);
  }

  // ══════════════════════════════════════════════════════════════════════════
  // MAIN MIGRATION PIPELINE
  // ══════════════════════════════════════════════════════════════════════════

  async migrateContract(request: MigrationRequest): Promise<MigrationResponse> {
    const startTime = Date.now();
    const migrationId = `mig_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`;

    this.logger.log(`🚀 Starting migration ${migrationId}...`);

    // Step 1: Detect source chain
    const sourceAnalysis = this.chainDetector.detectChain(request.sourceCode);
    if (request.sourceChain) {
      sourceAnalysis.detectedChain = request.sourceChain;
      sourceAnalysis.detectedLanguage = CHAIN_REGISTRY[request.sourceChain].language;
    }

    const sourceChain = CHAIN_REGISTRY[sourceAnalysis.detectedChain];
    const targetChain = CHAIN_REGISTRY[request.targetChain];

    this.logger.log(`📊 Source: ${sourceChain.displayName} (${sourceChain.language}) → Target: ${targetChain.displayName} (${targetChain.language})`);

    // Step 2: Analyze compatibility
    const compatibility = this.analyzeCompatibility(sourceAnalysis, targetChain);

    // Step 3: AI-powered code translation
    let migratedCode: string;
    let testCode: string | undefined;
    let aiIterations = 1;

    try {
      migratedCode = await this.translateCode(
        request.sourceCode,
        sourceChain,
        targetChain,
        sourceAnalysis,
        compatibility,
        request.customInstructions,
        request.preserveComments,
        request.optimizeForTarget,
      );
      aiIterations = 1;

      // Attempt a self-review pass for quality
      const reviewResult = await this.selfReviewAndFix(migratedCode, sourceChain, targetChain, request.sourceCode);
      if (reviewResult.improved) {
        migratedCode = reviewResult.code;
        aiIterations = 2;
      }

      // Generate tests if requested
      if (request.includeTests) {
        testCode = await this.generateMigrationTests(migratedCode, targetChain, sourceAnalysis.contractType);
      }
    } catch (error) {
      this.logger.error(`❌ Migration failed: ${error.message}`);
      throw new Error(`Migration failed: ${error.message}`);
    }

    // Step 4: Build code mappings & notes
    const migrationNotes = this.generateMigrationNotes(sourceChain, targetChain, compatibility);
    const codeMapping = this.generateCodeMapping(request.sourceCode, migratedCode, sourceChain, targetChain);

    const stats: MigrationStats = {
      sourceLinesOfCode: request.sourceCode.split('\n').filter((l) => l.trim()).length,
      targetLinesOfCode: migratedCode.split('\n').filter((l) => l.trim()).length,
      featuresPreserved: compatibility.featureMapping.filter((f) => f.status === 'direct').length,
      featuresAdapted: compatibility.featureMapping.filter((f) => f.status === 'adapted' || f.status === 'workaround').length,
      featuresUnsupported: compatibility.featureMapping.filter((f) => f.status === 'unsupported').length,
      migrationTime: Date.now() - startTime,
      aiIterations,
      confidenceScore: this.calculateConfidence(compatibility, sourceAnalysis),
    };

    this.logger.log(`✅ Migration ${migrationId} complete in ${stats.migrationTime}ms — confidence: ${stats.confidenceScore}%`);

    return {
      success: true,
      migrationId,
      sourceAnalysis,
      targetChain,
      compatibility,
      migratedCode,
      originalSourceCode: request.sourceCode,
      testCode,
      migrationNotes,
      codeMapping,
      stats,
      timestamp: new Date().toISOString(),
    };
  }

  // ══════════════════════════════════════════════════════════════════════════
  // COMPATIBILITY ANALYSIS
  // ══════════════════════════════════════════════════════════════════════════

  analyzeCompatibility(source: ChainDetectionResult, target: ChainInfo): CompatibilityReport {
    const sourceChain = CHAIN_REGISTRY[source.detectedChain];
    const featureMapping = this.mapFeatures(source, sourceChain, target);
    const breakingChanges = this.detectBreakingChanges(source, sourceChain, target);
    const warnings = this.generateWarnings(sourceChain, target);

    const directCount = featureMapping.filter((f) => f.status === 'direct').length;
    const adaptedCount = featureMapping.filter((f) => f.status === 'adapted' || f.status === 'workaround').length;
    const unsupportedCount = featureMapping.filter((f) => f.status === 'unsupported').length;
    const total = Math.max(featureMapping.length, 1);

    const overallScore = Math.round(((directCount * 1.0 + adaptedCount * 0.6) / total) * 100);

    let feasibility: CompatibilityReport['feasibility'];
    if (overallScore >= 90) feasibility = 'seamless';
    else if (overallScore >= 70) feasibility = 'straightforward';
    else if (overallScore >= 50) feasibility = 'moderate';
    else if (overallScore >= 30) feasibility = 'complex';
    else feasibility = 'experimental';

    const estimatedEffort =
      feasibility === 'seamless' ? 'Minimal — mostly automated' :
      feasibility === 'straightforward' ? 'Low — minor manual adjustments' :
      feasibility === 'moderate' ? 'Medium — some manual adaptation needed' :
      feasibility === 'complex' ? 'High — significant rewrite required' :
      'Very High — experimental, manual review essential';

    const recommendations = this.generateRecommendations(sourceChain, target, breakingChanges);

    return {
      sourceChain,
      targetChain: target,
      overallScore,
      feasibility,
      estimatedEffort,
      featureMapping,
      breakingChanges,
      warnings,
      recommendations,
    };
  }

  // ══════════════════════════════════════════════════════════════════════════
  // AI CODE TRANSLATION
  // ══════════════════════════════════════════════════════════════════════════

  private async translateCode(
    sourceCode: string,
    sourceChain: ChainInfo,
    targetChain: ChainInfo,
    sourceAnalysis: ChainDetectionResult,
    compatibility: CompatibilityReport,
    customInstructions?: string,
    preserveComments?: boolean,
    optimizeForTarget?: boolean,
  ): Promise<string> {
    let systemPrompt = this.buildTranslationSystemPrompt(sourceChain, targetChain, sourceAnalysis, compatibility);
    if (customInstructions) {
      systemPrompt += `\n\nCRITICAL USER REQUIREMENT: The user has specified: "${customInstructions}". You MUST integrate this into your output code.`;
    }
    const userPrompt = this.buildTranslationUserPrompt(
      sourceCode, sourceChain, targetChain, sourceAnalysis,
      compatibility, customInstructions, preserveComments, optimizeForTarget,
    );

    let result: string;

    if (this.aiProvider === 'gemini') {
      result = await this.translateWithGemini(systemPrompt, userPrompt);
    } else if (this.aiProvider === 'ollama') {
      result = await this.translateWithOllama(systemPrompt, userPrompt);
    } else {
      result = this.mockTranslation(sourceCode, sourceChain, targetChain);
    }

    let cleaned = this.cleanGeneratedCode(result, targetChain.language);

    // Post-processing: strip comments when preserveComments is false
    if (preserveComments === false) {
      cleaned = this.stripComments(cleaned, targetChain.language);
    }

    return cleaned;
  }

  private buildTranslationSystemPrompt(
    source: ChainInfo,
    target: ChainInfo,
    analysis: ChainDetectionResult,
    compatibility: CompatibilityReport,
  ): string {
    const featureMapStr = compatibility.featureMapping
      .map((f) => `  - ${f.sourceFeature} → ${f.targetEquivalent || 'N/A'} [${f.status}] ${f.notes}`)
      .join('\n');

    const breakingStr = compatibility.breakingChanges
      .map((b) => `  ⚠ ${b.feature}: ${b.reason} → Fix: ${b.suggestedFix}`)
      .join('\n');

    return `You are an expert blockchain developer and smart contract migration specialist.
You have deep expertise in ALL blockchain ecosystems and their smart contract languages.

YOUR TASK: Translate a smart contract from ${source.displayName} (${source.language}) to ${target.displayName} (${target.language}).

SOURCE CHAIN:
- Ecosystem: ${source.displayName} (${source.ecosystem})
- Language: ${source.language}
- VM Type: ${source.vmType}
- Token Standards: ${JSON.stringify(source.tokenStandards)}

TARGET CHAIN:
- Ecosystem: ${target.displayName} (${target.ecosystem})
- Language: ${target.language}
- VM Type: ${target.vmType}
- Token Standards: ${JSON.stringify(target.tokenStandards)}

DETECTED CONTRACT TYPE: ${analysis.contractType}
DETECTED FEATURES: ${analysis.features.join(', ')}

FEATURE MAPPING:
${featureMapStr}

BREAKING CHANGES TO ADDRESS:
${breakingStr || '  None detected'}

RULES:
1. Produce COMPLETE, COMPILABLE code for the ${target.displayName} ecosystem
2. Use idiomatic ${target.language} patterns and best practices
3. Map token standards correctly (e.g., ERC-20 → ${target.tokenStandards['ERC20'] || 'equivalent'})
4. Preserve ALL business logic and functionality
5. Use the target chain's native libraries/frameworks:
${this.getTargetLibraryHints(target)}
6. Include proper imports/dependencies for ${target.language}
7. Add migration comments where significant changes were made
8. Handle chain-specific patterns:
${this.getChainSpecificPatterns(source, target)}
9. Output ONLY the code, no markdown fences, no explanations before/after
10. CRITICAL: Define exactly ONE constructor. Never duplicate constructors. Merge all initialization logic into a single constructor
11. CRITICAL: The output MUST compile without errors. Do NOT use "new mapping(...)" — mappings are auto-initialized in Solidity

CRITICAL: The output must be valid, deployable ${target.language} code for ${target.displayName}.`;
  }

  private getTargetLibraryHints(target: ChainInfo): string {
    const hints: Record<string, string> = {
      ethereum: '   - OpenZeppelin contracts (@openzeppelin/contracts)\n   - Hardhat/Foundry for compilation\n   - Solidity ^0.8.20',
      hedera: '   - OpenZeppelin contracts (@openzeppelin/contracts)\n   - Hedera supports standard EVM Solidity via JSON-RPC relay\n   - Use standard ERC-20/ERC-721 patterns (same as Ethereum)\n   - Do NOT use HTS precompiles or @hedera-hashgraph imports\n   - Solidity ^0.8.20',
      polygon: '   - OpenZeppelin contracts\n   - Polygon PoS bridge patterns\n   - Solidity ^0.8.20',
      bsc: '   - OpenZeppelin contracts\n   - BEP-20 standard\n   - Solidity ^0.8.20',
      avalanche: '   - OpenZeppelin contracts\n   - Avalanche Warp Messaging for cross-subnet\n   - Solidity ^0.8.20',
      tron: '   - TRC-20 standard (similar to ERC-20)\n   - TronBox compatible\n   - Solidity ^0.8.20',
      solana: '   - Anchor framework (anchor_lang)\n   - SPL Token program\n   - Metaplex for NFTs\n   - Account model with PDAs',
      near: '   - near-sdk-rs\n   - #[near_bindgen] macro\n   - Promise-based cross-contract calls\n   - JSON serialization',
      cosmos: '   - cosmwasm-std\n   - cw-storage-plus\n   - CW-20/CW-721 standards\n   - Entry points: instantiate, execute, query',
      aptos: '   - aptos_framework, aptos_std\n   - Resource-oriented design\n   - Move Prover for verification\n   - Coin<T> for tokens',
      sui: '   - sui::object, sui::transfer, sui::tx_context\n   - Object-centric model\n   - Shared vs owned objects\n   - Coin<T> with TreasuryCap',
      starknet: '   - starknet::ContractAddress\n   - #[starknet::contract] macro\n   - Component-based architecture\n   - felt252 arithmetic',
      algorand: '   - ARC-4 ABI\n   - Inner transactions for ASA ops\n   - Box storage for large data\n   - PyTeal or Beaker for Python developers',
      polkadot: '   - ink! macros\n   - openbrush for standards (PSP-22, PSP-34)\n   - Substrate chain extensions',
      cardano: '   - PlutusTx\n   - Ledger.Contexts for script context\n   - EUTXO model (datum + redeemer pattern)\n   - Minting policies for tokens',
      ton: '   - FunC standard library\n   - TL-B schemas\n   - Internal message handling\n   - Jetton standard for tokens',
    };
    return hints[target.ecosystem] || '   - Use standard libraries for this ecosystem';
  }

  private getChainSpecificPatterns(source: ChainInfo, target: ChainInfo): string {
    const patterns: string[] = [];

    // EVM → EVM (relatively simple)
    if (source.vmType === 'EVM' && target.vmType === 'EVM') {
      patterns.push('   - Mostly syntactically identical; adjust token standard names');
      patterns.push('   - Map chain-specific precompiles or bridge contracts');
      if (target.ecosystem === 'hedera') {
        patterns.push('   - Hedera supports standard EVM contracts via JSON-RPC relay (Hashio)');
        patterns.push('   - Use standard OpenZeppelin ERC-20/ERC-721 contracts (same as Ethereum)');
        patterns.push('   - Do NOT use HTS precompiles, @hedera-hashgraph imports, or HederaTokenService');
        patterns.push('   - Deploy with ethers.js to https://testnet.hashio.io/api');
      }
      if (source.ecosystem === 'hedera') {
        patterns.push('   - Convert HTS precompile calls to standard ERC-20/721 patterns');
        patterns.push('   - Remove token association requirements');
        patterns.push('   - Replace Hedera-specific response code checks with require()');
      }
    }

    // EVM → Non-EVM
    if (source.vmType === 'EVM' && target.vmType !== 'EVM') {
      patterns.push('   - Convert contract state (storage) to target model');
      patterns.push('   - msg.sender → target caller identification');
      patterns.push('   - mapping → target key-value store');
      patterns.push('   - events → target event/log system');
      patterns.push('   - require/revert → target error handling');

      if (target.vmType === 'SVM') {
        patterns.push('   - State variables → Account data structs');
        patterns.push('   - Contract methods → Instruction handlers');
        patterns.push('   - msg.sender → Signer account');
        patterns.push('   - Token transfers → SPL Token CPI calls');
      }
      if (target.vmType === 'MoveVM') {
        patterns.push('   - State variables → Resources (key/store abilities)');
        patterns.push('   - Contract → Module');
        patterns.push('   - Inheritance → Module composition');
        patterns.push('   - msg.sender → signer parameter');
      }
    }

    // Non-EVM → EVM
    if (source.vmType !== 'EVM' && target.vmType === 'EVM') {
      patterns.push('   - Account/resource model → Contract storage (mappings/arrays)');
      patterns.push('   - Flatten into single contract or interface hierarchy');
      patterns.push('   - Use OpenZeppelin for standard patterns');
    }

    return patterns.join('\n') || '   - Standard translation patterns apply';
  }

  private buildTranslationUserPrompt(
    sourceCode: string,
    source: ChainInfo,
    target: ChainInfo,
    analysis: ChainDetectionResult,
    compatibility: CompatibilityReport,
    customInstructions?: string,
    preserveComments?: boolean,
    optimizeForTarget?: boolean,
  ): string {
    let prompt = `Translate this ${source.displayName} (${source.language}) smart contract to ${target.displayName} (${target.language}):\n\n`;
    prompt += `\`\`\`${source.language}\n${sourceCode}\n\`\`\`\n\n`;

    if (preserveComments) {
      prompt += `IMPORTANT: Preserve original comments as "// [Migrated from ${source.displayName}] ..." annotations. Add migration context comments where significant changes were made.\n`;
    } else {
      prompt += `IMPORTANT: Do NOT include any comments in the output code. No inline comments, no block comments, no documentation comments, no annotations. Output ONLY pure code without any comment lines.\n`;
    }
    if (optimizeForTarget) {
      prompt += `IMPORTANT: Apply ${target.displayName}-specific optimizations and best practices. Use the most efficient patterns for this chain.\n`;
    } else {
      prompt += `Do a straightforward translation without chain-specific optimizations. Keep the code simple and direct.\n`;
    }
    if (customInstructions) {
      prompt += `\n⚠️ MANDATORY USER INSTRUCTIONS (YOU MUST FOLLOW THESE):\n${customInstructions}\n\nYou MUST apply the above instructions to the generated code. This overrides defaults — for example if the user says "Use SPL Token 2022 extensions" you MUST use anchor_spl::token_2022 and Token2022 imports instead of the basic token module.\n`;
    }

    prompt += `\nGenerate the complete, compilable ${target.language} code. Output ONLY the code.`;
    return prompt;
  }

  // ── AI Provider Methods ──

  private async translateWithGemini(systemPrompt: string, userPrompt: string): Promise<string> {
    const model = this.genAI.getGenerativeModel({
      model: 'gemini-2.5-flash-lite',
      generationConfig: {
        temperature: 0.1, topP: 0.95, topK: 40, maxOutputTokens: 16384,
      },
    });

    const maxRetries = 3;
    for (let attempt = 1; attempt <= maxRetries; attempt++) {
      try {
        const result = await model.generateContent([
          { text: systemPrompt },
          { text: userPrompt },
        ]);
        // gemini-2.5-pro returns thinking parts first — skip them
        const parts = result.response.candidates?.[0]?.content?.parts || [];
        const content = parts
          .filter((p: any) => !p.thought)
          .map((p: any) => p.text || '')
          .join('')
          .trim();
        if (!content) throw new Error('No response from Gemini');
        return content;
      } catch (error: any) {
        if (error?.status === 429 && attempt < maxRetries) {
          const delay = Math.pow(2, attempt) * 1000;
          this.logger.warn(`Rate limited, retrying in ${delay}ms (attempt ${attempt}/${maxRetries})`);
          await new Promise((r) => setTimeout(r, delay));
          continue;
        }
        throw error;
      }
    }
    throw new Error('Max retries exceeded for Gemini');
  }

  private async translateWithOllama(systemPrompt: string, userPrompt: string): Promise<string> {
    try {
      const response = await axios.post(
        `${this.ollamaUrl}/api/chat`,
        {
          model: this.ollamaModel,
          messages: [
            { role: 'system', content: systemPrompt },
            { role: 'user', content: userPrompt },
          ],
          stream: false,
          options: { temperature: 0.1, num_predict: 16384 },
        },
        { timeout: 120000 },
      );
      return response.data?.message?.content || '';
    } catch (error) {
      this.logger.warn(`Ollama failed, trying OpenAI fallback: ${error.message}`);
      return this.translateWithOpenAIFallback(systemPrompt, userPrompt);
    }
  }

  private async translateWithOpenAIFallback(systemPrompt: string, userPrompt: string): Promise<string> {
    const apiKey = this.configService.get<string>('OPENAI_API_KEY');
    if (!apiKey) throw new Error('No AI provider available for migration');

    const response = await axios.post(
      'https://api.openai.com/v1/chat/completions',
      {
        model: 'gpt-4o',
        messages: [
          { role: 'system', content: systemPrompt },
          { role: 'user', content: userPrompt },
        ],
        temperature: 0.1,
        max_tokens: 16384,
      },
      { headers: { Authorization: `Bearer ${apiKey}` }, timeout: 120000 },
    );
    return response.data.choices?.[0]?.message?.content || '';
  }

  // ── Self-Review Pass ──

  private async selfReviewAndFix(
    migratedCode: string,
    source: ChainInfo,
    target: ChainInfo,
    originalCode: string,
  ): Promise<{ improved: boolean; code: string }> {
    const reviewPrompt = `You are a ${target.displayName} smart contract expert.
Review this migrated code (translated from ${source.displayName} to ${target.displayName}).

MIGRATED CODE:
\`\`\`${target.language}
${migratedCode}
\`\`\`

ORIGINAL CODE (for reference):
\`\`\`${source.language}
${originalCode}
\`\`\`

CHECK FOR:
1. Missing functionality from the original
2. Syntax errors for ${target.language}
3. Wrong imports or libraries
4. Missing error handling
5. Incorrect token standard usage
6. Chain-specific anti-patterns

If the code is correct and complete, output it exactly as-is.
If improvements are needed, output the CORRECTED complete code.
Output ONLY the code, no explanations.`;

    try {
      let reviewed: string;
      if (this.aiProvider === 'gemini') {
        reviewed = await this.translateWithGemini('You are a code reviewer.', reviewPrompt);
      } else {
        reviewed = await this.translateWithOllama('You are a code reviewer.', reviewPrompt);
      }

      reviewed = this.cleanGeneratedCode(reviewed, target.language);
      const improved = reviewed.length > migratedCode.length * 0.7 && reviewed !== migratedCode;
      return { improved, code: improved ? reviewed : migratedCode };
    } catch (error) {
      this.logger.warn(`Self-review failed, using original migration: ${error.message}`);
      return { improved: false, code: migratedCode };
    }
  }

  // ── Test Generation ──

  private async generateMigrationTests(
    migratedCode: string,
    target: ChainInfo,
    contractType: string,
  ): Promise<string> {
    const testPrompt = `Generate comprehensive tests for this ${target.displayName} (${target.language}) smart contract.
Contract type: ${contractType}

\`\`\`${target.language}
${migratedCode}
\`\`\`

Generate tests using the standard testing framework for ${target.displayName}:
${this.getTestFrameworkHint(target)}

Output ONLY the test code.`;

    try {
      if (this.aiProvider === 'gemini') {
        return this.cleanGeneratedCode(
          await this.translateWithGemini('You are a test engineer.', testPrompt),
          target.language,
        );
      }
      return this.cleanGeneratedCode(
        await this.translateWithOllama('You are a test engineer.', testPrompt),
        target.language,
      );
    } catch {
      return `// Test generation failed — please write tests manually for ${target.displayName}`;
    }
  }

  private getTestFrameworkHint(target: ChainInfo): string {
    const hints: Record<string, string> = {
      ethereum: 'Hardhat + Chai (JavaScript/TypeScript), or Foundry (Solidity)',
      hedera: 'Hardhat + Chai with Hedera JSON-RPC Relay',
      polygon: 'Hardhat + Chai',
      bsc: 'Hardhat + Chai',
      avalanche: 'Hardhat + Chai',
      tron: 'TronBox test framework',
      solana: 'Anchor test framework (TypeScript + Mocha)',
      near: 'near-sdk-rs simulation tests or workspaces-js',
      cosmos: 'cw-multi-test (Rust integration tests)',
      aptos: 'Move unit tests (#[test] attributes)',
      sui: 'Move unit tests + Sui test framework',
      starknet: 'Protostar or Starknet Foundry (snforge)',
      algorand: 'PyTest with Algorand sandbox',
      polkadot: 'ink_e2e tests or drink! framework',
      cardano: 'Plutus simple model + emulator tests',
      ton: 'Blueprint test framework (TypeScript)',
    };
    return hints[target.ecosystem] || 'Standard test framework for target chain';
  }

  // ══════════════════════════════════════════════════════════════════════════
  // FEATURE MAPPING & ANALYSIS
  // ══════════════════════════════════════════════════════════════════════════

  private mapFeatures(
    source: ChainDetectionResult,
    sourceChain: ChainInfo,
    target: ChainInfo,
  ): FeatureMapping[] {
    const mappings: FeatureMapping[] = [];
    const sameVM = sourceChain.vmType === target.vmType;
    const bothEVM = isEVMCompatible(source.detectedChain) && target.vmType === 'EVM';

    for (const feature of source.features) {
      let mapping: FeatureMapping;

      if (bothEVM) {
        mapping = this.mapEVMtoEVM(feature, sourceChain, target);
      } else if (sourceChain.vmType === 'EVM') {
        mapping = this.mapEVMtoNonEVM(feature, target);
      } else if (target.vmType === 'EVM') {
        mapping = this.mapNonEVMtoEVM(feature, sourceChain);
      } else {
        mapping = this.mapCrossVM(feature, sourceChain, target);
      }

      mappings.push(mapping);
    }

    return mappings;
  }

  private mapEVMtoEVM(feature: string, source: ChainInfo, target: ChainInfo): FeatureMapping {
    const featureLower = feature.toLowerCase();

    // Hedera-specific mappings
    if (source.ecosystem === 'hedera') {
      if (featureLower.includes('hts') || featureLower.includes('hedera')) {
        return {
          sourceFeature: feature,
          targetEquivalent: 'Standard ERC-20/721 pattern',
          status: 'adapted',
          notes: 'Hedera Token Service calls converted to standard Solidity ERC patterns',
        };
      }
    }
    if (target.ecosystem === 'hedera') {
      if (featureLower.includes('erc-20') || featureLower.includes('erc20')) {
        return {
          sourceFeature: feature,
          targetEquivalent: 'HTS Fungible Token',
          status: 'adapted',
          notes: 'ERC-20 pattern can use HTS precompile for native Hedera token operations',
        };
      }
      if (featureLower.includes('erc-721') || featureLower.includes('erc721')) {
        return {
          sourceFeature: feature,
          targetEquivalent: 'HTS NFT',
          status: 'adapted',
          notes: 'ERC-721 pattern mapped to HTS NFT with token association requirement',
        };
      }
    }

    // Generic EVM → EVM: mostly direct
    return {
      sourceFeature: feature,
      targetEquivalent: feature,
      status: 'direct',
      notes: `Directly compatible between ${source.displayName} and ${target.displayName}`,
    };
  }

  private mapEVMtoNonEVM(feature: string, target: ChainInfo): FeatureMapping {
    const fl = feature.toLowerCase();
    const mappingTable: Record<string, Record<string, { equivalent: string; status: FeatureMapping['status']; notes: string }>> = {
      mappings: {
        solana: { equivalent: 'Account data HashMap', status: 'adapted', notes: 'Solana uses account data with borsh serialization' },
        aptos: { equivalent: 'Table<K, V>', status: 'adapted', notes: 'Move Table or SimpleMap resource' },
        sui: { equivalent: 'Table<K, V> or dynamic fields', status: 'adapted', notes: 'Sui dynamic fields or Table from sui::table' },
        starknet: { equivalent: 'LegacyMap or Map storage', status: 'adapted', notes: 'Cairo storage mappings' },
        near: { equivalent: 'LookupMap or UnorderedMap', status: 'adapted', notes: 'NEAR collections for persistent storage' },
        cosmos: { equivalent: 'cw_storage_plus::Map', status: 'adapted', notes: 'CosmWasm storage primitives' },
        algorand: { equivalent: 'Global/Local state or Box', status: 'adapted', notes: 'Algorand app state storage' },
        polkadot: { equivalent: 'ink::storage::Mapping', status: 'adapted', notes: 'ink! Mapping type' },
        cardano: { equivalent: 'Datum field', status: 'workaround', notes: 'EUTXO model uses datum for state' },
        ton: { equivalent: 'Contract storage cell', status: 'adapted', notes: 'FunC cell/dict for key-value storage' },
      },
      events: {
        solana: { equivalent: 'emit! macro (Anchor)', status: 'adapted', notes: 'Anchor events via emit! macro' },
        aptos: { equivalent: 'event::emit()', status: 'adapted', notes: 'Move event module' },
        sui: { equivalent: 'event::emit()', status: 'adapted', notes: 'Sui event emission' },
        starknet: { equivalent: '#[event] enum + self.emit()', status: 'adapted', notes: 'Cairo events via derive' },
        near: { equivalent: 'env::log_str or event NEP-297', status: 'adapted', notes: 'NEAR event standard' },
        cosmos: { equivalent: 'Response::add_attribute', status: 'adapted', notes: 'CosmWasm events via Response attributes' },
        algorand: { equivalent: 'log() opcode', status: 'workaround', notes: 'Algorand has limited event support' },
        polkadot: { equivalent: '#[ink(event)]', status: 'adapted', notes: 'ink! event macro' },
        cardano: { equivalent: 'N/A (off-chain indexing)', status: 'workaround', notes: 'Cardano uses off-chain event tracking' },
        ton: { equivalent: 'External message log', status: 'workaround', notes: 'TON uses external messages for events' },
      },
      modifiers: {
        solana: { equivalent: 'Access control in handler', status: 'adapted', notes: 'Anchor #[access_control] or manual checks' },
        aptos: { equivalent: 'Inline assertions', status: 'adapted', notes: 'Move assert! statements' },
        sui: { equivalent: 'Inline assertions', status: 'adapted', notes: 'Sui assert! with abort codes' },
        starknet: { equivalent: 'assert() statements', status: 'adapted', notes: 'Cairo assert macros' },
        near: { equivalent: 'require!/assert!', status: 'adapted', notes: 'Rust standard assertions' },
        cosmos: { equivalent: 'ensure! macro', status: 'adapted', notes: 'CosmWasm ensure! for validation' },
        algorand: { equivalent: 'assert opcode', status: 'adapted', notes: 'TEAL assert opcode' },
        polkadot: { equivalent: 'ensure! macro', status: 'adapted', notes: 'ink! ensure! for validation' },
        cardano: { equivalent: 'traceIfFalse', status: 'workaround', notes: 'Plutus validation functions' },
        ton: { equivalent: 'throw_unless()', status: 'adapted', notes: 'FunC throw functions' },
      },
      ownership: {
        solana: { equivalent: 'Admin account check', status: 'adapted', notes: 'PDA-based admin authority' },
        aptos: { equivalent: 'signer-based ownership', status: 'adapted', notes: 'Module publish address as owner' },
        sui: { equivalent: 'AdminCap object', status: 'adapted', notes: 'Capability-based ownership pattern' },
        starknet: { equivalent: 'Ownable component', status: 'direct', notes: 'OpenZeppelin Cairo Ownable' },
        near: { equivalent: 'owner_id field', status: 'adapted', notes: 'Manual owner tracking' },
        cosmos: { equivalent: 'Admin field in state', status: 'adapted', notes: 'Manual admin tracking in InstantiateMsg' },
        algorand: { equivalent: 'Creator address check', status: 'adapted', notes: 'Global state creator check' },
        polkadot: { equivalent: 'owner AccountId field', status: 'adapted', notes: 'Manual owner storage' },
        cardano: { equivalent: 'PubKeyHash check', status: 'adapted', notes: 'Script context signer verification' },
        ton: { equivalent: 'owner_address storage', status: 'adapted', notes: 'FunC owner address cell' },
      },
      'hts token service': {
        solana: { equivalent: 'SPL Token / Token-2022 program', status: 'adapted', notes: 'Solana SPL Token program for token operations' },
        aptos: { equivalent: 'aptos_framework::coin module', status: 'adapted', notes: 'Aptos coin module for fungible tokens' },
        sui: { equivalent: 'sui::coin module', status: 'adapted', notes: 'Sui coin module for token creation' },
        near: { equivalent: 'NEP-141 fungible token', status: 'adapted', notes: 'NEAR fungible token standard' },
        cosmos: { equivalent: 'CW20 token contract', status: 'adapted', notes: 'CosmWasm CW20 token standard' },
        ethereum: { equivalent: 'ERC-20 / OpenZeppelin', status: 'adapted', notes: 'Standard ERC-20 token contract' },
      },
      'hts fungible token': {
        solana: { equivalent: 'SPL Token mint_to / Token-2022', status: 'adapted', notes: 'Create SPL token mint with mint_to instruction' },
        aptos: { equivalent: 'coin::initialize + coin::mint', status: 'adapted', notes: 'Aptos coin initialization and minting' },
        sui: { equivalent: 'coin::create_currency', status: 'adapted', notes: 'Sui coin creation via TreasuryCap' },
        near: { equivalent: 'FungibleToken::new()', status: 'adapted', notes: 'NEAR FT contract initialization' },
        cosmos: { equivalent: 'CW20 instantiate', status: 'adapted', notes: 'CW20 contract instantiation with initial supply' },
        ethereum: { equivalent: 'ERC20 constructor + _mint', status: 'adapted', notes: 'OpenZeppelin ERC20 with initial supply' },
      },
      'hts token association': {
        solana: { equivalent: 'Associated Token Account (ATA)', status: 'adapted', notes: 'Solana uses ATAs for token holding — auto-created' },
        aptos: { equivalent: 'coin::register<CoinType>', status: 'adapted', notes: 'Account must register to hold a coin type' },
        sui: { equivalent: 'N/A (object ownership)', status: 'direct', notes: 'Sui objects are owned directly — no association needed' },
        near: { equivalent: 'storage_deposit()', status: 'adapted', notes: 'NEAR FT requires storage deposit for new accounts' },
        cosmos: { equivalent: 'N/A (auto-balance)', status: 'direct', notes: 'CW20 tracks balances automatically' },
        ethereum: { equivalent: 'N/A (auto-balance)', status: 'direct', notes: 'ERC-20 balances are automatic via mapping' },
      },
      'hts token transfer': {
        solana: { equivalent: 'spl_token::transfer', status: 'adapted', notes: 'SPL Token transfer instruction' },
        aptos: { equivalent: 'coin::transfer', status: 'adapted', notes: 'Aptos coin transfer function' },
        sui: { equivalent: 'transfer::public_transfer', status: 'adapted', notes: 'Sui public transfer of Coin objects' },
        near: { equivalent: 'ft_transfer()', status: 'adapted', notes: 'NEAR FT transfer function' },
        cosmos: { equivalent: 'CW20 Execute::Transfer', status: 'adapted', notes: 'CW20 transfer message' },
        ethereum: { equivalent: 'IERC20.transfer()', status: 'adapted', notes: 'ERC-20 transfer function' },
      },
      'hts response codes': {
        solana: { equivalent: 'Result<()> / ProgramError', status: 'adapted', notes: 'Solana uses Result type for error handling' },
        aptos: { equivalent: 'abort codes', status: 'adapted', notes: 'Move abort with error codes' },
        sui: { equivalent: 'abort codes', status: 'adapted', notes: 'Sui abort with error constants' },
        near: { equivalent: 'require!/panic!', status: 'adapted', notes: 'NEAR Rust error handling' },
        cosmos: { equivalent: 'ContractError enum', status: 'adapted', notes: 'CosmWasm custom error types' },
        ethereum: { equivalent: 'require/revert', status: 'direct', notes: 'Solidity require and revert statements' },
      },
      'hts token keys': {
        solana: { equivalent: 'Mint authority / Freeze authority', status: 'adapted', notes: 'SPL Token authorities on mint account' },
        aptos: { equivalent: 'MintCapability / BurnCapability', status: 'adapted', notes: 'Move capabilities for token management' },
        ethereum: { equivalent: 'Role-based access (OpenZeppelin)', status: 'adapted', notes: 'AccessControl roles for minter, pauser, etc.' },
      },
      'hts token expiry': {
        solana: { equivalent: 'N/A (no native expiry)', status: 'workaround', notes: 'Implement custom expiry logic in program' },
        aptos: { equivalent: 'N/A (no native expiry)', status: 'workaround', notes: 'Implement custom expiry via timestamp checks' },
        ethereum: { equivalent: 'N/A (no native expiry)', status: 'workaround', notes: 'Implement expiry via block.timestamp checks' },
      },
      'payable functions': {
        solana: { equivalent: 'SOL transfer via system_instruction', status: 'adapted', notes: 'Solana native SOL transfers' },
        aptos: { equivalent: 'coin::transfer<AptosCoin>', status: 'adapted', notes: 'Aptos native coin transfer' },
        near: { equivalent: '#[payable] attribute', status: 'direct', notes: 'NEAR payable decorator' },
        cosmos: { equivalent: 'info.funds check', status: 'adapted', notes: 'CosmWasm funds in MessageInfo' },
      },
      'require checks': {
        solana: { equivalent: 'require! / err!', status: 'adapted', notes: 'Anchor require! macro' },
        aptos: { equivalent: 'assert!(condition, ERROR_CODE)', status: 'adapted', notes: 'Move assert macro' },
        near: { equivalent: 'require!(condition)', status: 'direct', notes: 'NEAR require! macro' },
        cosmos: { equivalent: 'ensure!(condition, err)', status: 'adapted', notes: 'CosmWasm ensure! macro' },
      },
    };

    // Find best match
    for (const [key, chains] of Object.entries(mappingTable)) {
      if (fl.includes(key)) {
        const targetMapping = chains[target.ecosystem];
        if (targetMapping) {
          return {
            sourceFeature: feature,
            targetEquivalent: targetMapping.equivalent,
            status: targetMapping.status,
            notes: targetMapping.notes,
          };
        }
      }
    }

    // Default: adapted with generic note
    return {
      sourceFeature: feature,
      targetEquivalent: `${target.language} equivalent`,
      status: 'adapted',
      notes: `Requires ${target.language}-specific implementation`,
    };
  }

  private mapNonEVMtoEVM(feature: string, source: ChainInfo): FeatureMapping {
    return {
      sourceFeature: feature,
      targetEquivalent: 'Solidity equivalent',
      status: 'adapted',
      notes: `${source.language} feature mapped to Solidity pattern`,
    };
  }

  private mapCrossVM(feature: string, source: ChainInfo, target: ChainInfo): FeatureMapping {
    return {
      sourceFeature: feature,
      targetEquivalent: `${target.language} equivalent`,
      status: 'adapted',
      notes: `Cross-VM migration from ${source.vmType} to ${target.vmType}`,
    };
  }

  // ── Breaking Changes ──
  private detectBreakingChanges(
    source: ChainDetectionResult,
    sourceChain: ChainInfo,
    target: ChainInfo,
  ): BreakingChange[] {
    const changes: BreakingChange[] = [];

    // VM type change is always significant
    if (sourceChain.vmType !== target.vmType) {
      changes.push({
        feature: 'Virtual Machine',
        reason: `Different VM architecture: ${sourceChain.vmType} → ${target.vmType}`,
        severity: 'high',
        suggestedFix: 'Complete code rewrite in target language with equivalent logic',
      });
    }

    // Storage model differences
    if (sourceChain.vmType === 'EVM' && target.vmType === 'SVM') {
      changes.push({
        feature: 'Storage Model',
        reason: 'Solana uses account-based storage instead of contract storage',
        severity: 'critical',
        suggestedFix: 'Redesign state as account data structs with proper PDA derivation',
      });
    }

    if (sourceChain.vmType === 'EVM' && target.vmType === 'EUTXO') {
      changes.push({
        feature: 'Execution Model',
        reason: 'Cardano uses EUTXO model — fundamentally different from account model',
        severity: 'critical',
        suggestedFix: 'Redesign as validator scripts with datum/redeemer pattern',
      });
    }

    // Hedera-specific
    if (source.detectedChain === 'hedera' || target.ecosystem === 'hedera') {
      if (source.features.some((f) => f.toLowerCase().includes('hts'))) {
        changes.push({
          feature: 'Token Service',
          reason: 'Hedera Token Service is unique to Hedera',
          severity: 'medium',
          suggestedFix: source.detectedChain === 'hedera'
            ? 'Replace HTS calls with standard ERC token patterns'
            : 'Consider using HTS precompile for native Hedera token operations',
        });
      }
    }

    // Gas model
    if (sourceChain.ecosystem === 'solana') {
      changes.push({
        feature: 'Transaction Fees',
        reason: 'Solana uses compute units + rent, not gas',
        severity: 'low',
        suggestedFix: 'Adjust fee logic to target chain gas model',
      });
    }

    return changes;
  }

  // ── Warnings ──
  private generateWarnings(source: ChainInfo, target: ChainInfo): MigrationWarning[] {
    const warnings: MigrationWarning[] = [];

    if (source.vmType !== target.vmType) {
      warnings.push({
        category: 'security',
        message: `Cross-VM migration may introduce security patterns unfamiliar in ${target.displayName}. Thorough audit recommended.`,
        severity: 'high',
      });
    }

    if (target.ecosystem === 'solana') {
      warnings.push({
        category: 'security',
        message: 'Solana programs require careful account validation — ensure all account checks are in place.',
        severity: 'high',
      });
    }

    if (target.ecosystem === 'hedera') {
      warnings.push({
        category: 'compatibility',
        message: 'Hedera requires token association before transfers. Ensure association logic is included.',
        severity: 'medium',
      });
    }

    if (source.vmType === 'EVM' && target.vmType !== 'EVM') {
      warnings.push({
        category: 'functionality',
        message: 'Some EVM-specific patterns (delegatecall, create2, inline assembly) have no direct equivalent.',
        severity: 'medium',
      });
      warnings.push({
        category: 'gas',
        message: `Gas optimization strategies differ between ${source.displayName} and ${target.displayName}.`,
        severity: 'low',
      });
    }

    return warnings;
  }

  // ── Recommendations ──
  private generateRecommendations(source: ChainInfo, target: ChainInfo, breakingChanges: BreakingChange[]): string[] {
    const recs: string[] = [];

    recs.push(`Test thoroughly on ${target.displayName} testnet before mainnet deployment`);
    recs.push(`Run a security audit on the migrated ${target.language} code`);

    if (source.vmType !== target.vmType) {
      recs.push(`Consider a professional review — cross-VM migration is non-trivial`);
      recs.push(`Study ${target.displayName} documentation for chain-specific best practices`);
    }

    if (breakingChanges.some((b) => b.severity === 'critical')) {
      recs.push('Manual review is REQUIRED for critical breaking changes');
    }

    if (target.ecosystem === 'solana') {
      recs.push('Verify all PDAs are derived correctly and seeds are unique');
      recs.push('Ensure proper account constraint checks in Anchor #[derive(Accounts)]');
    }

    if (target.ecosystem === 'hedera') {
      recs.push('Test HTS token operations on Hedera testnet with actual token IDs');
      recs.push('Verify token association flow for all token interactions');
    }

    return recs;
  }

  // ══════════════════════════════════════════════════════════════════════════
  // UTILITIES
  // ══════════════════════════════════════════════════════════════════════════

  private generateMigrationNotes(source: ChainInfo, target: ChainInfo, compat: CompatibilityReport): MigrationNote[] {
    const notes: MigrationNote[] = [];

    notes.push({
      type: 'info',
      section: 'Overview',
      message: `Migrated from ${source.displayName} (${source.language}) to ${target.displayName} (${target.language})`,
    });

    if (source.vmType !== target.vmType) {
      notes.push({
        type: 'warning',
        section: 'Architecture',
        message: `VM transition: ${source.vmType} → ${target.vmType}. Significant structural changes applied.`,
      });
    }

    for (const brk of compat.breakingChanges) {
      notes.push({
        type: 'change',
        section: brk.feature,
        message: `${brk.reason} — ${brk.suggestedFix}`,
      });
    }

    for (const feat of compat.featureMapping.filter((f) => f.status === 'workaround')) {
      notes.push({
        type: 'manual-review',
        section: feat.sourceFeature,
        message: `Workaround applied: ${feat.notes}. Manual verification recommended.`,
      });
    }

    for (const feat of compat.featureMapping.filter((f) => f.status === 'unsupported')) {
      notes.push({
        type: 'warning',
        section: feat.sourceFeature,
        message: `Feature not directly supported on ${target.displayName}: ${feat.notes}`,
      });
    }

    return notes;
  }

  private generateCodeMapping(sourceCode: string, targetCode: string, source: ChainInfo, target: ChainInfo): CodeMapping[] {
    // Basic section-level mapping
    const mappings: CodeMapping[] = [];
    const sourceLines = sourceCode.split('\n');
    const targetLines = targetCode.split('\n');

    mappings.push({
      sourceSection: `${source.language} contract`,
      targetSection: `${target.language} equivalent`,
      sourceLines: { start: 1, end: sourceLines.length },
      targetLines: { start: 1, end: targetLines.length },
      transformation: `Full translation from ${source.displayName} to ${target.displayName}`,
    });

    return mappings;
  }

  private calculateConfidence(compat: CompatibilityReport, source: ChainDetectionResult): number {
    const baseScore = compat.overallScore;
    const detectionBonus = source.confidence > 80 ? 10 : source.confidence > 50 ? 5 : 0;
    const breakingPenalty = compat.breakingChanges.reduce((sum, b) => {
      return sum + (b.severity === 'critical' ? 15 : b.severity === 'high' ? 10 : b.severity === 'medium' ? 5 : 2);
    }, 0);
    // Cross-VM AI migrations get a base floor bonus since the AI handles the translation
    const aiTranslationBonus = compat.featureMapping.length > 0 ? 15 : 0;
    const complexityBonus = source.complexity === 'simple' ? 10 : source.complexity === 'moderate' ? 5 : 0;
    return Math.max(20, Math.min(100, baseScore + detectionBonus + aiTranslationBonus + complexityBonus - breakingPenalty));
  }

  private cleanGeneratedCode(raw: string, language: string): string {
    let code = raw.trim();
    // Remove markdown fences
    const fencePattern = new RegExp(`^\`\`\`(?:${language}|\\w*)\\s*\\n`, 'i');
    code = code.replace(fencePattern, '');
    code = code.replace(/\n\`\`\`\s*$/, '');
    code = code.replace(/^```\s*\n/, '');
    code = code.replace(/\n```\s*$/, '');
    return code.trim();
  }

  /**
   * Post-processing: Remove all comments from generated code.
   * Handles single-line (//), block (/* ... * /), and doc (/// / **) comments.
   * Preserves required Anchor `/// CHECK:` annotations.
   */
  private stripComments(code: string, language: string): string {
    const lines = code.split('\n');
    const result: string[] = [];
    let inBlockComment = false;

    for (const line of lines) {
      let processedLine = line;

      // Handle block comments (/* ... */)
      if (inBlockComment) {
        const endIdx = processedLine.indexOf('*/');
        if (endIdx !== -1) {
          processedLine = processedLine.substring(endIdx + 2);
          inBlockComment = false;
        } else {
          continue; // Skip entire line inside block comment
        }
      }

      // Remove block comments that start and end on the same line
      processedLine = processedLine.replace(/\/\*.*?\*\//g, '');

      // Check for block comment start (without end on same line)
      const blockStartIdx = processedLine.indexOf('/*');
      if (blockStartIdx !== -1) {
        processedLine = processedLine.substring(0, blockStartIdx);
        inBlockComment = true;
      }

      // Preserve required Anchor `/// CHECK:` annotations (they are mandatory)
      const isRequiredDocComment = /^\s*\/\/\/\s*CHECK:/.test(processedLine);
      if (!isRequiredDocComment) {
        // Remove single-line comments (// and ///)
        // But be careful not to remove URLs (://)
        processedLine = processedLine.replace(/(?<![:"])\s*\/\/.*$/, '');
      }

      // Only add non-empty lines (or lines that were originally blank)
      const trimmed = processedLine.trim();
      if (trimmed.length > 0 || line.trim().length === 0) {
        result.push(processedLine.replace(/\s+$/, '')); // rtrim
      }
    }

    // Remove excessive blank lines (more than 2 consecutive)
    let cleaned = result.join('\n');
    cleaned = cleaned.replace(/\n{3,}/g, '\n\n');
    return cleaned.trim();
  }

  private mockTranslation(sourceCode: string, source: ChainInfo, target: ChainInfo): string {
    return `// ═══════════════════════════════════════════════════════
// Auto-migrated from ${source.displayName} (${source.language}) to ${target.displayName} (${target.language})
// Generated by PromptChain Cross-Chain Migration Engine
// ═══════════════════════════════════════════════════════
//
// NOTE: This is a mock translation for testing purposes.
// In production, the AI engine generates real ${target.language} code.
//
// Original source: ${source.displayName} (${source.vmType})
// Target: ${target.displayName} (${target.vmType})
//
// Source code (${sourceCode.split('\\n').length} lines) would be translated here.

// TODO: Configure an AI provider (Gemini/Ollama/OpenAI) for actual migration.
`;
  }

  // ══════════════════════════════════════════════════════════════════════════
  // POST-MIGRATION DEPLOYMENT
  // ══════════════════════════════════════════════════════════════════════════

  /**
   * Get deployment info for a target chain after migration.
   * EVM chains can be deployed directly; non-EVM chains return CLI instructions.
   */
  getDeploymentInfo(targetChain: BlockchainEcosystem): MigrationDeploymentInfo {
    const chain = CHAIN_REGISTRY[targetChain];
    const isEVM = chain.vmType === 'EVM';

    if (isEVM) {
      // Primary testnets for the target chain, then all other EVM testnets
      const primaryTestnets = this.getEVMTestnets(targetChain);
      const allEVMChains = Object.keys(CHAIN_REGISTRY).filter(
        (k) => CHAIN_REGISTRY[k as BlockchainEcosystem].vmType === 'EVM' && k !== targetChain,
      ) as BlockchainEcosystem[];
      const otherTestnets = allEVMChains.flatMap((c) => this.getEVMTestnets(c));
      const allTestnets = [...primaryTestnets, ...otherTestnets];

      return {
        canDeployDirectly: true,
        deploymentNetwork: primaryTestnets[0]?.id,
        reason: `${chain.displayName} is EVM-compatible — can deploy directly via ethers.js. You can also deploy to any other EVM testnet.`,
        instructions: [
          `Compile the migrated Solidity code to get ABI + Bytecode`,
          `Select a testnet from the dropdown (${chain.displayName} or any EVM chain)`,
          `Deploy using the /migration/deploy endpoint`,
          `Verify the contract on the chain explorer`,
        ],
        availableTestnets: allTestnets,
        documentationUrl: this.getChainDocsUrl(targetChain),
      };
    }

    // Non-EVM chain — provide CLI deployment instructions
    return {
      canDeployDirectly: false,
      reason: `${chain.displayName} uses ${chain.vmType} VM — requires ${chain.language}-specific toolchain for deployment`,
      instructions: this.getNonEVMDeployInstructions(targetChain),
      availableTestnets: this.getNonEVMTestnets(targetChain),
      requiredTools: this.getRequiredTools(targetChain),
      documentationUrl: this.getChainDocsUrl(targetChain),
    };
  }

  /**
   * Deploy a migrated EVM contract to a testnet.
   * For non-EVM chains, returns deployment guide instead.
   */
  async deployMigratedContract(request: MigrationDeployRequest): Promise<MigrationDeployResponse> {
    const chain = CHAIN_REGISTRY[request.targetChain];
    const deploymentInfo = this.getDeploymentInfo(request.targetChain);

    this.logger.log(`🚀 Post-migration deploy request for ${chain.displayName}`);

    // Non-EVM: return instructions
    if (!deploymentInfo.canDeployDirectly) {
      this.logger.log(`📋 ${chain.displayName} is non-EVM — returning deployment guide`);
      return {
        success: true,
        deployed: false,
        targetChain: request.targetChain,
        deploymentInfo,
        compilationRequired: true,
        deploymentGuide: this.generateDeploymentGuide(request.targetChain, request.migratedCode),
      };
    }

    // EVM chain — needs ABI + bytecode; auto-compile if missing
    if (!request.abi || !request.bytecode) {
      this.logger.log(`🔨 EVM chain but no ABI/bytecode — auto-compiling with solc...`);

      try {
        // Extract contract name from actual declarations (not comments)
        // Use multiline ^ anchor so we only match lines starting with contract/abstract
        const allContracts = [...request.migratedCode.matchAll(/^\s*(abstract\s+)?contract\s+(\w+)/gm)];
        const SOLIDITY_KEYWORDS = new Set(['for','if','while','do','return','new','delete','true','false','this','super']);
        const validContracts = allContracts.filter(m => !SOLIDITY_KEYWORDS.has(m[2]));
        const deployable = validContracts.find(m => !m[1]) || validContracts[0];
        const contractName = deployable ? deployable[2] : 'MigratedContract';
        this.logger.log(`📋 Detected contract name: ${contractName} (from ${validContracts.length} declarations)`);

        const compilation = await this.hardhatCompiler.compileCode(
          request.migratedCode,
          contractName,
        );

        if (!compilation.success || !compilation.abi || !compilation.bytecode) {
          const errorMsg = compilation.errors?.map(e => e.message).join('; ') || 'Compilation produced no bytecode';
          this.logger.warn(`❌ Auto-compilation failed: ${errorMsg}`);
          return {
            success: false,
            deployed: false,
            targetChain: request.targetChain,
            deploymentInfo,
            compilationRequired: true,
            error: `Auto-compilation failed: ${errorMsg}`,
            deploymentGuide: [
              `// Compilation failed — manual compilation required`,
              `// Error: ${errorMsg}`,
              `// Step 1: Compile the migrated ${chain.language} code with solc, Hardhat, or Foundry`,
              `// Step 2: Call POST /migration/deploy again with abi and bytecode fields`,
            ].join('\n'),
          };
        }

        this.logger.log(`✅ Auto-compiled ${contractName}: ABI ${compilation.abi.length} chars, bytecode ${compilation.bytecode.length} chars`);

        // Use compiled output
        request.abi = JSON.parse(compilation.abi);
        request.bytecode = compilation.bytecode;

        // Auto-generate constructor arguments if none were provided
        if (!request.constructorArgs || request.constructorArgs.length === 0) {
          const parsedAbi = Array.isArray(request.abi) ? request.abi : JSON.parse(request.abi);
          const ctorEntry = parsedAbi.find((e: any) => e.type === 'constructor');
          if (ctorEntry && ctorEntry.inputs && ctorEntry.inputs.length > 0) {
            const autoArgs = ctorEntry.inputs.map((input: any) => {
              const name = (input.name || '').toLowerCase();
              const type = input.type || '';
              // Provide sensible defaults based on name/type heuristics
              if (type === 'string') {
                if (name.includes('name')) return contractName || 'MigratedToken';
                if (name.includes('symbol')) return 'MTK';
                if (name.includes('uri') || name.includes('url')) return 'https://example.com/metadata/';
                return '';
              }
              if (type.startsWith('uint')) {
                if (name.includes('supply') || name.includes('amount') || name.includes('cap')) return '1000000';
                if (name.includes('rate') || name.includes('fee') || name.includes('tax')) return '0';
                if (name.includes('decimal')) return '8';
                return '0';
              }
              if (type.startsWith('int')) return '0';
              if (type === 'bool') return false;
              if (type === 'address') return '0x0000000000000000000000000000000000000000';
              if (type.startsWith('bytes')) return '0x';
              return '0';
            });
            request.constructorArgs = autoArgs;
            this.logger.log(`🔧 Auto-generated constructor args: ${JSON.stringify(autoArgs)}`);
          }
        }
      } catch (compileErr) {
        this.logger.error(`❌ Auto-compilation threw: ${compileErr.message}`);
        return {
          success: false,
          deployed: false,
          targetChain: request.targetChain,
          deploymentInfo,
          compilationRequired: true,
          error: `Auto-compilation error: ${compileErr.message}`,
          deploymentGuide: [
            `// Auto-compilation error: ${compileErr.message}`,
            `// Step 1: Compile manually with solc, Hardhat, or Foundry`,
            `// Step 2: Call POST /migration/deploy again with abi and bytecode fields`,
          ].join('\n'),
        };
      }
    }

    // Deploy to target testnet
    const network = request.network || deploymentInfo.deploymentNetwork;
    if (!network) {
      return {
        success: false,
        deployed: false,
        targetChain: request.targetChain,
        deploymentInfo,
        error: 'No deployment network specified and no default testnet available',
      };
    }

    try {
      let result;
      if (request.privateKey) {
        // User key deployment
        result = await this.deploymentService.deployContract(
          request.abi,
          request.bytecode,
          request.constructorArgs || [],
          { network, privateKey: request.privateKey, gasLimit: 3000000 },
        );
      } else {
        // Service account deployment
        result = await this.deploymentService.deployContractWithServiceAccount(
          request.abi,
          request.bytecode,
          request.constructorArgs || [],
          network,
        );
      }

      if (result.success) {
        this.logger.log(`✅ Migrated contract deployed to ${network}: ${result.contractAddress}`);
        return {
          success: true,
          deployed: true,
          targetChain: request.targetChain,
          deploymentInfo,
          contractAddress: result.contractAddress,
          transactionHash: result.transactionHash,
          explorerUrl: result.explorerUrl || this.deploymentService.getExplorerUrl(network, result.contractAddress),
          network,
        };
      }

      return {
        success: false,
        deployed: false,
        targetChain: request.targetChain,
        deploymentInfo,
        error: result.error,
      };
    } catch (error) {
      this.logger.error(`❌ Post-migration deployment failed: ${error.message}`);
      return {
        success: false,
        deployed: false,
        targetChain: request.targetChain,
        deploymentInfo,
        error: error.message,
      };
    }
  }

  // ── EVM Testnet Mapping ──

  private getEVMTestnets(chain: BlockchainEcosystem): { id: string; name: string; ecosystem: string }[] {
    const testnetMap: Record<string, { id: string; name: string; ecosystem: string }[]> = {
      ethereum: [{ id: 'ethereum-sepolia', name: 'Ethereum Sepolia', ecosystem: 'ethereum' }],
      hedera: [
        { id: 'hedera-testnet', name: 'Hedera Testnet', ecosystem: 'hedera' },
        { id: 'hedera-previewnet', name: 'Hedera Previewnet', ecosystem: 'hedera' },
      ],
      polygon: [{ id: 'polygon-amoy', name: 'Polygon Amoy', ecosystem: 'polygon' }],
      bsc: [{ id: 'bsc-testnet', name: 'BNB Chain Testnet', ecosystem: 'bsc' }],
      avalanche: [{ id: 'avalanche-fuji', name: 'Avalanche Fuji', ecosystem: 'avalanche' }],
      tron: [{ id: 'tron-shasta', name: 'TRON Shasta', ecosystem: 'tron' }],
    };
    return testnetMap[chain] || [];
  }

  // ── Non-EVM Deployment Instructions ──

  private getNonEVMTestnets(chain: BlockchainEcosystem): { id: string; name: string; ecosystem: string }[] {
    const testnetMap: Record<string, { id: string; name: string; ecosystem: string }[]> = {
      solana: [{ id: 'solana-devnet', name: 'Solana Devnet', ecosystem: 'solana' }],
      aptos: [{ id: 'aptos-devnet', name: 'Aptos Devnet', ecosystem: 'aptos' }],
      sui: [{ id: 'sui-devnet', name: 'Sui Devnet', ecosystem: 'sui' }],
      near: [{ id: 'near-testnet', name: 'NEAR Testnet', ecosystem: 'near' }],
      cosmos: [{ id: 'cosmwasm-testnet', name: 'CosmWasm Testnet', ecosystem: 'cosmos' }],
      starknet: [{ id: 'starknet-goerli', name: 'StarkNet Goerli', ecosystem: 'starknet' }],
      algorand: [{ id: 'algorand-testnet', name: 'Algorand Testnet', ecosystem: 'algorand' }],
      polkadot: [{ id: 'westend', name: 'Westend Testnet', ecosystem: 'polkadot' }],
      cardano: [{ id: 'cardano-preprod', name: 'Cardano Preprod', ecosystem: 'cardano' }],
      ton: [{ id: 'ton-testnet', name: 'TON Testnet', ecosystem: 'ton' }],
    };
    return testnetMap[chain] || [];
  }

  private getNonEVMDeployInstructions(chain: BlockchainEcosystem): string[] {
    const instructions: Record<string, string[]> = {
      solana: [
        'Install Anchor CLI: sh -c "$(curl -sSfL https://release.solana.com/stable/install)"',
        'Install Anchor: cargo install --git https://github.com/coral-xyz/anchor anchor-cli',
        'Create project: anchor init my_program && paste migrated code into programs/my_program/src/lib.rs',
        'Build: anchor build',
        'Configure devnet: solana config set --url devnet',
        'Deploy: anchor deploy --provider.cluster devnet',
      ],
      aptos: [
        'Install Aptos CLI: curl -fsSL "https://aptos.dev/scripts/install_cli.py" | python3',
        'Initialize project: aptos init && paste migrated code into sources/',
        'Compile: aptos move compile',
        'Test: aptos move test',
        'Deploy to devnet: aptos move publish --profile devnet',
      ],
      sui: [
        'Install Sui CLI: cargo install --locked --git https://github.com/MystenLabs/sui.git sui',
        'Create project: sui move new my_contract && paste migrated code into sources/',
        'Build: sui move build',
        'Test: sui move test',
        'Deploy to devnet: sui client publish --gas-budget 100000000',
      ],
      near: [
        'Install NEAR CLI: npm install -g near-cli',
        'Create project: cargo init --lib',
        'Add near-sdk dependency and paste migrated code into src/lib.rs',
        'Build: cargo build --target wasm32-unknown-unknown --release',
        'Deploy: near deploy --accountId my-contract.testnet --wasmFile target/wasm32-unknown-unknown/release/*.wasm',
      ],
      cosmos: [
        'Install CosmWasm toolchain: rustup target add wasm32-unknown-unknown',
        'Create project using cw-template or paste migrated code',
        'Build: cargo wasm (or RUSTFLAGS="-C link-arg=-s" cargo build --target wasm32-unknown-unknown --release)',
        'Optimize: docker run --rm -v "$(pwd)":/code cosmwasm/rust-optimizer:0.15.0',
        'Deploy: wasmd tx wasm store artifacts/contract.wasm --from wallet --chain-id testing',
        'Instantiate: wasmd tx wasm instantiate <code_id> \'{"param":"value"}\' --label "my-contract"',
      ],
      starknet: [
        'Install Scarb (Cairo package manager): curl --proto "=https" --tlsv1.2 -sSf https://docs.swmansion.com/scarb/install.sh | sh',
        'Install Starknet Foundry: curl -L https://raw.githubusercontent.com/foundry-rs/starknet-foundry/master/scripts/install.sh | sh',
        'Create project: scarb new my_contract && paste migrated code',
        'Build: scarb build',
        'Declare: sncast declare --contract-name MyContract',
        'Deploy: sncast deploy --class-hash <hash> --constructor-calldata <args>',
      ],
      algorand: [
        'Install AlgoKit: pipx install algokit',
        'Create project: algokit init',
        'Paste migrated PyTeal/TEAL code',
        'Compile: algokit compile',
        'Deploy: algokit deploy --network testnet',
      ],
      polkadot: [
        'Install ink! CLI: cargo install cargo-contract --force',
        'Create project: cargo contract new my_contract && paste migrated code',
        'Build: cargo contract build',
        'Test: cargo test',
        'Deploy: cargo contract instantiate --constructor new --suri //Alice --url ws://127.0.0.1:9944',
      ],
      cardano: [
        'Install Plutus toolchain via Nix or GHCup',
        'Create project using plutus-starter template',
        'Paste migrated Plutus/Haskell code into validators/',
        'Build: cabal build',
        'Deploy using cardano-cli: cardano-cli transaction build + submit (preprod)',
      ],
      ton: [
        'Install Blueprint: npm create ton@latest',
        'Paste migrated FunC code into contracts/',
        'Build: npx blueprint build',
        'Test: npx blueprint test',
        'Deploy to testnet: npx blueprint run --testnet',
      ],
    };
    return instructions[chain] || ['Refer to the chain documentation for deployment instructions'];
  }

  private getRequiredTools(chain: BlockchainEcosystem): string[] {
    const tools: Record<string, string[]> = {
      solana: ['solana-cli', 'anchor-cli', 'rust/cargo'],
      aptos: ['aptos-cli', 'move-compiler'],
      sui: ['sui-cli', 'move-compiler'],
      near: ['near-cli', 'rust/cargo', 'wasm-pack'],
      cosmos: ['wasmd', 'rust/cargo', 'docker (optimizer)'],
      starknet: ['scarb', 'sncast (starknet-foundry)'],
      algorand: ['algokit', 'python3'],
      polkadot: ['cargo-contract', 'rust/cargo'],
      cardano: ['cardano-cli', 'cabal', 'ghc (Haskell)'],
      ton: ['blueprint', 'node.js', 'func-compiler'],
    };
    return tools[chain] || [];
  }

  private getChainDocsUrl(chain: BlockchainEcosystem): string {
    const docs: Record<string, string> = {
      ethereum: 'https://ethereum.org/en/developers/docs/smart-contracts/deploying/',
      hedera: 'https://docs.hedera.com/hedera/tutorials/smart-contracts',
      polygon: 'https://docs.polygon.technology/pos/deploy-contract/',
      bsc: 'https://docs.bnbchain.org/docs/deploy-smart-contract/',
      avalanche: 'https://docs.avax.network/build/dapp/smart-contracts/',
      tron: 'https://developers.tron.network/docs/deploying-smart-contracts',
      solana: 'https://www.anchor-lang.com/docs/installation',
      aptos: 'https://aptos.dev/en/build/smart-contracts',
      sui: 'https://docs.sui.io/build/move',
      near: 'https://docs.near.org/sdk/rust/introduction',
      cosmos: 'https://docs.cosmwasm.com/docs/getting-started/intro/',
      starknet: 'https://docs.starknet.io/quick-start/',
      algorand: 'https://developer.algorand.org/docs/get-started/dapps/',
      polkadot: 'https://use.ink/getting-started/setup',
      cardano: 'https://developers.cardano.org/docs/smart-contracts/plutus/',
      ton: 'https://docs.ton.org/develop/smart-contracts/',
    };
    return docs[chain] || 'https://docs.promptchain.io/migration';
  }

  private generateDeploymentGuide(chain: BlockchainEcosystem, code: string): string {
    const chainInfo = CHAIN_REGISTRY[chain];
    const instructions = this.getNonEVMDeployInstructions(chain);
    const tools = this.getRequiredTools(chain);

    let guide = `# Deployment Guide — ${chainInfo.displayName} (${chainInfo.language})\n\n`;
    guide += `## Required Tools\n`;
    for (const tool of tools) {
      guide += `- ${tool}\n`;
    }
    guide += `\n## Deployment Steps\n`;
    for (let i = 0; i < instructions.length; i++) {
      guide += `${i + 1}. ${instructions[i]}\n`;
    }
    guide += `\n## Testnet\n`;
    const testnets = this.getNonEVMTestnets(chain);
    for (const tn of testnets) {
      guide += `- ${tn.name} (${tn.id})\n`;
    }
    guide += `\n## Documentation\n`;
    guide += `${this.getChainDocsUrl(chain)}\n`;
    guide += `\n## Migrated Code Preview (first 20 lines)\n`;
    guide += '```' + chainInfo.language + '\n';
    guide += code.split('\n').slice(0, 20).join('\n');
    guide += '\n...\n```\n';

    return guide;
  }

  // ── Public helper: Get supported chains ──
  getSupportedChains(): ChainInfo[] {
    return Object.values(CHAIN_REGISTRY);
  }

  // ── Public helper: Quick compatibility check ──
  quickCompatibilityCheck(sourceChain: BlockchainEcosystem, targetChain: BlockchainEcosystem): {
    feasible: boolean;
    difficulty: string;
    sameVM: boolean;
  } {
    const source = CHAIN_REGISTRY[sourceChain];
    const target = CHAIN_REGISTRY[targetChain];
    const sameVM = source.vmType === target.vmType;
    const sameLanguage = source.language === target.language;

    let difficulty: string;
    if (sameVM && sameLanguage) difficulty = 'Easy — same language & VM';
    else if (sameLanguage) difficulty = 'Moderate — same language, different VM';
    else if (sameVM) difficulty = 'Moderate — same VM, different language';
    else difficulty = 'Advanced — different language & VM';

    return { feasible: true, difficulty, sameVM };
  }
}
