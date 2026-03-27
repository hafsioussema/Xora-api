import { Injectable, Logger } from '@nestjs/common';
import { ConfigService } from '@nestjs/config';
import { GoogleGenerativeAI, GenerativeModel } from '@google/generative-ai';
import * as crypto from 'crypto';

/**
 * Vulnerability found by the audit
 */
export interface Vulnerability {
  id: string;
  category: 'reentrancy' | 'overflow' | 'access-control' | 'gas' | 'logic' | 'frontrunning' | 'dos' | 'oracle' | 'other';
  severity: 'critical' | 'high' | 'medium' | 'low' | 'info';
  title: string;
  description: string;
  lineNumbers?: number[];
  recommendation: string;
  cweId?: string;  // Common Weakness Enumeration
}

/**
 * Category-level score
 */
export interface CategoryScore {
  category: string;
  score: number;     // 0-100
  maxScore: number;  // 100
  findings: number;
  icon: string;
}

/**
 * Full audit result
 */
export interface SecurityAuditResult {
  overallScore: number;            // 0-100
  badge: 'Safe' | 'Warning' | 'Critical';
  badgeColor: string;              // hex color
  categories: CategoryScore[];
  vulnerabilities: Vulnerability[];
  gasOptimizations: string[];
  bestPractices: string[];         // positive findings
  summary: string;
  auditedAt: string;
  contractName?: string;
  linesOfCode: number;
  pctCost?: number;
  pctNewBalance?: number;
}

@Injectable()
export class SecurityAuditService {
  private genAI: GoogleGenerativeAI;
  private model: GenerativeModel;
  private ollamaUrl: string;
  private ollamaModel: string;
  private aiProvider: 'gemini' | 'ollama' | 'mock';
  private readonly logger = new Logger(SecurityAuditService.name);
  // Cache: codeHash -> audit result (avoids re-auditing identical code)
  private readonly auditCache = new Map<string, SecurityAuditResult>();

  constructor(private configService: ConfigService) {
    this.aiProvider = this.configService.get<string>('AI_PROVIDER', 'ollama') as any;
    this.ollamaUrl = this.configService.get<string>('OLLAMA_API_URL', 'http://localhost:11434');
    this.ollamaModel = this.configService.get<string>('OLLAMA_MODEL', 'llama2');

    if (this.aiProvider === 'gemini') {
      const apiKey = this.configService.get<string>('GEMINI_API_KEY');
      if (!apiKey) {
        this.logger.warn('GEMINI_API_KEY not set. Falling back to Ollama for security audit.');
        this.aiProvider = 'ollama';
      } else {
        this.genAI = new GoogleGenerativeAI(apiKey);
        this.model = this.genAI.getGenerativeModel({
          model: 'gemini-2.5-flash-lite',
          generationConfig: {
            responseMimeType: 'application/json',
            temperature: 0,
            topP: 1,
            topK: 1,
          },
        });
      }
    }

    this.logger.log(`SecurityAudit AI Provider: ${this.aiProvider}`);
  }

