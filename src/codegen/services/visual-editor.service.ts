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

    const prompt = `You are an expert Solidity developer. The user wants to MODIFY an existing smart contract.

CURRENT CONTRACT CODE:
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
7. Do NOT add import statements or external libraries unless already present
8. Include NatSpec comments for new functions/events
9. CRITICAL: interfaces, libraries, and abstract contracts MUST be declared OUTSIDE the main contract body — never nested inside a contract { ... } block
10. CRITICAL: the output must be a single valid .sol file — if you need to add an interface or library, place it before or after the main contract, never inside it
11. The returned code MUST have approximately the same number of lines as the original (plus/minus a few lines for the fix). NEVER return a truncated or partial contract.

Return your response in this EXACT JSON format:
{
  "editedCode": "// the complete modified Solidity code here",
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
      model: 'gemini-2.0-flash',
      generationConfig: { responseMimeType: 'application/json' },
    });

    const result = await model.generateContent(prompt);
    const text = result.response.text();
    return this.parseEditResponse(text);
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
      return this.extractEditResult(parsed);
    } catch (_) {
      // continue to fallbacks
    }

    // Strategy 3: Find JSON by matching balanced braces
    try {
      const jsonStr = this.extractBalancedJson(text);
      if (jsonStr) {
        const parsed = JSON.parse(jsonStr);
        return this.extractEditResult(parsed);
      }
    } catch (_) {
      // continue
    }

    // Strategy 4: Try to fix common JSON issues (unescaped newlines in strings)
    try {
      const jsonMatch = text.match(/\{[\s\S]*\}/);
      if (jsonMatch) {
        // Escape newlines inside string values
        const fixed = jsonMatch[0]
          .replace(/:\s*"([\s\S]*?)"/g, (match, content) => {
            const escaped = content
              .replace(/\\/g, '\\\\')
              .replace(/\n/g, '\\n')
              .replace(/\r/g, '\\r')
              .replace(/\t/g, '\\t')
              .replace(/"/g, '\\"');
            return `: "${escaped}"`;
          });
        const parsed = JSON.parse(fixed);
        return this.extractEditResult(parsed);
      }
    } catch (_) {
      // continue
    }

    // Strategy 5: Extract Solidity code directly from markdown code block
    const solidityMatch = text.match(/```solidity\s*\n([\s\S]*?)```/);
    if (solidityMatch) {
      this.logger.warn('⚠️ Fell back to extracting Solidity code block from AI response');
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
      const code = text.substring(codeStart).trim();
      this.logger.warn('⚠️ Fell back to extracting raw Solidity from AI response');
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
      if (tail && !tail.match(/^\s*(pragma|contract|function|import|\/\/\s*SPDX)/)) {
        this.logger.warn('⚠️ Stripping AI trailing explanation after code');
        lines = lines.slice(0, lastBrace + 1);
      }
    }

    // Remove markdown fences that leaked into code
    lines = lines.filter(l => !l.trim().startsWith('```'));

    // Ensure SPDX license identifier exists
    const joined = lines.join('\n');
    if (!joined.includes('SPDX-License-Identifier')) {
      return '// SPDX-License-Identifier: MIT\n' + joined;
    }

    return joined;
  }
}
