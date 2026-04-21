import { Injectable, Logger } from '@nestjs/common';
import { ConfigService } from '@nestjs/config';
import { HardhatCompilerService } from './hardhat-compiler.service';

export interface ContractStructure {
  contractName: string;
  pragmaVersion: string;
  imports: string[];
  inheritance: string[];
  stateVariables: StructureVariable[];
  functions: StructureFunction[];
  events: StructureEvent[];
  modifiers: StructureModifier[];
  errors: StructureError[];
  structs: StructureStruct[];
  enums: StructureEnum[];
  lineCount: number;
}

export interface StructureVariable {
  name: string;
  type: string;
  visibility: string;
  mutability?: string; // constant | immutable
  line: number;
}

export interface StructureFunction {
  name: string;
  visibility: string;
  mutability?: string; // view | pure | payable
  params: string[];
  returns: string[];
  modifiers: string[];
  isConstructor: boolean;
  line: number;
  endLine: number;
}

export interface StructureEvent {
  name: string;
  params: string[];
  line: number;
}

export interface StructureModifier {
  name: string;
  params: string[];
  line: number;
}

export interface StructureError {
  name: string;
  params: string[];
  line: number;
}

export interface StructureStruct {
  name: string;
  fields: { name: string; type: string }[];
  line: number;
}

export interface StructureEnum {
  name: string;
  values: string[];
  line: number;
}

export interface EditInstruction {
  instruction: string;
  code: string;
  selection?: { startLine: number; endLine: number };
}

export interface EditResult {
  editedCode: string;
  changes: CodeChange[];
  explanation: string;
  compilationCheck?: {
    success: boolean;
    errors: string[];
  };
  pcttCost?: number;
  pcttNewBalance?: number;
}

export interface CodeChange {
  type: 'added' | 'removed' | 'modified';
  description: string;
  startLine: number;
  endLine: number;
}

@Injectable()
export class VisualEditorService {
  private readonly logger = new Logger(VisualEditorService.name);
  private ollamaUrl: string;
  private ollamaModel: string;
  private aiProvider: 'gemini' | 'ollama' | 'mock';

  constructor(
    private configService: ConfigService,
    private hardhatCompiler: HardhatCompilerService,
  ) {
    this.aiProvider = this.configService.get<string>('AI_PROVIDER', 'ollama') as any;
    this.ollamaUrl = this.configService.get<string>('OLLAMA_API_URL', 'http://localhost:11434');
    // Prefer OLLAMA_CODE_MODEL (codellama) for code editing; fall back to OLLAMA_MODEL
    this.ollamaModel = this.configService.get<string>(
      'OLLAMA_CODE_MODEL',
      this.configService.get<string>('OLLAMA_MODEL', 'codellama:instruct'),
    );
  }

  /**
   * Parse Solidity code into a structured representation
   * Uses regex-based static analysis (no AST needed)
   */
  parseStructure(code: string): ContractStructure {
    this.logger.log('🔍 Parsing contract structure...');

    const lines = code.split('\n');
    const structure: ContractStructure = {
      contractName: '',
      pragmaVersion: '',
      imports: [],
      inheritance: [],
      stateVariables: [],
      functions: [],
      events: [],
      modifiers: [],
      errors: [],
      structs: [],
      enums: [],
      lineCount: lines.length,
    };

    // Pragma
    const pragmaMatch = code.match(/pragma\s+solidity\s+([^;]+);/);
    if (pragmaMatch) {
      structure.pragmaVersion = pragmaMatch[1].trim();
    }

    // Imports
    const importRegex = /import\s+(?:{[^}]+}\s+from\s+)?["']([^"']+)["'];/g;
    let importMatch;
    while ((importMatch = importRegex.exec(code)) !== null) {
      structure.imports.push(importMatch[1]);
    }