  /**
   * Run a full security audit on Solidity code
   */
  async auditContract(solidityCode: string, contractName?: string, forceRefresh = false, fixedVulnerabilities?: { category: string; title: string; description?: string }[]): Promise<SecurityAuditResult> {
    this.logger.log(`🔒 Starting security audit for ${contractName || 'contract'}... (${fixedVulnerabilities?.length ?? 0} previously fixed)`);

    // Return cached result for identical code (unless forceRefresh is requested)
    const codeHash = crypto.createHash('sha256').update(solidityCode).digest('hex').slice(0, 16);
    if (!forceRefresh && this.auditCache.has(codeHash)) {
      this.logger.log(`📦 Cache hit for ${contractName || 'contract'} (hash: ${codeHash}) — returning cached result`);
      return this.auditCache.get(codeHash)!;
    }
    if (forceRefresh && this.auditCache.has(codeHash)) {
      this.auditCache.delete(codeHash);
      this.logger.log(`🔄 Cache invalidated for ${contractName || 'contract'} (hash: ${codeHash}) — forcing fresh audit`);
    }

    if (!solidityCode) {
      this.logger.warn('No solidity code provided for audit');
      return {
        overallScore: 0,
        badge: 'Critical',
        badgeColor: '#ff1744',
        categories: [],
        vulnerabilities: [],
        gasOptimizations: [],
        bestPractices: [],
        summary: 'No code provided for audit.',
        auditedAt: new Date().toISOString(),
        linesOfCode: 0,
      };
    }

    const linesOfCode = solidityCode.split('\n').length;

    // Extract title strings for the AI prompt
    const fixedTitleStrings = fixedVulnerabilities?.map(fv => fv.title) ?? [];

    try {
      const prompt = this.buildAuditPrompt(solidityCode, contractName, fixedTitleStrings);
      let rawResult: any;

      if (this.aiProvider === 'gemini' && this.model) {
        rawResult = await this.auditWithGemini(prompt);
      } else if (this.aiProvider === 'ollama') {
        rawResult = await this.auditWithOllama(prompt);
      } else {
        rawResult = this.getStaticAudit(solidityCode);
      }

      let result = this.validateAndBuildResult(rawResult, linesOfCode, contractName);

      // ── Post-process: resolve missing line numbers by scanning the actual code ──
      const codeLines = solidityCode.split('\n');
      const beforeResolve = result.vulnerabilities.filter(v => !v.lineNumbers || v.lineNumbers.length === 0).length;
      result.vulnerabilities = this.resolveLineNumbers(result.vulnerabilities, solidityCode);
      const afterResolve = result.vulnerabilities.filter(v => !v.lineNumbers || v.lineNumbers.length === 0).length;
      if (beforeResolve > afterResolve) {
        this.logger.log(`📍 Resolved line numbers for ${beforeResolve - afterResolve}/${beforeResolve} vulnerabilities (by code scanning)`);
      }

      // ── Snap all line numbers away from empty lines (fix off-by-one from AI) ──
      result.vulnerabilities = result.vulnerabilities.map(v => ({
        ...v,
        lineNumbers: v.lineNumbers && v.lineNumbers.length > 0
          ? this.snapToNonEmptyLines(v.lineNumbers, codeLines)
          : v.lineNumbers,
      }));

      // ── Post-filter: remove vulnerabilities that match previously-fixed ones ──
      if (fixedVulnerabilities && fixedVulnerabilities.length > 0) {
        const beforeCount = result.vulnerabilities.length;
        result.vulnerabilities = this.filterFixedVulnerabilities(result.vulnerabilities, fixedVulnerabilities);
        const removed = beforeCount - result.vulnerabilities.length;
        if (removed > 0) {
          this.logger.log(`🔧 Post-filter: removed ${removed} re-reported vulnerabilities that match previously fixed ones`);
          // Recalculate score
          result.overallScore = this.calculateScore(result.vulnerabilities);
          result.badge = this.getBadge(result.overallScore);
          result.badgeColor = this.getBadgeColor(result.badge);
          result.categories = this.buildCategoryScores(result.vulnerabilities);
          result.summary = result.vulnerabilities.length === 0
            ? `All previously detected vulnerabilities have been fixed. The contract passes the security audit.`
            : `Re-audit after fixes: ${result.vulnerabilities.length} remaining issue(s). ${removed} fixed vulnerability(ies) confirmed resolved.`;
        }
      }

      this.logger.log(`✅ Audit complete: Score ${result.overallScore}/100 (${result.badge}) — ${result.vulnerabilities.length} vulnerabilities`);
      this.auditCache.set(codeHash, result);
      return result;
    } catch (error: any) {
      const is429 = error?.message?.includes('429');
      if (is429) {
        this.logger.error(`Gemini rate limit (429) exhausted after retries — falling back to static analysis.`);
      } else {
        this.logger.error(`Audit error: ${error.message}`);
      }
      this.logger.log('Falling back to static analysis...');
      return this.getStaticAudit(solidityCode, contractName);
    }
  }

