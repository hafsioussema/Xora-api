import { Injectable, Logger } from '@nestjs/common';
import { SmartContractTemplate, TemplateSelectionResult } from './template.interface';
import { AnalysisResponse } from '../analysis/analysis.service';

// Import templates directly
import * as erc20BasicTemplate from './templates/erc20-basic.template.json';
import * as erc20BurnableTemplate from './templates/erc20-burnable.template.json';
import * as erc721NftTemplate from './templates/erc721-nft.template.json';
import * as daoGovernanceTemplate from './templates/dao-governance.template.json';
import * as votingSimpleTemplate from './templates/voting-simple.template.json';
import * as multiSigWalletTemplate from './templates/multi-sig-wallet.template.json';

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
        erc20BasicTemplate as SmartContractTemplate,
        erc20BurnableTemplate as SmartContractTemplate,
        erc721NftTemplate as SmartContractTemplate,
        daoGovernanceTemplate as SmartContractTemplate,
        votingSimpleTemplate as SmartContractTemplate,
        multiSigWalletTemplate as SmartContractTemplate,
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

    const searchText = `${analysis.detectedType} ${analysis.summary} ${analysis.features.join(' ')}`.toLowerCase();

    this.logger.debug(
      `🔍 Selecting template from ${this.templates.length} templates`,
    );
    this.logger.debug(`Search text: "${searchText}"`);

    // Score each template
    const scores = this.templates.map((template) => {
      const score = this.calculateMatchScore(template, searchText, analysis);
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
   * Calculate match score between template and analysis
   */
  private calculateMatchScore(
    template: SmartContractTemplate,
    searchText: string,
    analysis: AnalysisResponse,
  ): number {
    let score = 0;

    // Keyword matching (60%)
    const matchedKeywords = template.matchKeywords.filter((kw) =>
      searchText.includes(kw.toLowerCase()),
    );
    score += (matchedKeywords.length / Math.max(template.matchKeywords.length, 1)) * 60;

    // Feature matching (30%)
    const matchedFeatures = template.relatedFeatures.filter((feature) =>
      analysis.features.some((f) => f.toLowerCase().includes(feature.toLowerCase())),
    );
    score += (matchedFeatures.length / Math.max(template.relatedFeatures.length, 1)) * 30;

    // Complexity bonus (10%)
    // Prefer templates matching the complexity level
    if (analysis.confidenceScore > 80) {
      if (template.complexity === 'advanced') score += 10;
    } else if (analysis.confidenceScore > 60) {
      if (template.complexity === 'intermediate') score += 10;
      else if (template.complexity === 'beginner') score += 5;
    } else {
      if (template.complexity === 'beginner') score += 10;
    }

    return Math.min(score, 100);
  }

  /**
   * Fill template with user parameters
   */
  fillTemplate(templateId: string, parameters: Record<string, any>): string {
    const template = this.getTemplateById(templateId);
    if (!template) {
      throw new Error(`Template ${templateId} not found`);
    }

    let code = template.baseCode;

    // Replace all {{key}} placeholders with values
    for (const [key, value] of Object.entries(parameters)) {
      const regex = new RegExp(`{{${key}}}`, 'g');
      code = code.replace(regex, String(value));
    }

    return code;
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