    // Contract name & inheritance
    const contractMatch = code.match(/contract\s+(\w+)(?:\s+is\s+([^{]+))?/);
    if (contractMatch) {
      structure.contractName = contractMatch[1];
      if (contractMatch[2]) {
        structure.inheritance = contractMatch[2].split(',').map(s => s.trim());
      }
    }

    // Parse line by line for detailed structure
    let braceDepth = 0;
    let inContract = false;
    let currentFunction: Partial<StructureFunction> | null = null;
    let funcBraceStart = 0;

    for (let i = 0; i < lines.length; i++) {
      const line = lines[i];
      const trimmed = line.trim();
      const lineNum = i + 1;

      // Track brace depth
      const openBraces = (line.match(/{/g) || []).length;
      const closeBraces = (line.match(/}/g) || []).length;

      // Detect contract body start
      if (!inContract && contractMatch && trimmed.includes('{') && (
        trimmed.includes('contract ') || trimmed.includes('is ')
      )) {
        inContract = true;
      }

      // Track function end
      if (currentFunction && braceDepth <= funcBraceStart && closeBraces > 0 && i > 0) {
        currentFunction.endLine = lineNum;
        structure.functions.push(currentFunction as StructureFunction);
        currentFunction = null;
      }

      braceDepth += openBraces - closeBraces;

      if (!inContract) continue;

      // State variables (top-level in contract, depth=1)
      if (braceDepth === 1 && !currentFunction) {
        const varMatch = trimmed.match(
          /^(mapping\s*\([^)]+\)|address|uint\d*|int\d*|bool|string|bytes\d*|bytes)\s+(public|private|internal|external)?\s*(constant|immutable)?\s*(\w+)/
        );
        if (varMatch && !trimmed.startsWith('function') && !trimmed.startsWith('event')
          && !trimmed.startsWith('modifier') && !trimmed.startsWith('error')
          && !trimmed.startsWith('constructor') && !trimmed.startsWith('struct')
          && !trimmed.startsWith('enum') && !trimmed.includes('returns')) {
          structure.stateVariables.push({
            name: varMatch[4],
            type: varMatch[1],
            visibility: varMatch[2] || 'internal',
            mutability: varMatch[3] || undefined,
            line: lineNum,
          });
        }
      }

      // Events
      const eventMatch = trimmed.match(/^event\s+(\w+)\s*\(([^)]*)\)/);
      if (eventMatch) {
        structure.events.push({
          name: eventMatch[1],
          params: eventMatch[2] ? eventMatch[2].split(',').map(p => p.trim()) : [],
          line: lineNum,
        });
      }