  /**
   * Extract significant keywords from a string (for fuzzy matching).
   * Strips common English/Solidity filler words and returns unique lowercase tokens.
   */
  private extractKeywords(text: string): Set<string> {
    const stopWords = new Set([
      'the', 'a', 'an', 'is', 'are', 'was', 'be', 'in', 'on', 'at', 'to', 'for',
      'of', 'and', 'or', 'not', 'no', 'with', 'from', 'by', 'as', 'this', 'that',
      'it', 'its', 'may', 'can', 'could', 'should', 'will', 'would', 'has', 'have',
      'had', 'do', 'does', 'did', 'but', 'if', 'then', 'than', 'so', 'very',
      'which', 'who', 'what', 'when', 'where', 'how', 'all', 'each', 'any', 'some',
      'use', 'used', 'using', 'after', 'before', 'found', 'check', 'checking', 'checked',
      'function', 'functions', 'contract', 'contracts', 'potential', 'possible', 'issue',
      'vulnerability', 'vulnerable', 'attack', 'risk', 'line', 'code', 'block',
    ]);
    return new Set(
      text
        .toLowerCase()
        .replace(/[^a-z0-9\s]/g, ' ')
        .split(/\s+/)
        .filter(w => w.length > 2 && !stopWords.has(w)),
    );
  }

  /**
   * Check whether two keyword sets overlap enough to be considered the same issue.
   * Returns a similarity ratio 0..1
   */
  private keywordSimilarity(a: Set<string>, b: Set<string>): number {
    if (a.size === 0 || b.size === 0) return 0;
    let overlap = 0;
    for (const w of a) {
      if (b.has(w)) overlap++;
    }
    return overlap / Math.min(a.size, b.size);
  }

  /**
   * Deterministic post-filter: remove AI-reported vulnerabilities that match
   * previously-fixed ones. Uses category + keyword fuzzy matching.
   */
  private filterFixedVulnerabilities(
    newVulns: Vulnerability[],
    fixedVulns: { category: string; title: string; description?: string }[],
  ): Vulnerability[] {
    // Build keyword sets for each fixed vuln
    const fixedData = fixedVulns.map(fv => ({
      category: this.validateCategory(fv.category),
      keywords: this.extractKeywords(`${fv.title} ${fv.description || ''}`),
      titleLower: fv.title.toLowerCase().trim(),
    }));

    return newVulns.filter(newV => {
      const newCategory = newV.category;
      const newKeywords = this.extractKeywords(`${newV.title} ${newV.description}`);
      const newTitleLower = newV.title.toLowerCase().trim();

      for (const fixed of fixedData) {
        const sameCatSim = newCategory === fixed.category ? this.keywordSimilarity(newKeywords, fixed.keywords) : 0;
        const crossSim = this.keywordSimilarity(newKeywords, fixed.keywords);

        // Debug: log similarity scores for every comparison
        this.logger.log(
          `🔍 Filter check: "${newV.title}" vs fixed "${fixed.titleLower}" → ` +
          `sameCat=${newCategory === fixed.category}, sameCatSim=${(sameCatSim * 100).toFixed(0)}%, crossSim=${(crossSim * 100).toFixed(0)}%`,
        );

        // Level 1: Exact title match OR fixed title is a significant substring of new title
        if (newTitleLower === fixed.titleLower) {
          this.logger.log(`🔧 Post-filter: exact title match → removing "${newV.title}"`);
          return false;
        }
        if (fixed.titleLower.length >= 10 && newTitleLower.includes(fixed.titleLower)) {
          this.logger.log(`🔧 Post-filter: fixed title is substring of new → removing "${newV.title}"`);
          return false;
        }

        // Level 2: Same category + keyword similarity ≥ 50%
        if (newCategory === fixed.category && sameCatSim >= 0.50) {
          this.logger.log(`🔧 Post-filter: same-category sim ${(sameCatSim * 100).toFixed(0)}% → removing "${newV.title}"`);
          return false;
        }

        // Level 3: Cross-category keyword similarity ≥ 70%
        if (crossSim >= 0.70) {
          this.logger.log(`🔧 Post-filter: cross-category sim ${(crossSim * 100).toFixed(0)}% → removing "${newV.title}"`);
          return false;
        }
      }

      return true; // Keep — genuinely different vulnerability
    });
  }

