import { Injectable, Logger } from '@nestjs/common';
import {
  SmartContractTemplate,
  TemplateSelectionResult,
  FeatureExtension,
  CustomEventDef,
} from './template.interface';
import { AnalysisResponse } from '../analysis/analysis.service';

// Import templates directly
import * as erc20BasicTemplate from './templates/erc20-basic.template.json';
import * as erc20BurnableTemplate from './templates/erc20-burnable.template.json';
import * as erc20PausableTemplate from './templates/erc20-pausable.template.json';
import * as erc20CappedTemplate from './templates/erc20-capped.template.json';
import * as erc20SnapshotTemplate from './templates/erc20-snapshot.template.json';
import * as erc20TaxableTemplate from './templates/erc20-taxable.template.json';
import * as erc20VestingTemplate from './templates/erc20-vesting.template.json';
import * as erc20PermitTemplate from './templates/erc20-permit.template.json';
import * as wrappedNativeTemplate from './templates/wrapped-native.template.json';
import * as airdropTemplate from './templates/airdrop.template.json';
import * as erc721NftTemplate from './templates/erc721-nft.template.json';
import * as erc721EnumerableTemplate from './templates/erc721-enumerable.template.json';
import * as erc721RoyaltyTemplate from './templates/erc721-royalty.template.json';
import * as erc1155MultiTemplate from './templates/erc1155-multi.template.json';
import * as soulboundTokenTemplate from './templates/soulbound-token.template.json';
import * as nftMarketplaceTemplate from './templates/nft-marketplace.template.json';
import * as stakingPoolTemplate from './templates/staking-pool.template.json';
import * as liquidityPoolTemplate from './templates/liquidity-pool.template.json';
import * as yieldVaultTemplate from './templates/yield-vault.template.json';
import * as flashLoanTemplate from './templates/flash-loan.template.json';
import * as lendingPoolTemplate from './templates/lending-pool.template.json';
import * as tokenSaleTemplate from './templates/token-sale.template.json';
import * as daoGovernanceTemplate from './templates/dao-governance.template.json';
import * as votingSimpleTemplate from './templates/voting-simple.template.json';
import * as timelockControllerTemplate from './templates/timelock-controller.template.json';
import * as daoTreasuryTemplate from './templates/dao-treasury.template.json';
import * as multiSigWalletTemplate from './templates/multi-sig-wallet.template.json';
import * as accessControlTemplate from './templates/access-control.template.json';
import * as paymentSplitterTemplate from './templates/payment-splitter.template.json';
import * as escrowTemplate from './templates/escrow.template.json';
import * as crowdfundingTemplate from './templates/crowdfunding.template.json';
import * as lotteryTemplate from './templates/lottery.template.json';
import * as proxyUpgradeableTemplate from './templates/proxy-upgradeable.template.json';
import * as subscriptionTemplate from './templates/subscription.template.json';

@Injectable()
export class TemplateService {
  private templates: SmartContractTemplate[] = [];
  private readonly logger = new Logger(TemplateService.name);

  constructor() {
    this.loadTemplates();
  }

  /**
   * Load all templates from imported JSON files
   */
  private loadTemplates(): void {
    try {
      // Load all templates
      const allTemplates = [
        // Tokens (ERC20)
        erc20BasicTemplate as SmartContractTemplate,
        erc20BurnableTemplate as SmartContractTemplate,
        erc20PausableTemplate as SmartContractTemplate,
        erc20CappedTemplate as SmartContractTemplate,
        erc20SnapshotTemplate as SmartContractTemplate,
        erc20TaxableTemplate as SmartContractTemplate,
        erc20VestingTemplate as SmartContractTemplate,
        erc20PermitTemplate as SmartContractTemplate,
        wrappedNativeTemplate as SmartContractTemplate,
        airdropTemplate as SmartContractTemplate,
        // NFTs
        erc721NftTemplate as SmartContractTemplate,
        erc721EnumerableTemplate as SmartContractTemplate,
        erc721RoyaltyTemplate as SmartContractTemplate,
        erc1155MultiTemplate as SmartContractTemplate,
        soulboundTokenTemplate as SmartContractTemplate,
        nftMarketplaceTemplate as SmartContractTemplate,
        // DeFi
        stakingPoolTemplate as SmartContractTemplate,
        liquidityPoolTemplate as SmartContractTemplate,
        yieldVaultTemplate as SmartContractTemplate,
        flashLoanTemplate as SmartContractTemplate,
        lendingPoolTemplate as SmartContractTemplate,
        tokenSaleTemplate as SmartContractTemplate,
        // Governance
        daoGovernanceTemplate as SmartContractTemplate,
        votingSimpleTemplate as SmartContractTemplate,
        timelockControllerTemplate as SmartContractTemplate,
        daoTreasuryTemplate as SmartContractTemplate,
        // Security & Utility
        multiSigWalletTemplate as SmartContractTemplate,
        accessControlTemplate as SmartContractTemplate,
        paymentSplitterTemplate as SmartContractTemplate,
        escrowTemplate as SmartContractTemplate,
        crowdfundingTemplate as SmartContractTemplate,
        lotteryTemplate as SmartContractTemplate,
        proxyUpgradeableTemplate as SmartContractTemplate,
        subscriptionTemplate as SmartContractTemplate,
      ];

      this.templates = allTemplates.filter((t) => t && t.id);

      this.logger.log(`✅ Loaded ${this.templates.length} templates`);
      this.templates.forEach((t) =>
        this.logger.debug(`  - ${t.id}: ${t.name}`),
      );
    } catch (error) {
      this.logger.error(`❌ Failed to load templates: ${error.message}`);
      this.templates = [];
    }
  }