      // Errors
      const errorMatch = trimmed.match(/^error\s+(\w+)\s*\(([^)]*)\)/);
      if (errorMatch) {
        structure.errors.push({
          name: errorMatch[1],
          params: errorMatch[2] ? errorMatch[2].split(',').map(p => p.trim()) : [],
          line: lineNum,
        });
      }

      // Modifiers
      const modifierMatch = trimmed.match(/^modifier\s+(\w+)\s*\(([^)]*)\)/);
      if (modifierMatch) {
        structure.modifiers.push({
          name: modifierMatch[1],
          params: modifierMatch[2] ? modifierMatch[2].split(',').map(p => p.trim()) : [],
          line: lineNum,
        });
      }

      // Structs
      const structMatch = trimmed.match(/^struct\s+(\w+)\s*\{?/);
      if (structMatch) {
        const fields: { name: string; type: string }[] = [];
        for (let j = i + 1; j < lines.length; j++) {
          const sl = lines[j].trim();
          if (sl === '}') break;
          const fieldMatch = sl.match(/^(\S+)\s+(\w+);/);
          if (fieldMatch) {
            fields.push({ type: fieldMatch[1], name: fieldMatch[2] });
          }
        }
        structure.structs.push({ name: structMatch[1], fields, line: lineNum });
      }

      // Enums
      const enumMatch = trimmed.match(/^enum\s+(\w+)\s*\{?\s*(.*)/);
      if (enumMatch) {
        const values: string[] = [];
        let enumBody = enumMatch[2];
        if (!enumBody.includes('}')) {
          for (let j = i + 1; j < lines.length; j++) {
            enumBody += lines[j].trim();
            if (enumBody.includes('}')) break;
          }
        }
        enumBody.replace(/}/g, '').split(',').forEach(v => {
          const val = v.trim();
          if (val) values.push(val);
        });
        structure.enums.push({ name: enumMatch[1], values, line: lineNum });
      }

      // Functions & Constructor
      const funcMatch = trimmed.match(
        /^(constructor|function\s+(\w+))\s*\(([^)]*)\)\s*(public|external|internal|private)?\s*(view|pure|payable)?\s*(.*)/
      );
      if (funcMatch) {
        const isConstructor = trimmed.startsWith('constructor');
        const funcName = isConstructor ? 'constructor' : funcMatch[2];
        const params = funcMatch[3] ? funcMatch[3].split(',').map(p => p.trim()).filter(Boolean) : [];
        const visibility = funcMatch[4] || (isConstructor ? 'public' : 'internal');
        const mutability = funcMatch[5] || undefined;

        // Extract return types
        const returnsMatch = funcMatch[6]?.match(/returns?\s*\(([^)]+)\)/);
        const returns = returnsMatch ? returnsMatch[1].split(',').map(r => r.trim()) : [];

        // Extract modifiers from the rest
        const modifierNames: string[] = [];
        const restOfLine = funcMatch[6] || '';
        const modRegex = /\b([a-z]\w+)(?:\([^)]*\))?\b/g;
        let modMatch;
        while ((modMatch = modRegex.exec(restOfLine)) !== null) {
          const name = modMatch[1];
          if (!['view', 'pure', 'payable', 'returns', 'return', 'override', 'virtual'].includes(name)) {
            modifierNames.push(name);
          }
        }

        currentFunction = {
          name: funcName,
          visibility,
          mutability,
          params,
          returns,
          modifiers: modifierNames,
          isConstructor,
          line: lineNum,
          endLine: lineNum,
        };
        funcBraceStart = braceDepth;

        // If single-line function
        if (trimmed.endsWith('}') || !trimmed.includes('{')) {
          currentFunction.endLine = lineNum;
          structure.functions.push(currentFunction as StructureFunction);
          currentFunction = null;
        }
      }
    }

    // Close any unclosed function
    if (currentFunction) {
      currentFunction.endLine = lines.length;
      structure.functions.push(currentFunction as StructureFunction);
    }

    this.logger.log(
      `✅ Parsed: ${structure.contractName} — ${structure.functions.length} functions, ` +
      `${structure.stateVariables.length} vars, ${structure.events.length} events`
    );

    return structure;
  }

  /**
   * AI-assisted code editing
   * Takes current code + instruction → returns modified code
   */
  async aiEdit(instruction: EditInstruction): Promise<EditResult> {
    this.logger.log(`✏️ AI Edit: "${instruction.instruction.substring(0, 60)}..."`);

    const selectionContext = instruction.selection
      ? `\nFOCUS ONLY on lines ${instruction.selection.startLine}-${instruction.selection.endLine} of the code. Do NOT change any other lines.`
      : '';

    const originalLineCount = instruction.code.split('\n').length;
    const prompt = `You are an expert Solidity developer. The user wants to MODIFY an existing smart contract.

CURRENT CONTRACT CODE (${originalLineCount} lines — your output MUST contain ALL of them):
\`\`\`solidity
${instruction.code}
\`\`\`

USER INSTRUCTION: "${instruction.instruction}"${selectionContext}

RULES:
1. Return the COMPLETE modified Solidity code (the ENTIRE file, not just the changed parts)
2. The output MUST contain every single line from the original code — only modify the lines directly related to the user instruction
3. CRITICAL: Do NOT fix, improve, or change anything else in the contract beyond what the instruction asks. Leave all other code EXACTLY as-is, character for character.
4. Keep the contract COMPILABLE with Solidity ^0.8.20
5. Preserve all existing functionality unless the instruction explicitly asks to remove something
6. Follow Solidity best practices (events for state changes, access control, etc.)
7. CRITICAL: Do NOT add ANY new import statements or external library dependencies (e.g. @chainlink, @uniswap, etc.) that are not ALREADY in the original code. Only @openzeppelin/contracts is available. If a fix requires an external oracle or library, implement a simplified inline version instead
8. CRITICAL: Solidity does NOT support for-each loops (for (Type x : array)). ALWAYS use indexed for loops: for (uint256 i = 0; i < array.length; i++) { Type x = array[i]; ... }
9. Include NatSpec comments for new functions/events
10. CRITICAL: interfaces, libraries, and abstract contracts MUST be declared OUTSIDE the main contract body — never nested inside a contract { ... } block
11. CRITICAL: the output must be a single valid .sol file — if you need to add an interface or library, place it before or after the main contract, never inside it
12. The returned editedCode MUST contain ALL contract functions, state variables, events, and modifiers from the original. NEVER return a truncated, partial, or mostly-empty contract.
13. NEVER replace code lines with empty lines or comments like "// ... rest of code". Every single function body must be fully present.
14. CRITICAL: NEVER use template placeholders like {{tokenName}}, {{tokenSymbol}}, {{variable}}, etc. Always use concrete, real identifiers. If the original code has a contract name, keep it exactly as-is.
15. NEVER use string.length — Solidity strings do NOT have a .length member. To get string length use bytes(myString).length instead.

Return your response in this EXACT JSON format:
{
  "editedCode": "// the complete modified Solidity code here — ALL ${originalLineCount}+ lines",
  "changes": [
    { "type": "added", "description": "Added pause function", "startLine": 25, "endLine": 30 },
    { "type": "modified", "description": "Updated constructor to accept initial supply", "startLine": 10, "endLine": 15 }
  ],
  "explanation": "Brief explanation of what was changed and why"
}

Return ONLY valid JSON. No markdown, no extra text.`;

    try {
      let result: EditResult;

      if (this.aiProvider === 'gemini') {
        result = await this.editWithGemini(prompt);
      } else if (this.aiProvider === 'ollama') {
        result = await this.editWithOllama(prompt);
      } else {
        result = this.getMockEditResult(instruction);
      }

      // Sanitize AI-generated code (strip line numbers, etc.)
      result.editedCode = this.sanitizeCode(result.editedCode);

      // ── Detect identical code: AI hallucinated changes but returned the same code ──
      const originalNormalized = instruction.code.replace(/\s+/g, ' ').trim();
      const editedNormalized = result.editedCode.replace(/\s+/g, ' ').trim();
      if (originalNormalized === editedNormalized) {
        this.logger.warn('⚠️ AI returned identical code — retrying with stronger emphasis...');
        // Retry once with a more forceful prompt
        const retryPrompt = `${prompt}\n\nCRITICAL: Your previous attempt returned IDENTICAL code with NO changes. You MUST actually modify the code to fix the issue. The editedCode MUST be DIFFERENT from the original. Make the concrete code change described in the instruction.`;
        let retryResult: EditResult;
        if (this.aiProvider === 'gemini') {
          retryResult = await this.editWithGemini(retryPrompt);
        } else if (this.aiProvider === 'ollama') {
          retryResult = await this.editWithOllama(retryPrompt);
        } else {
          retryResult = this.getMockEditResult(instruction);
        }
        retryResult.editedCode = this.sanitizeCode(retryResult.editedCode);
        const retryNormalized = retryResult.editedCode.replace(/\s+/g, ' ').trim();
        if (retryNormalized !== originalNormalized) {
          this.logger.log('✅ Retry produced different code — using retried result');
          result = retryResult;
        } else {
          this.logger.warn('⚠️ Retry also returned identical code — proceeding anyway');
        }
      }

      // ── Debug: log what the AI returned ──
      const editedLines = result.editedCode.split('\n');
      const nonEmptyLines = editedLines.filter(l => l.trim() !== '').length;
      this.logger.log(
        `📋 AI Edit result: ${editedLines.length} total lines, ${nonEmptyLines} non-empty lines. ` +
        `First line: "${editedLines[0]?.substring(0, 60)}", Last non-empty: "${editedLines.filter(l => l.trim()).pop()?.substring(0, 60)}"`,
      );

      // ── Content-based validation: reject truncated / mostly-empty AI output ──
      const originalNonWS = instruction.code.replace(/\s/g, '').length;
      const editedNonWS = result.editedCode.replace(/\s/g, '').length;
      const originalFuncCount = (instruction.code.match(/function\s+\w+/g) || []).length;
      const editedFuncCount = (result.editedCode.match(/function\s+\w+/g) || []).length;

      if (editedNonWS < originalNonWS * 0.5) {
        this.logger.warn(
          `⚠️ AI returned truncated code: ${editedNonWS} non-ws chars vs original ${originalNonWS}. ` +
          `Returning original code unchanged.`,
        );
        return {
          editedCode: instruction.code,
          changes: [],
          explanation: 'AI returned truncated code. The original code was preserved. Please try again.',
        };
      }

      if (editedFuncCount < originalFuncCount * 0.5) {
        this.logger.warn(
          `⚠️ AI removed functions: ${editedFuncCount} functions vs original ${originalFuncCount}. ` +
          `Returning original code unchanged.`,
        );
        return {
          editedCode: instruction.code,
          changes: [],
          explanation: 'AI removed too many functions. The original code was preserved. Please try again.',
        };
      }

      // Compile check the edited code
      try {
        const contractName = this.extractContractName(result.editedCode);
        const compilation = await this.hardhatCompiler.compileCode(result.editedCode, contractName);
        result.compilationCheck = {
          success: compilation.success,
          errors: compilation.errors?.map(e => e.message) || [],
        };
      } catch (compileErr) {
        result.compilationCheck = {
          success: false,
          errors: [compileErr.message || 'Compilation check failed'],
        };
      }

      return result;
    } catch (error) {
      this.logger.error(`❌ AI Edit failed: ${error.message}`);
      return this.getMockEditResult(instruction);
    }
  }

  /**
   * AI-assisted batch vulnerability fix
   * Takes code + array of vulnerabilities → returns code with ALL fixes applied in one pass
   */
  async aiBatchFix(
    code: string,
    vulnerabilities: { title: string; description: string; recommendation: string; lineNumbers?: number[] }[],
  ): Promise<EditResult> {
    const vulnList = vulnerabilities
      .map((v, i) => {
        const lines = v.lineNumbers?.length ? ` (lines ${v.lineNumbers.join(', ')})` : '';
        return `${i + 1}. [${v.title}]${lines}: ${v.description}\n   Fix: ${v.recommendation}`;
      })
      .join('\n');

    const instruction = `Fix ALL of the following ${vulnerabilities.length} security vulnerabilities in one pass:\n${vulnList}`;

    return this.aiEdit({
      code,
      instruction,
    });
  }

  /**
   * Quick compile check — validates code without full generation
   */
  async compileCheck(code: string): Promise<{
    success: boolean;
    errors: { message: string; line?: number; severity: string }[];
    warnings: string[];
  }> {
    this.logger.log('🔨 Running compile check...');

    try {
      const contractName = this.extractContractName(code);
      const result = await this.hardhatCompiler.compileCode(code, contractName);

      const errors = (result.errors || []).map(e => ({
        message: e.message,
        line: e.line,
        severity: e.severity || 'error',
      }));

      const warnings = errors
        .filter(e => e.severity === 'warning')
        .map(e => e.message);
      const compileErrors = errors.filter(e => e.severity !== 'warning');

      return {
        success: result.success,
        errors: compileErrors,
        warnings,
      };
    } catch (error) {
      this.logger.error(`❌ Compile check failed: ${error.message}`);
      return {
        success: false,
        errors: [{ message: error.message, severity: 'error' }],
        warnings: [],
      };
    }
  }

  /**
   * Full compilation — returns ABI + bytecode + errors/warnings.
   * Used by the audit page to prepare a contract for re-deployment after fixes.
   */
  async compileFull(code: string, contractNameHint?: string): Promise<{
    success: boolean;
    abi: string;
    bytecode: string;
    contractName: string;
    errors: { message: string; line?: number; severity: string }[];
    warnings: string[];
  }> {
    this.logger.log('🔨 Running full compilation (with ABI + bytecode)...');

    const contractName = contractNameHint || this.extractContractName(code);
    try {
      const result = await this.hardhatCompiler.compileCode(code, contractName);

      const errors = (result.errors || []).map(e => ({
        message: e.message,
        line: e.line,
        severity: e.severity || 'error',
      }));

      const warnings = errors
        .filter(e => e.severity === 'warning')
        .map(e => e.message);
      const compileErrors = errors.filter(e => e.severity !== 'warning');

      return {
        success: result.success,
        abi: result.abi || '[]',
        bytecode: result.bytecode || '0x',
        contractName,
        errors: compileErrors,
        warnings,
      };
    } catch (error) {
      this.logger.error(`❌ Full compilation failed: ${error.message}`);
      return {
        success: false,
        abi: '[]',
        bytecode: '0x',
        contractName,
        errors: [{ message: error.message, severity: 'error' }],
        warnings: [],
      };
    }
  }

  // ── AI Provider Methods ──

  private async editWithOllama(prompt: string): Promise<EditResult> {
    const response = await fetch(`${this.ollamaUrl}/api/generate`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        model: this.ollamaModel,
        prompt,
        stream: false,
        options: { temperature: 0.3, num_predict: 4096 },
      }),
    });

    if (!response.ok) {
      throw new Error(`Ollama error: ${response.status}`);
    }

    const data = await response.json() as any;
    const text = data.response || '';
    return this.parseEditResponse(text);
  }

  private async editWithGemini(prompt: string): Promise<EditResult> {
    const { GoogleGenerativeAI } = await import('@google/generative-ai');
    const apiKey = this.configService.get<string>('GEMINI_API_KEY');
    if (!apiKey) throw new Error('GEMINI_API_KEY not configured');

    const genAI = new GoogleGenerativeAI(apiKey);
    const model = genAI.getGenerativeModel({
      model: 'gemini-2.5-flash-lite',
      generationConfig: {
        responseMimeType: 'application/json',
        maxOutputTokens: 16384,
      },
    });

    const MAX_RETRIES = 3;
    for (let attempt = 1; attempt <= MAX_RETRIES; attempt++) {
      try {
        const result = await model.generateContent(prompt);
        // gemini-2.5-pro may include thinking parts — skip them
        const parts = result.response.candidates?.[0]?.content?.parts || [];
        const text = parts.filter((p: any) => !p.thought).map((p: any) => p.text || '').join('').trim() || result.response.text();
        return this.parseEditResponse(text);
      } catch (err: any) {
        const msg = err?.message || '';
        const is429 = msg.includes('429') || msg.includes('Resource exhausted');
        const isNetwork = msg.includes('fetch failed') || msg.includes('ECONNRESET') || msg.includes('ETIMEDOUT');
        if ((is429 || isNetwork) && attempt < MAX_RETRIES) {
          const delay = is429 ? attempt * 10 : attempt * 5;
          this.logger.warn(`⚠️ Gemini ${is429 ? '429 rate limit' : 'network error'} — retry ${attempt}/${MAX_RETRIES} in ${delay}s...`);
          await new Promise(r => setTimeout(r, delay * 1000));
          continue;
        }
        throw err;
      }
    }
    throw new Error('Gemini retries exhausted'); // unreachable but satisfies TS
  }

  private parseEditResponse(text: string): EditResult {
    // Strategy 1: Try direct JSON.parse after cleaning markdown fences
    let cleanText = text.trim();
    if (cleanText.startsWith('```json')) {
      cleanText = cleanText.replace(/^```json\s*/, '').replace(/```\s*$/, '');
    } else if (cleanText.startsWith('```')) {
      cleanText = cleanText.replace(/^```\s*/, '').replace(/```\s*$/, '');
    }

    // Strategy 2: Try JSON.parse directly
    try {
      const parsed = JSON.parse(cleanText);
      this.logger.log('✅ parseEditResponse: Strategy 2 (direct JSON.parse) succeeded');
      return this.extractEditResult(parsed);
    } catch (_) {
      this.logger.warn('⚠️ parseEditResponse: Strategy 2 (direct JSON.parse) failed, trying balanced braces');
    }

    // Strategy 3: Find JSON by matching balanced braces
    try {
      const jsonStr = this.extractBalancedJson(text);
      if (jsonStr) {
        const parsed = JSON.parse(jsonStr);
        this.logger.log('✅ parseEditResponse: Strategy 3 (balanced braces) succeeded');
        return this.extractEditResult(parsed);
      }
    } catch (_) {
      this.logger.warn('⚠️ parseEditResponse: Strategy 3 (balanced braces) failed, trying newline escape fix');
    }

    // Strategy 4: Try to extract editedCode directly from the text
    // The old regex approach was destructive — it truncated code at the first
    // unescaped quote. Instead, use extractBalancedJson on the raw text and
    // manually escape newlines inside string values before parsing.
    try {
      const jsonStr = this.extractBalancedJson(text);
      if (jsonStr) {
        // Manually escape literal newlines that appear inside JSON string values.
        // Walk the string character by character.
        let fixed = '';
        let inStr = false;
        let esc = false;
        for (let i = 0; i < jsonStr.length; i++) {
          const ch = jsonStr[i];
          if (esc) { fixed += ch; esc = false; continue; }
          if (ch === '\\' && inStr) { fixed += ch; esc = true; continue; }
          if (ch === '"') { inStr = !inStr; fixed += ch; continue; }
          if (inStr && ch === '\n') { fixed += '\\n'; continue; }
          if (inStr && ch === '\r') { fixed += '\\r'; continue; }
          if (inStr && ch === '\t') { fixed += '\\t'; continue; }
          fixed += ch;
        }
        const parsed = JSON.parse(fixed);
        this.logger.log('✅ parseEditResponse: Strategy 4 (manual newline escape) succeeded');
        return this.extractEditResult(parsed);
      }
    } catch (e) {
      this.logger.warn(`⚠️ parseEditResponse: Strategy 4 failed: ${e.message?.substring(0, 100)}`);
    }

    // Strategy 5: Extract Solidity code directly from markdown code block
    const solidityMatch = text.match(/```solidity\s*\n([\s\S]*?)```/);
    if (solidityMatch) {
      this.logger.warn('⚠️ parseEditResponse: Strategy 5 — extracted Solidity code block from AI response');
      return {
        editedCode: solidityMatch[1].trim(),
        changes: [{ type: 'modified' as const, description: 'AI-modified code', startLine: 1, endLine: 1 }],
        explanation: 'Code updated (extracted from AI response)',
      };
    }

    // Strategy 6: Check if the response IS the Solidity code (pragma line present)
    const pragmaIdx = text.indexOf('pragma solidity');
    if (pragmaIdx !== -1) {
      // Find the code boundaries
      let codeStart = text.lastIndexOf('// SPDX', pragmaIdx);
      if (codeStart === -1) codeStart = pragmaIdx;
      let code = text.substring(codeStart).trim();

      // Cut at the last top-level closing brace to remove trailing JSON/text artifacts
      // Walk the code, track brace depth; the Solidity contract ends at depth 0
      let depth = 0;
      let lastTopBrace = -1;
      let inString = false;
      let inLineComment = false;
      let inBlockComment = false;
      for (let i = 0; i < code.length; i++) {
        const ch = code[i];
        const next = code[i + 1];
        if (inLineComment) { if (ch === '\n') inLineComment = false; continue; }
        if (inBlockComment) { if (ch === '*' && next === '/') { inBlockComment = false; i++; } continue; }
        if (ch === '/' && next === '/') { inLineComment = true; continue; }
        if (ch === '/' && next === '*') { inBlockComment = true; i++; continue; }
        if (ch === '"' || ch === '\'') {
          // Skip string literal
          const quote = ch;
          i++;
          while (i < code.length && code[i] !== quote) {
            if (code[i] === '\\') i++; // skip escaped char
            i++;
          }
          continue;
        }
        if (ch === '{') depth++;
        if (ch === '}') { depth--; if (depth === 0) lastTopBrace = i; }
      }
      if (lastTopBrace > 0) {
        code = code.substring(0, lastTopBrace + 1);
      }

      this.logger.warn('⚠️ parseEditResponse: Strategy 6 — extracted raw Solidity from AI response');
      return {
        editedCode: code,
        changes: [{ type: 'modified' as const, description: 'AI-modified code', startLine: 1, endLine: 1 }],
        explanation: 'Code updated (extracted from AI response)',
      };
    }

    throw new Error('Could not parse AI response — no valid JSON or Solidity code found');
  }

  /**
   * Extract balanced JSON object from text by counting braces
   */
  private extractBalancedJson(text: string): string | null {
    const startIdx = text.indexOf('{');
    if (startIdx === -1) return null;

    let depth = 0;
    let inString = false;
    let escape = false;

    for (let i = startIdx; i < text.length; i++) {
      const ch = text[i];

      if (escape) {
        escape = false;
        continue;
      }

      if (ch === '\\' && inString) {
        escape = true;
        continue;
      }

      if (ch === '"' && !escape) {
        inString = !inString;
        continue;
      }

      if (!inString) {
        if (ch === '{') depth++;
        else if (ch === '}') {
          depth--;
          if (depth === 0) {
            return text.substring(startIdx, i + 1);
          }
        }
      }
    }

    return null;
  }

  private extractEditResult(parsed: any): EditResult {
    let editedCode = parsed.editedCode || parsed.code || '';
    if (editedCode.includes('```solidity')) {
      editedCode = editedCode.replace(/```solidity\n?/, '').replace(/```\n?$/, '');
    }
    if (editedCode.includes('```')) {
      editedCode = editedCode.replace(/```\n?/g, '');
    }

    return {
      editedCode: editedCode.trim(),
      changes: parsed.changes || [{ type: 'modified', description: 'AI-modified code', startLine: 1, endLine: 1 }],
      explanation: parsed.explanation || 'Code updated',
    };
  }

  private getMockEditResult(instruction: EditInstruction): EditResult {
    // Simple mock: insert a comment at the top
    const comment = `// AI Edit: ${instruction.instruction}\n`;
    return {
      editedCode: comment + instruction.code,
      changes: [
        {
          type: 'added',
          description: `Mock edit: ${instruction.instruction}`,
          startLine: 1,
          endLine: 1,
        },
      ],
      explanation: `Mock response — AI provider not available. Instruction: "${instruction.instruction}"`,
    };
  }

  /**
   * Extract contract name from Solidity source code
   */
  private extractContractName(code: string): string {
    const match = code.match(/contract\s+(\w+)/);
    return match ? match[1] : 'Contract';
  }

  /**
   * Sanitize AI-generated Solidity code by removing common artifacts
   * that small LLMs like phi3 tend to inject.
   */
  private sanitizeCode(code: string): string {
    let lines = code.split('\n');

    // Remove line numbers prepended by AI  (e.g. "01: ", "1: ", "42: ", "001. ")
    const lineNumberPattern = /^\s*\d{1,4}[:.]\s/;
    const linesWithNumbers = lines.filter(l => lineNumberPattern.test(l));
    if (linesWithNumbers.length > lines.length * 0.3) {
      // More than 30% of lines have numbers → strip them all
      this.logger.warn('⚠️ Stripping AI-injected line numbers from code');
      lines = lines.map(l => l.replace(lineNumberPattern, ''));
    }

    // Remove trailing AI explanations after the closing brace
    const lastBrace = lines.map((l, i) => l.trim() === '}' ? i : -1)
      .filter(i => i >= 0)
      .pop();
    if (lastBrace !== undefined && lastBrace < lines.length - 1) {
      // Check if everything after the last } is non-code (no pragma, contract, function)
      const tail = lines.slice(lastBrace + 1).join('\n').trim();
      if (tail && !tail.match(/^\s*(pragma|contract|function|import|library|interface|abstract|\/\/\s*SPDX)/)) {
        this.logger.warn(`⚠️ Stripping ${lines.length - lastBrace - 1} trailing lines after last closing brace`);
        lines = lines.slice(0, lastBrace + 1);
      }
    }

    // Also strip any line that looks like pure JSON artifacts: lines like ",  ],  "key":
    lines = lines.filter(l => {
      const t = l.trim();
      if (/^["']\s*,?\s*$/.test(t)) return false;
      if (/^["']\w+["']\s*:\s*/.test(t) && !t.includes('//')) return false;
      return true;
    });

    // Remove markdown fences that leaked into code
    lines = lines.filter(l => !l.trim().startsWith('```'));

    // Replace template placeholders (e.g. {{tokenName}}) with safe defaults
    lines = lines.map(l => {
      if (/\{\{\w+\}\}/.test(l)) {
        this.logger.warn(`⚠️ Stripping template placeholder in line: ${l.trim().substring(0, 80)}`);
        l = l.replace(/\{\{tokenName\}\}/gi, 'MyToken');
        l = l.replace(/\{\{tokenSymbol\}\}/gi, 'MTK');
        l = l.replace(/\{\{tokenFullName\}\}/gi, 'MyToken');
        // Generic catch-all for remaining placeholders
        l = l.replace(/\{\{(\w+)\}\}/g, (_m, name) => name.charAt(0).toUpperCase() + name.slice(1));
      }
      return l;
    });

    // Collapse excessive consecutive blank lines (AI sometimes pads with empty lines)
    const collapsed: string[] = [];
    let consecutiveBlanks = 0;
    for (const line of lines) {
      if (line.trim() === '') {
        consecutiveBlanks++;
        // Allow max 2 consecutive blank lines
        if (consecutiveBlanks <= 2) {
          collapsed.push(line);
        }
      } else {
        consecutiveBlanks = 0;
        collapsed.push(line);
      }
    }
    lines = collapsed;

    // Ensure SPDX license identifier exists
    const joined = lines.join('\n');
    if (!joined.includes('SPDX-License-Identifier')) {
      return '// SPDX-License-Identifier: MIT\n' + joined;
    }

    return joined;
  }
}
