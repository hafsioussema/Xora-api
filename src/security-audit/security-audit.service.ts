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
          model: 'gemini-2.0-flash',
          generationConfig: {
            responseMimeType: 'application/json',
            temperature: 0,       // deterministic — same code always gives same result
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
  async auditContract(solidityCode: string, contractName?: string, forceRefresh = false): Promise<SecurityAuditResult> {
    this.logger.log(`🔒 Starting security audit for ${contractName || 'contract'}...`);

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

    try {
      const prompt = this.buildAuditPrompt(solidityCode, contractName);
      let rawResult: any;

      if (this.aiProvider === 'gemini' && this.model) {
        rawResult = await this.auditWithGemini(prompt);
      } else if (this.aiProvider === 'ollama') {
        rawResult = await this.auditWithOllama(prompt);
      } else {
        rawResult = this.getStaticAudit(solidityCode);
      }

      const result = this.validateAndBuildResult(rawResult, linesOfCode, contractName);
      this.logger.log(`✅ Audit complete: Score ${result.overallScore}/100 (${result.badge})`);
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
   * Build the audit prompt for AI
   */
  private buildAuditPrompt(code: string, contractName?: string): string {
    return `You are an expert Solidity security auditor. Analyze the following smart contract for vulnerabilities, gas optimizations, and best practices.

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
- lineNumbers: array of approximate line numbers (can be empty)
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
        const response = result.response;
        const text = response.text();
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