  /**
   * Get all available templates
   */
  getAllTemplates(): SmartContractTemplate[] {
    this.logger.debug(`📋 Returning ${this.templates.length} templates`);
    return this.templates;
  }

  /**
   * Get template by ID
   */
  getTemplateById(id: string): SmartContractTemplate | undefined {
    const template = this.templates.find((t) => t.id === id);
    if (!template) {
      this.logger.warn(`⚠️ Template not found: ${id}`);
    } else {
      this.logger.debug(`✅ Found template: ${id}`);
    }
    return template;
  }

  /**
   * Select best template based on Phase 1 analysis
   * Uses keyword matching and feature analysis
   */
  selectTemplate(analysis: AnalysisResponse): TemplateSelectionResult {
    if (!this.templates || this.templates.length === 0) {
      this.logger.error('❌ No templates available for selection');
      throw new Error(
        `No templates available. Templates loaded: ${this.templates.length}`,
      );
    }

    // Build search text from ORIGINAL prompt context only (not AI hallucinations)
    const detectedType = (analysis.detectedType || '').toLowerCase().trim();
    const searchText = `${analysis.detectedType} ${analysis.summary} ${analysis.features.join(' ')}`.toLowerCase();

    this.logger.debug(
      `🔍 Selecting template from ${this.templates.length} templates`,
    );
    this.logger.debug(`Detected type: "${detectedType}"`);
    this.logger.debug(`Search text: "${searchText}"`);

    // Score each template
    const scores = this.templates.map((template) => {
      const score = this.calculateMatchScore(template, searchText, analysis, detectedType);
      this.logger.debug(
        `  ${template.id}: score ${score}/100 (keywords: ${template.matchKeywords.join(', ')})`,
      );
      return { template, score };
    });

    // Sort by score descending
    scores.sort((a, b) => b.score - a.score);
    const best = scores[0];

    if (!best) {
      throw new Error('No templates available');
    }

    this.logger.log(
      `✅ Selected template: ${best.template.name} (score: ${best.score}/100)`,
    );

    // Find matched keywords
    const matchedKeywords = best.template.matchKeywords.filter((kw) =>
      searchText.includes(kw.toLowerCase()),
    );

    // Find auto-detected parameters
    const foundParameters = best.template.parameters
      .filter((param) =>
        analysis.features.some(
          (feature) =>
            feature.toLowerCase().includes(param.key.toLowerCase()) ||
            param.key.toLowerCase().includes(feature.toLowerCase()),
        ),
      )
      .map((p) => p.key);

    return {
      templateId: best.template.id,
      matchScore: best.score,
      matchedKeywords,
      foundParameters,
    };
  }