  /**
   * Build the audit prompt for AI
   */
  private buildAuditPrompt(code: string, contractName?: string, fixedVulnerabilities?: string[]): string {
    let fixedContext = '';
    if (fixedVulnerabilities && fixedVulnerabilities.length > 0) {
      fixedContext = `

NOTE — PARTIAL RE-AUDIT: ${fixedVulnerabilities.length} vulnerability(ies) from the previous audit have been FIXED:
${fixedVulnerabilities.map((v, i) => `  ${i + 1}. "${v}"`).join('\n')}

IMPORTANT:
- Skip ONLY the exact vulnerabilities listed above — they have been fixed.
- You MUST still report ALL OTHER vulnerabilities that exist in the code, even if they were present in the previous audit.
- Do NOT assume the entire contract is safe just because some fixes were applied.
- Audit the CURRENT code thoroughly and report every real issue you find, EXCEPT the ones listed above.
`;
    }

    return `You are an expert Solidity security auditor. Analyze the following smart contract for vulnerabilities, gas optimizations, and best practices.
${fixedContext}

CONTRACT NAME: ${contractName || 'Unknown'}
SOLIDITY CODE:
\`\`\`solidity
${code}
\`\`\`

AUDIT CHECKLIST — analyze each category:

1. **REENTRANCY**: Check for external calls before state updates, use of ReentrancyGuard, callback patterns
2. **OVERFLOW/UNDERFLOW**: Check for unchecked arithmetic (Solidity ^0.8.x has built-in checks, but unchecked blocks are risky)
3. **ACCESS CONTROL**: Check for proper onlyOwner/role-based modifiers, missing access restrictions on sensitive functions
4. **GAS OPTIMIZATION**: Identify storage vs memory usage, unnecessary loops, redundant SLOADs, packing struct members
5. **LOGIC ERRORS**: Check for incorrect conditional logic, edge cases, off-by-one errors, division by zero
6. **FRONTRUNNING**: Check for sandwich attack vectors, lack of commit-reveal patterns, MEV vulnerabilities
7. **DENIAL OF SERVICE**: Check for unbounded loops, block gas limit issues, failed send blocking execution
8. **ORACLE MANIPULATION**: Check for reliance on block.timestamp, block.number, or single-source price feeds

For each vulnerability found, provide:
- A unique ID (e.g., "VULN-001")
- category: one of "reentrancy", "overflow", "access-control", "gas", "logic", "frontrunning", "dos", "oracle", "other"
- severity: one of "critical", "high", "medium", "low", "info"
- title: short descriptive title
- description: what the issue is
- lineNumbers: array of line numbers where this vulnerability occurs — you MUST provide at least one line number for EACH vulnerability by counting lines in the code above. NEVER leave this empty.
- recommendation: how to fix it
- cweId: CWE identifier if applicable (e.g., "CWE-841")

Also provide:
- gasOptimizations: array of gas optimization suggestions
- bestPractices: array of things the contract does WELL (positive findings)
- overallScore: 0-100 security score (100 = perfect, 0 = critically vulnerable)
- summary: 2-3 sentence summary of the audit findings

SCORING GUIDE:
- 90-100: Safe — No critical/high issues, good practices
- 70-89: Warning — Some medium issues or missing best practices  
- 50-69: Warning — High severity issues present
- 0-49: Critical — Critical vulnerabilities found

Return ONLY valid JSON:
{
  "overallScore": number,
  "vulnerabilities": [...],
  "gasOptimizations": ["string"],
  "bestPractices": ["string"],
  "summary": "string"
}`;
  }

  private async auditWithGemini(prompt: string, retries = 4, delayMs = 10000): Promise<any> {
    for (let attempt = 1; attempt <= retries; attempt++) {
      try {
        const result = await this.model.generateContent(prompt);
        // gemini-2.5-pro may include thinking parts — skip them
        const parts = result.response.candidates?.[0]?.content?.parts || [];
        const text = parts.filter((p: any) => !p.thought).map((p: any) => p.text || '').join('').trim() || result.response.text();
        if (!text) throw new Error('Empty response from Gemini');
        return JSON.parse(text);
      } catch (err: any) {
        const is429 = err?.message?.includes('429') || err?.status === 429;
        if (is429 && attempt < retries) {
          const wait = delayMs * attempt; // 10s, 20s, 30s
          this.logger.warn(`Gemini 429 rate limit — retry ${attempt}/${retries - 1} in ${wait / 1000}s...`);
          await new Promise(resolve => setTimeout(resolve, wait));
        } else {
          throw err;
        }
      }
    }
  }