  /**
   * Calculate match score between template and analysis.
   *
   * Scoring weights:
   *   - detectedType match (40%): strongest signal — if the AI says "ERC20",
   *     templates whose ID/category/tags match "erc20" get a massive boost.
   *   - Keyword matching (35%): keywords from the full search text.
   *   - Feature matching (15%): features detected by AI.
   *   - Complexity bonus (10%): prefer matching complexity level.
   */
  private calculateMatchScore(
    template: SmartContractTemplate,
    searchText: string,
    analysis: AnalysisResponse,
    detectedType: string,
  ): number {
    let score = 0;

    // ── 1. detectedType direct match (40 pts) ──────────────
    // This is the strongest signal: the AI explicitly said what the user wants.
    // We match detectedType against template id, category, tags and keywords.
    if (detectedType) {
      const typeNorm = detectedType.replace(/[^a-z0-9]/g, '');  // "erc20" "erc721" "nft" "dao" etc.
      const templateId = template.id.toLowerCase().replace(/[^a-z0-9]/g, '');
      const templateTags = template.tags.map((t) => t.toLowerCase());
      const templateCategory = template.category.toLowerCase();

      // Exact or partial match on template ID (e.g., "erc20" matches "erc20basic")
      if (templateId.includes(typeNorm)) {
        score += 40;
      }
      // Or match on category (e.g., detectedType "token" matches category "token")
      else if (templateCategory === typeNorm || templateCategory.includes(typeNorm) || typeNorm.includes(templateCategory)) {
        score += 30;
      }
      // Or match on tags
      else if (templateTags.some((tag) => tag.includes(typeNorm) || typeNorm.includes(tag))) {
        score += 25;
      }
      // Or match on matchKeywords (e.g., detectedType "wallet" matches keyword "wallet")
      else if (template.matchKeywords.some((kw) => {
        const kwNorm = kw.toLowerCase().replace(/[^a-z0-9]/g, '');
        return kwNorm.includes(typeNorm) || typeNorm.includes(kwNorm);
      })) {
        score += 20;
      }
    }

    // ── 2. Keyword matching (35 pts) ────────────────────────
    const matchedKeywords = template.matchKeywords.filter((kw) =>
      searchText.includes(kw.toLowerCase()),
    );
    score += (matchedKeywords.length / Math.max(template.matchKeywords.length, 1)) * 35;

    // ── 3. Feature matching (15 pts) ────────────────────────
    const matchedFeatures = template.relatedFeatures.filter((feature) =>
      analysis.features.some((f) => f.toLowerCase().includes(feature.toLowerCase())),
    );
    score += (matchedFeatures.length / Math.max(template.relatedFeatures.length, 1)) * 15;

    // ── 4. Complexity bonus (10 pts) ────────────────────────
    if (analysis.confidenceScore > 80) {
      if (template.complexity === 'beginner') score += 10;
      else if (template.complexity === 'intermediate') score += 5;
    } else if (analysis.confidenceScore > 60) {
      if (template.complexity === 'intermediate') score += 10;
      else if (template.complexity === 'beginner') score += 5;
    } else {
      if (template.complexity === 'beginner') score += 10;
    }

    return Math.min(score, 100);
  }

  /**
   * Fill template with user parameters.
   * After replacing provided params, fills any remaining {{placeholders}} with template defaults.
   */
  fillTemplate(templateId: string, parameters: Record<string, any>): string {
    const template = this.getTemplateById(templateId);
    if (!template) {
      throw new Error(`Template ${templateId} not found`);
    }

    let code = template.baseCode;

    // Step 1: Replace all {{key}} placeholders with user-provided values
    for (const [key, value] of Object.entries(parameters)) {
      const regex = new RegExp(`\\{\\{${key}\\}\\}`, 'g');
      code = code.replace(regex, String(value));
    }

    // Step 2: Fill remaining {{placeholders}} with template default values
    const remainingPlaceholders = code.match(/\{\{(\w+)\}\}/g);
    if (remainingPlaceholders && template.parameters) {
      for (const placeholder of remainingPlaceholders) {
        const paramName = placeholder.replace(/\{\{|\}\}/g, '');
        const paramDef = template.parameters.find((p: any) => p.key === paramName);
        if (paramDef && paramDef.defaultValue !== undefined) {
          const regex = new RegExp(`\\{\\{${paramName}\\}\\}`, 'g');
          code = code.replace(regex, String(paramDef.defaultValue));
        } else {
          // Smart defaults for common parameter names
          const smartDefaults: Record<string, string> = {
            contractName: template.name.replace(/[\s-]+/g, ''),
            name: template.name.replace(/[\s-]+/g, ''),
            symbol: template.name.substring(0, 3).toUpperCase(),
            initialSupply: '1000000',
            maxSupply: '10000000',
            ticketPrice: '0.01',
            maxTickets: '10',
            initialOwner: '0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266',
            minDeposit: '0.1',
            maxDeposit: '100',
            duration: '86400',
            goal: '100',
            rewardRate: '100',
            fee: '250',
            feeBps: '250',
            decimals: '18',
            baseUri: 'https://api.example.com/metadata/',
            maxMintPerTx: '10',
            mintPrice: '0.05',
            quorum: '51',
            votingPeriod: '3',
            proposalThreshold: '1000',
          };
          if (smartDefaults[paramName]) {
            const regex = new RegExp(`\\{\\{${paramName}\\}\\}`, 'g');
            code = code.replace(regex, smartDefaults[paramName]);
          }
        }
      }
    }

    return code;
  }