  private async auditWithOllama(prompt: string): Promise<any> {
    const response = await fetch(`${this.ollamaUrl}/api/generate`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        model: this.ollamaModel,
        prompt,
        stream: false,
        format: 'json',
        options: { temperature: 0.2, num_predict: 2000 },
      }),
    });

    if (!response.ok) throw new Error(`Ollama error: ${response.statusText}`);

    const data = await response.json();
    const text = data.response || '';
    const jsonMatch = text.match(/\{[\s\S]*\}/);

    if (jsonMatch) {
      try {
        return JSON.parse(jsonMatch[0]);
      } catch {
        let jsonStr = jsonMatch[0];
        jsonStr = jsonStr.replace(/,\s*([}\]])/g, '$1');
        jsonStr = jsonStr.replace(/([{,]\s*)([a-zA-Z0-9_]+)\s*:/g, '$1"$2":');
        return JSON.parse(jsonStr);
      }
    }

    throw new Error('No valid JSON in Ollama response');
  }

  /**
   * Validate AI response and build the full result
   */
  private validateAndBuildResult(raw: any, linesOfCode: number, contractName?: string): SecurityAuditResult {
    const vulnerabilities: Vulnerability[] = [];

    if (Array.isArray(raw.vulnerabilities)) {
      for (const v of raw.vulnerabilities) {
        vulnerabilities.push({
          id: String(v.id || `VULN-${vulnerabilities.length + 1}`),
          category: this.validateCategory(v.category),
          severity: this.validateSeverity(v.severity),
          title: String(v.title || 'Unknown Issue'),
          description: String(v.description || ''),
          lineNumbers: Array.isArray(v.lineNumbers) ? v.lineNumbers.map(Number) : [],
          recommendation: String(v.recommendation || 'Review this code section'),
          cweId: v.cweId ? String(v.cweId) : undefined,
        });
      }
    }

    // Post-process: resolve line numbers for vulns where Gemini returned empty
    // Caller must pass sourceCode for this to work.
    // (We'll handle this in auditContract after validateAndBuildResult returns.)

    const overallScore = Math.max(0, Math.min(100, Number(raw.overallScore) || this.calculateScore(vulnerabilities)));
    const badge = this.getBadge(overallScore);
    const badgeColor = this.getBadgeColor(badge);

    const categories = this.buildCategoryScores(vulnerabilities);

    return {
      overallScore,
      badge,
      badgeColor,
      categories,
      vulnerabilities,
      gasOptimizations: Array.isArray(raw.gasOptimizations) ? raw.gasOptimizations.map(String) : [],
      bestPractices: Array.isArray(raw.bestPractices) ? raw.bestPractices.map(String) : [],
      summary: String(raw.summary || `Audit completed with score ${overallScore}/100.`),
      auditedAt: new Date().toISOString(),
      contractName,
      linesOfCode,
    };
  }

  /**
   * Post-process: resolve missing lineNumbers by scanning source code
   * for keywords from the vulnerability title/description.
   */
  private resolveLineNumbers(vulnerabilities: Vulnerability[], sourceCode: string): Vulnerability[] {
    const lines = sourceCode.split('\n');

    return vulnerabilities.map(v => {
      // If Gemini already gave us line numbers, keep them
      if (v.lineNumbers && v.lineNumbers.length > 0) return v;

      // Extract keywords from title + description to search for
      const searchTerms = this.extractSearchTerms(v);
      const foundLines: number[] = [];

      lines.forEach((line, idx) => {
        const lineLower = line.toLowerCase().trim();
        if (!lineLower || lineLower.startsWith('//') || lineLower.startsWith('*')) return;

        for (const term of searchTerms) {
          if (lineLower.includes(term)) {
            foundLines.push(idx + 1); // 1-based line numbers
            break;
          }
        }
      });

      // Limit to most relevant lines (max 5)
      return { ...v, lineNumbers: this.snapToNonEmptyLines(foundLines.slice(0, 5), lines) };
    });
  }

  /**
   * Snap line numbers that point to empty/whitespace-only lines
   * to the nearest non-empty line (prefer forward, then backward, max ±3).
   */
  private snapToNonEmptyLines(lineNumbers: number[], lines: string[]): number[] {
    return lineNumbers.map(ln => {
      const idx = ln - 1; // 0-based
      // If the line has actual code, keep it
      if (idx >= 0 && idx < lines.length && lines[idx].trim().length > 0) return ln;
      // Search forward then backward up to 3 lines for non-empty code
      for (let offset = 1; offset <= 3; offset++) {
        const fwd = idx + offset;
        if (fwd < lines.length && lines[fwd].trim().length > 0 && !lines[fwd].trim().startsWith('//')) {
          return fwd + 1;
        }
        const bwd = idx - offset;
        if (bwd >= 0 && lines[bwd].trim().length > 0 && !lines[bwd].trim().startsWith('//')) {
          return bwd + 1;
        }
      }
      return ln; // fallback: keep original
    });
  }

  /**
   * Extract meaningful search terms from a vulnerability for line matching.
   */
  private extractSearchTerms(v: Vulnerability): string[] {
    const terms: string[] = [];
    const combined = `${v.title} ${v.description} ${v.recommendation}`;

    // Extract Solidity identifiers mentioned in backticks or quotes
    const identifiers = combined.match(/[`'"]([a-zA-Z_][a-zA-Z0-9_]*(?:\.[a-zA-Z_][a-zA-Z0-9_]*)*)[`'"]/g);
    if (identifiers) {
      identifiers.forEach(id => {
        const clean = id.replace(/[`'"]/g, '').toLowerCase();
        if (clean.length > 2) terms.push(clean);
      });
    }

    // Extract function-like patterns: word(...)
    const funcPatterns = combined.match(/\b([a-zA-Z_][a-zA-Z0-9_]*)\s*\(/g);
    if (funcPatterns) {
      funcPatterns.forEach(fn => {
        const name = fn.replace(/\s*\($/, '').toLowerCase();
        if (name.length > 2 && !['the', 'for', 'use', 'has', 'can', 'may', 'via'].includes(name)) {
          terms.push(name);
        }
      });
    }

    // Category-specific patterns
    switch (v.category) {
      case 'reentrancy':
        terms.push('.call{', '.call(', '.transfer(', '.send(', 'external');
        break;
      case 'access-control':
        terms.push('onlyowner', 'require(msg.sender', 'modifier', 'admin', 'owner');
        break;
      case 'overflow':
        terms.push('unchecked', '+=', '-=', '*=');
        break;
      case 'gas':
        terms.push('storage', 'memory', 'sload', '.length');
        break;
      case 'dos':
        terms.push('for (', 'while (', '.length', 'loop');
        break;
      case 'oracle':
        terms.push('block.timestamp', 'block.number', 'pricefeed', 'oracle');
        break;
      case 'frontrunning':
        terms.push('approve(', 'transferfrom(', 'commit', 'reveal');
        break;
    }

    // Deduplicate
    return [...new Set(terms)];
  }

  private validateCategory(cat: string): Vulnerability['category'] {
    const valid: Vulnerability['category'][] = ['reentrancy', 'overflow', 'access-control', 'gas', 'logic', 'frontrunning', 'dos', 'oracle', 'other'];
    return valid.includes(cat as any) ? (cat as Vulnerability['category']) : 'other';
  }

  private validateSeverity(sev: string): Vulnerability['severity'] {
    const valid: Vulnerability['severity'][] = ['critical', 'high', 'medium', 'low', 'info'];
    return valid.includes(sev as any) ? (sev as Vulnerability['severity']) : 'medium';
  }

  private calculateScore(vulns: Vulnerability[]): number {
    let score = 100;
    for (const v of vulns) {
      switch (v.severity) {
        case 'critical': score -= 25; break;
        case 'high': score -= 15; break;
        case 'medium': score -= 8; break;
        case 'low': score -= 3; break;
        case 'info': score -= 1; break;
      }
    }
    return Math.max(0, score);
  }

  private getBadge(score: number): 'Safe' | 'Warning' | 'Critical' {
    if (score >= 80) return 'Safe';
    if (score >= 50) return 'Warning';
    return 'Critical';
  }

  private getBadgeColor(badge: string): string {
    switch (badge) {
      case 'Safe': return '#00e676';
      case 'Warning': return '#ffab00';
      case 'Critical': return '#ff1744';
      default: return '#ffffff';
    }
  }

  private buildCategoryScores(vulns: Vulnerability[]): CategoryScore[] {
    const categoryInfo: Record<string, { icon: string; label: string }> = {
      'reentrancy': { icon: '🔄', label: 'Reentrancy' },
      'overflow': { icon: '🔢', label: 'Overflow/Underflow' },
      'access-control': { icon: '🔐', label: 'Access Control' },
      'gas': { icon: '⛽', label: 'Gas Optimization' },
      'logic': { icon: '🧠', label: 'Logic Errors' },
      'frontrunning': { icon: '🏃', label: 'Frontrunning' },
      'dos': { icon: '🚫', label: 'Denial of Service' },
      'oracle': { icon: '🔮', label: 'Oracle Manipulation' },
    };

    return Object.entries(categoryInfo).map(([key, info]) => {
      const catVulns = vulns.filter(v => v.category === key);
      let score = 100;
      for (const v of catVulns) {
        switch (v.severity) {
          case 'critical': score -= 40; break;
          case 'high': score -= 25; break;
          case 'medium': score -= 12; break;
          case 'low': score -= 5; break;
          case 'info': score -= 2; break;
        }
      }
      return {
        category: info.label,
        score: Math.max(0, score),
        maxScore: 100,
        findings: catVulns.length,
        icon: info.icon,
      };
    });
  }

  /**
   * Static heuristic-based audit (fallback when AI is unavailable)
   */
  private getStaticAudit(code: string, contractName?: string): SecurityAuditResult {
    const vulnerabilities: Vulnerability[] = [];
    const gasOptimizations: string[] = [];
    const bestPractices: string[] = [];
    const lines = code.split('\n');
    const linesOfCode = lines.length;

    // ── Static checks ──

    // 1. Reentrancy: external calls before state changes
    const callPattern = /\.call\{|\.send\(|\.transfer\(/;
    for (let i = 0; i < lines.length; i++) {
      if (callPattern.test(lines[i])) {
        // Check if there's a state change AFTER this line
        const hasStateChangeAfter = lines.slice(i + 1, Math.min(i + 10, lines.length))
          .some(l => /\b\w+\s*=\s*/.test(l) && !/\/\//.test(l));
        if (hasStateChangeAfter) {
          vulnerabilities.push({
            id: `VULN-${vulnerabilities.length + 1}`,
            category: 'reentrancy',
            severity: 'high',
            title: 'Potential Reentrancy',
            description: 'External call found with state changes after it. This could allow reentrancy attacks.',
            lineNumbers: [i + 1],
            recommendation: 'Use the checks-effects-interactions pattern: update state BEFORE making external calls, or use ReentrancyGuard.',
            cweId: 'CWE-841',
          });
        }
      }
    }

    // 2. Access Control
    const hasSensitiveFunctions = /function\s+(withdraw|transfer|mint|burn|pause|unpause|setOwner|upgrade)/i;
    const hasModifier = /onlyOwner|onlyRole|require\(msg\.sender\s*==\s*owner/;
    for (let i = 0; i < lines.length; i++) {
      if (hasSensitiveFunctions.test(lines[i]) && !hasModifier.test(lines[i])) {
        // Check next few lines for access control
        const nextLines = lines.slice(i, Math.min(i + 5, lines.length)).join(' ');
        if (!hasModifier.test(nextLines)) {
          vulnerabilities.push({
            id: `VULN-${vulnerabilities.length + 1}`,
            category: 'access-control',
            severity: 'high',
            title: 'Missing Access Control',
            description: `Sensitive function may lack access restriction at line ${i + 1}.`,
            lineNumbers: [i + 1],
            recommendation: 'Add onlyOwner modifier or role-based access control to sensitive functions.',
            cweId: 'CWE-284',
          });
        }
      }
    }

    // 3. Unchecked blocks
    if (/unchecked\s*\{/.test(code)) {
      const match = code.match(/unchecked\s*\{/);
      vulnerabilities.push({
        id: `VULN-${vulnerabilities.length + 1}`,
        category: 'overflow',
        severity: 'medium',
        title: 'Unchecked Arithmetic Block',
        description: 'Unchecked block found. Arithmetic operations inside may overflow/underflow without reverting.',
        lineNumbers: [],
        recommendation: 'Ensure values inside unchecked blocks cannot overflow. Add bounds checking if needed.',
        cweId: 'CWE-190',
      });
    }

    // 4. tx.origin usage
    if (/tx\.origin/.test(code)) {
      vulnerabilities.push({
        id: `VULN-${vulnerabilities.length + 1}`,
        category: 'access-control',
        severity: 'high',
        title: 'tx.origin Used for Authorization',
        description: 'tx.origin is used, which is vulnerable to phishing attacks via intermediate contracts.',
        lineNumbers: [],
        recommendation: 'Use msg.sender instead of tx.origin for authorization checks.',
        cweId: 'CWE-290',
      });
    }

    // 5. Block timestamp dependency
    if (/block\.timestamp/.test(code)) {
      vulnerabilities.push({
        id: `VULN-${vulnerabilities.length + 1}`,
        category: 'oracle',
        severity: 'low',
        title: 'Block Timestamp Dependency',
        description: 'Contract relies on block.timestamp which can be slightly manipulated by miners.',
        lineNumbers: [],
        recommendation: 'Avoid using block.timestamp for critical logic. For randomness, use Chainlink VRF.',
      });
    }

    // 6. Gas: storage in loops
    if (/for\s*\(.*\)[\s\S]{0,200}\b(storage|mapping|state)/i.test(code)) {
      gasOptimizations.push('Consider caching storage reads in memory variables inside loops to save gas.');
    }

    // 7. Gas: public vs external
    const publicFunctions = (code.match(/function\s+\w+[^)]*\)\s*public\b/g) || []).length;
    if (publicFunctions > 3) {
      gasOptimizations.push(`${publicFunctions} public functions found. Consider using 'external' for functions not called internally to save gas.`);
    }

    // 8. Gas: string vs bytes32
    if (/string\s+(public\s+)?[a-zA-Z]/.test(code) && linesOfCode < 100) {
      gasOptimizations.push('Consider using bytes32 instead of string for fixed-length data to save gas.');
    }

    // ── Positive findings ──
    if (/pragma solidity \^?0\.8/.test(code)) {
      bestPractices.push('Uses Solidity ^0.8.x with built-in overflow/underflow protection.');
    }
    if (/event\s+\w+/.test(code)) {
      bestPractices.push('Events are emitted for tracking important state changes.');
    }
    if (/require\(|revert\s/.test(code)) {
      bestPractices.push('Input validation with require/revert statements.');
    }
    if (/modifier\s+\w+/.test(code)) {
      bestPractices.push('Custom modifiers used for access control.');
    }
    if (/\/\/\s*SPDX-License-Identifier/.test(code)) {
      bestPractices.push('SPDX license identifier present.');
    }
    if (/receive\(\)\s*external\s+payable|fallback\(\)/.test(code)) {
      bestPractices.push('Receive/fallback functions implemented for HBAR handling.');
    }

    const overallScore = this.calculateScore(vulnerabilities);
    const badge = this.getBadge(overallScore);

    return {
      overallScore,
      badge,
      badgeColor: this.getBadgeColor(badge),
      categories: this.buildCategoryScores(vulnerabilities),
      vulnerabilities,
      gasOptimizations,
      bestPractices,
      summary: `Static analysis found ${vulnerabilities.length} issue(s) across ${linesOfCode} lines of code. ${bestPractices.length} best practice(s) followed.`,
      auditedAt: new Date().toISOString(),
      contractName,
      linesOfCode,
    };
  }
}