  /**
   * Advanced fill — applies enabled features, custom events, and license/compiler options
   */
  fillTemplateAdvanced(
    templateId: string,
    parameters: Record<string, any>,
    enabledFeatures: string[] = [],
    customEvents: string[] = [],
    options: {
      license?: string;
      solcVersion?: string;
      optimizerRuns?: number;
      natspec?: boolean;
    } = {},
  ): { code: string; imports: string[]; warnings: string[] } {
    const template = this.getTemplateById(templateId);
    if (!template) {
      throw new Error(`Template ${templateId} not found`);
    }

    const warnings: string[] = [];
    const features = template.features || [];
    const selectedFeatures = features.filter((f) => enabledFeatures.includes(f.id));

    // Validate feature compatibility
    for (const feat of selectedFeatures) {
      if (feat.incompatibleWith) {
        for (const incomp of feat.incompatibleWith) {
          if (enabledFeatures.includes(incomp)) {
            const other = features.find((f) => f.id === incomp);
            warnings.push(
              `⚠️ "${feat.name}" is incompatible with "${other?.name || incomp}". Skipping "${feat.name}".`,
            );
          }
        }
      }
      if (feat.requires) {
        for (const req of feat.requires) {
          if (!enabledFeatures.includes(req)) {
            const reqFeat = features.find((f) => f.id === req);
            warnings.push(
              `⚠️ "${feat.name}" requires "${reqFeat?.name || req}" — auto-enabling.`,
            );
            if (!enabledFeatures.includes(req)) {
              enabledFeatures.push(req);
            }
          }
        }
      }
    }

    // Re-resolve after auto-enabling
    const finalFeatures = features.filter((f) => enabledFeatures.includes(f.id));

    // Collect all imports
    const allImports = [...template.imports];
    for (const feat of finalFeatures) {
      for (const imp of feat.imports) {
        if (!allImports.includes(imp)) {
          allImports.push(imp);
        }
      }
    }

    // Build import block
    let importBlock = allImports
      .map((imp) => `import "${imp}";`)
      .join('\n');

    // Build inheritance list
    const baseInheritances = this.extractInheritances(template.baseCode);
    const extraInheritances: string[] = [];
    for (const feat of finalFeatures) {
      for (const inh of feat.inheritances) {
        if (!baseInheritances.includes(inh) && !extraInheritances.includes(inh)) {
          extraInheritances.push(inh);
        }
      }
    }

    // Build constructor insertions
    const constructorInserts = finalFeatures
      .filter((f) => f.constructorCode)
      .map((f) => `        ${f.constructorCode}`)
      .join('\n');

    // Build body insertions
    const bodyInserts = finalFeatures
      .map((f) => {
        const lines = [
          `\n    // ── ${f.name} ──`,
          f.bodyCode,
        ];
        if (f.securityNotes) {
          lines.splice(1, 0, `    // Security: ${f.securityNotes}`);
        }
        return lines.join('\n');
      })
      .join('\n');

    // Build custom events
    const selectedEvents = (template.customEvents || []).filter((e) =>
      customEvents.includes(e.id),
    );
    const eventDecls = selectedEvents
      .map((e) => {
        const params = e.parameters
          .map((p) => `${p.type}${p.indexed ? ' indexed' : ''} ${p.name}`)
          .join(', ');
        return `    event ${e.name}(${params});`;
      })
      .join('\n');

    // License & pragma
    const license = options.license || 'MIT';
    const solcVersion = options.solcVersion || '^0.8.20';
    const natspec = options.natspec !== false;

    // Build the final code
    let code = template.baseCode;

    // Replace parameters
    for (const [key, value] of Object.entries(parameters)) {
      const regex = new RegExp(`{{${key}}}`, 'g');
      code = code.replace(regex, String(value));
    }

    // Also fill feature parameters
    for (const feat of finalFeatures) {
      if (feat.parameters) {
        for (const param of feat.parameters) {
          const val = parameters[param.key];
          if (val !== undefined) {
            const regex = new RegExp(`{{${param.key}}}`, 'g');
            code = code.replace(regex, String(val));
          }
        }
      }
    }

    // Inject extra inheritances into contract declaration
    if (extraInheritances.length > 0) {
      const isPattern = /\bcontract\s+\w+\s+is\s+([^{]+)\{/;
      const match = code.match(isPattern);
      if (match) {
        const newIs = `${match[1].trim()}, ${extraInheritances.join(', ')} {`;
        code = code.replace(isPattern, `contract ${this.extractContractName(code)} is ${newIs}`);
      }
    }

    // Inject constructor code before closing brace of constructor
    if (constructorInserts) {
      const constructorEnd = this.findConstructorEnd(code);
      if (constructorEnd >= 0) {
        code =
          code.slice(0, constructorEnd) +
          '\n' + constructorInserts + '\n    ' +
          code.slice(constructorEnd);
      }
    }

    // Inject body code before the last closing brace
    const lastBrace = code.lastIndexOf('}');
    if (lastBrace >= 0) {
      let injection = '';
      if (eventDecls) injection += '\n' + eventDecls + '\n';
      if (bodyInserts) injection += bodyInserts + '\n';
      code = code.slice(0, lastBrace) + injection + code.slice(lastBrace);
    }

    // Replace the import section in code
    const importRegex = /import\s+"[^"]+";(\n)?/g;
    const firstImport = code.indexOf('import ');
    let lastImportEnd = 0;
    let m: RegExpExecArray | null;
    while ((m = importRegex.exec(code)) !== null) {
      lastImportEnd = m.index + m[0].length;
    }
    if (firstImport >= 0 && lastImportEnd > 0) {
      code = code.slice(0, firstImport) + importBlock + '\n' + code.slice(lastImportEnd);
    }

    // Replace license & pragma
    code = code.replace(
      /\/\/ SPDX-License-Identifier: \w+/,
      `// SPDX-License-Identifier: ${license}`,
    );
    code = code.replace(
      /pragma solidity [^;]+;/,
      `pragma solidity ${solcVersion};`,
    );

    // Add NatSpec if enabled
    if (natspec) {
      const contractMatch = code.match(/contract\s+(\w+)/);
      if (contractMatch) {
        const natspecBlock = `/// @title ${contractMatch[1]}\n/// @notice Auto-generated by PromptChain\n/// @dev Generated with features: ${finalFeatures.map((f) => f.name).join(', ') || 'none'}\n`;
        code = code.replace(
          /contract\s+/,
          natspecBlock + 'contract ',
        );
      }
    }

    // Add optimizer comment
    if (options.optimizerRuns) {
      const pragmaEnd = code.indexOf(';') + 1;
      code =
        code.slice(0, pragmaEnd) +
        `\n// Optimizer: ${options.optimizerRuns} runs` +
        code.slice(pragmaEnd);
    }

    return { code, imports: allImports, warnings };
  }

  private extractInheritances(code: string): string[] {
    const match = code.match(/\bcontract\s+\w+\s+is\s+([^{]+)\{/);
    if (!match) return [];
    return match[1].split(',').map((s) => s.trim());
  }

  private extractContractName(code: string): string {
    const match = code.match(/\bcontract\s+(\w+)/);
    return match ? match[1] : 'Contract';
  }

  private findConstructorEnd(code: string): number {
    const constructorStart = code.indexOf('constructor(');
    if (constructorStart < 0) return -1;
    let depth = 0;
    let inBody = false;
    for (let i = constructorStart; i < code.length; i++) {
      if (code[i] === '{') {
        depth++;
        inBody = true;
      }
      if (code[i] === '}') {
        depth--;
        if (inBody && depth === 0) return i;
      }
    }
    return -1;
  }

  /**
   * Get template with filled parameters
   */
  getTemplateWithCode(templateId: string, parameters: Record<string, any>): {
    template: SmartContractTemplate;
    filledCode: string;
  } {
    const template = this.getTemplateById(templateId);
    if (!template) {
      throw new Error(`Template ${templateId} not found`);
    }

    const filledCode = this.fillTemplate(templateId, parameters);

    return { template, filledCode };
  }
}
