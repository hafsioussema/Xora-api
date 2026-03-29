import { Injectable, Logger } from '@nestjs/common';
import { ConfigService } from '@nestjs/config';
import { GoogleGenerativeAI } from '@google/generative-ai';
import { ContractBlueprint, FunctionParameter, StateVariable, ContractFunction } from '../interfaces/blueprint.interface';
import axios from 'axios';

@Injectable()
export class BlueprintGeneratorService {
  private genAI: GoogleGenerativeAI;
  private ollamaUrl: string;
  private ollamaModel: string;
  private aiProvider: 'gemini' | 'ollama' | 'mock';
  private readonly logger = new Logger(BlueprintGeneratorService.name);

  constructor(private configService: ConfigService) {
    this.aiProvider = this.configService.get<string>('AI_PROVIDER', 'ollama') as any;
    this.ollamaUrl = this.configService.get<string>('OLLAMA_API_URL', 'http://localhost:11434');
    this.ollamaModel = this.configService.get<string>('OLLAMA_MODEL', 'llama2');

    if (this.aiProvider === 'gemini') {
      const apiKey = this.configService.get<string>('GEMINI_API_KEY');
      if (apiKey) {
        this.genAI = new GoogleGenerativeAI(apiKey);
      }
    }

    this.logger.log(`BlueprintGenerator initialized with ${this.aiProvider}`);
  }

  /**
   * Generate blueprint from natural language prompt
   */
  async generateBlueprint(prompt: string): Promise<ContractBlueprint> {
    this.logger.log(`🤖 Generating blueprint from prompt: "${prompt.substring(0, 60)}..."`);

    const systemPrompt = this.getSystemPrompt();

    try {
      let blueprintJson: ContractBlueprint;

      if (this.aiProvider === 'gemini') {
        blueprintJson = await this.generateWithGemini(systemPrompt, prompt);
      } else {
        blueprintJson = await this.generateWithOllama(systemPrompt, prompt);
      }

      // Validate and enhance blueprint
      blueprintJson = this.validateAndEnhanceBlueprint(blueprintJson);
      blueprintJson.generationId = this.generateId();

      this.logger.log(`✅ Blueprint generated: ${blueprintJson.contractName}`);
      return blueprintJson;
    } catch (error) {
      this.logger.error(`❌ Failed to generate blueprint: ${error.message}`);
      throw error;
    }
  }

  /**
   * Regenerate blueprint with error feedback
   */
  async regenerateBlueprintWithFeedback(
    originalBlueprint: ContractBlueprint,
    errorMessages: string[],
    errorContext: string,
  ): Promise<ContractBlueprint> {
    this.logger.log(`🔄 Regenerating blueprint with error feedback...`);

    const feedbackPrompt = `
Previous blueprint for "${originalBlueprint.contractName}":
${JSON.stringify(originalBlueprint, null, 2)}

Compilation errors:
${errorMessages.join('\n')}

Error context:
${errorContext}

IMPORTANT: Fix the errors above and generate a corrected blueprint. 
Keep the original intent but fix syntax and logic issues.
Make sure all Solidity syntax is correct and compatible with version ${originalBlueprint.solidityVersion}.
`;

    try {
      const correctedBlueprint = await this.generateBlueprint(feedbackPrompt);
      correctedBlueprint.iterationCount = (originalBlueprint.iterationCount || 0) + 1;
      return correctedBlueprint;
    } catch (error) {
      this.logger.error(`❌ Failed to regenerate blueprint: ${error.message}`);
      throw error;
    }
  }

  /**
   * System prompt for blueprint generation
   */
  private getSystemPrompt(): string {
    return `You are an expert Solidity smart contract architect.
Your task is to generate a complete, compilable blueprint (in JSON format) for ANY type of Solidity smart contract.
You can generate ERC20 tokens, NFTs, DAOs, DeFi protocols, marketplaces, games, registries, oracles, or ANY custom contract type.

The blueprint must be valid JSON following this structure:
{
  "contractName": "string",
  "description": "string",
  "version": "1.0.0",
  "license": "MIT",
  "solidityVersion": "^0.8.20",
  "inheritance": [],
  "stateVariables": [
    {
      "name": "string",
      "type": "string (uint256, address, bool, string, bytes32, mapping, struct, etc)",
      "visibility": "public" | "private" | "internal",
      "isConstant": false,
      "isImmutable": false,
      "initialValue": "string (optional, Solidity expression)",
      "description": "string"
    }
  ],
  "modifiers": [
    {
      "name": "string",
      "parameters": [{"name": "string", "type": "string"}],
      "body": "        require(condition, \\"Error msg\\");\\n        _;\\n"
    }
  ],
  "functions": [
    {
      "name": "string (use 'constructor' for constructor)",
      "visibility": "public" | "external" | "internal" | "private",
      "isPayable": false,
      "isMutable": true,
      "parameters": [{"name": "string", "type": "string"}],
      "returnTypes": ["string"],
      "description": "string",
      "modifiers": ["onlyOwner"],
      "body": "        // COMPLETE Solidity implementation here\\n        require(amount > 0, \\"Invalid\\");\\n        balances[msg.sender] += amount;\\n        emit Deposited(msg.sender, amount);\\n"
    }
  ],
  "events": [
    {
      "name": "string",
      "parameters": [{"name": "string", "type": "address"}]
    }
  ],
  "imports": [],
  "confidence": 85,
  "warnings": []
}

CRITICAL RULES:
1. EVERY function MUST have a complete "body" field with valid Solidity code
2. Function bodies must be indented with 8 spaces (2 levels)
3. Each body line must end with \\n
4. Include proper require() checks, event emissions, and return statements
5. Do NOT use OpenZeppelin imports - generate ALL code standalone
6. Use Solidity ^0.8.20 built-in overflow checks (no SafeMath needed)
7. Include constructor with proper initialization
8. For mappings, use: "type": "mapping(address => uint256)"
9. The contract must compile without errors
10. Generate contracts for ANY type requested - tokens, NFTs, DAOs, DeFi, games, registries, etc.

Return ONLY valid JSON, no additional text or markdown.`;
  }

  /**
   * Generate blueprint with Gemini API
   */
  private async generateWithGemini(systemPrompt: string, userPrompt: string): Promise<ContractBlueprint> {
    const model = this.genAI.getGenerativeModel({
      model: 'gemini-2.5-flash-lite',
      generationConfig: {
        responseMimeType: 'application/json',
        maxOutputTokens: 8192,
      },
    });

    const response = await model.generateContent([
      { text: systemPrompt },
      { text: userPrompt },
    ]);

    // gemini-2.5-pro returns thinking parts first — skip them
    const parts = response.response.candidates?.[0]?.content?.parts || [];
    const content = parts
      .filter((p: any) => !p.thought)
      .map((p: any) => p.text || '')
      .join('')
      .trim();
    if (!content) {
      throw new Error('No response from Gemini');
    }

    return JSON.parse(content) as ContractBlueprint;
  }

  /**
   * Generate blueprint with Ollama
   */
  private async generateWithOllama(systemPrompt: string, userPrompt: string): Promise<ContractBlueprint> {
    try {
      this.logger.debug(`📡 Calling Ollama at ${this.ollamaUrl}/api/generate with model: ${this.ollamaModel}`);

      const response = await axios.post(`${this.ollamaUrl}/api/generate`, {
        model: this.ollamaModel,
        stream: false,
        format: 'json',
        prompt: `${systemPrompt}\n\nUser request: ${userPrompt}`,
        system: systemPrompt,
      }, { timeout: 120000 });

      const content = response.data.response;
      if (!content) {
        throw new Error('Empty response from Ollama');
      }

      this.logger.debug(`✅ Ollama response received (${content.length} chars)`);
      return JSON.parse(content) as ContractBlueprint;
    } catch (error) {
      this.logger.error(`❌ Ollama request failed: ${error.message}`);
      this.logger.warn(`⚠️ Falling back to OpenAI API...`);

      // Fallback to OpenAI if Ollama is unavailable
      const openaiKey = this.configService.get<string>('OPENAI_API_KEY');
      if (openaiKey) {
        try {
          return await this.generateWithOpenAI(systemPrompt, userPrompt, openaiKey);
        } catch (openaiError) {
          this.logger.error(`❌ OpenAI fallback failed: ${openaiError.message}`);
        }
      }

      // Last resort: mock blueprint
      this.logger.warn(`⚠️ Using mock blueprint as last resort`);
      return this.generateMockBlueprint(userPrompt);
    }
  }

  /**
   * Generate blueprint with OpenAI (fallback)
   */
  private async generateWithOpenAI(systemPrompt: string, userPrompt: string, apiKey: string): Promise<ContractBlueprint> {
    try {
      const response = await axios.post('https://api.openai.com/v1/chat/completions', {
        model: 'gpt-3.5-turbo',
        messages: [
          { role: 'system', content: systemPrompt },
          { role: 'user', content: userPrompt }
        ],
        response_format: { type: 'json_object' },
        temperature: 0.7,
      }, {
        headers: {
          'Authorization': `Bearer ${apiKey}`,
          'Content-Type': 'application/json',
        },
        timeout: 60000,
      });

      const content = response.data.choices[0]?.message?.content;
      if (!content) {
        throw new Error('No valid response from OpenAI');
      }

      this.logger.log(`✅ Using OpenAI to generate blueprint`);
      return JSON.parse(content) as ContractBlueprint;
    } catch (error) {
      this.logger.error(`OpenAI generation failed: ${error.message}`);
      throw error;
    }
  }

  /**
   * Validate and enhance blueprint
   */
  private validateAndEnhanceBlueprint(blueprint: ContractBlueprint): ContractBlueprint {
    // Ensure default values
    blueprint.solidityVersion = blueprint.solidityVersion || '^0.8.20';
    blueprint.license = blueprint.license || 'MIT';
    blueprint.inheritance = blueprint.inheritance || [];
    blueprint.stateVariables = blueprint.stateVariables || [];
    blueprint.functions = blueprint.functions || [];
    blueprint.events = blueprint.events || [];
    blueprint.imports = blueprint.imports || [];
    blueprint.usedLibraries = blueprint.usedLibraries || [];
    blueprint.confidence = blueprint.confidence || 75;

    // Ensure constructor exists if needed
    if (!blueprint.functions.find((f) => f.name === 'constructor')) {
      if (blueprint.constructorParams && blueprint.constructorParams.length > 0) {
        blueprint.functions.push({
          name: 'constructor',
          visibility: 'public',
          parameters: blueprint.constructorParams || [],
          description: 'Contract constructor',
          isMutable: true,
        });
      }
    }

    return blueprint;
  }

  /**
   * Generate mock blueprint for testing
   */
  private generateMockBlueprint(prompt: string): ContractBlueprint {
    const contractName = this.extractContractName(prompt) || 'MyContract';

    return {
      contractName,
      description: prompt,
      version: '1.0.0',
      license: 'MIT',
      solidityVersion: '^0.8.20',
      inheritance: ['Ownable'],
      stateVariables: [
        {
          name: 'owner',
          type: 'address',
          visibility: 'public',
          description: 'Contract owner',
        },
      ],
      functions: [
        {
          name: 'owner',
          visibility: 'public',
          isMutable: false,
          parameters: [],
          returnTypes: ['address'],
          description: 'Returns contract owner',
        },
      ],
      events: [],
      imports: ['@openzeppelin/contracts/access/Ownable.sol'],
      confidence: 60,
      warnings: ['This is a mock blueprint - replace with proper generation'],
    };
  }

  /**
   * Extract contract name from prompt
   */
  private extractContractName(prompt: string): string {
    const contractNameMatch = prompt.match(/(?:contract|class|named?)\s+['"]?([A-Z][a-zA-Z0-9]*)/i);
    if (contractNameMatch) {
      return contractNameMatch[1];
    }
    return 'GeneratedContract';
  }

  /**
   * Generate unique ID
   */
  private generateId(): string {
    return `bp_${Date.now()}_${Math.random().toString(36).substr(2, 9)}`;
  }

  // ─────────────────────────────────────────────────────────────────────
  // DIRECT SOLIDITY GENERATION (for non-standard contract types)
  // Instead of generating a JSON blueprint, generates raw Solidity code
  // ─────────────────────────────────────────────────────────────────────

  /**
   * Generate complete Solidity code directly from a prompt.
   * Used for contract types that don't fit the blueprint→code pipeline.
   */
  async generateSolidityDirect(prompt: string): Promise<string> {
    this.logger.log(`🔨 Direct Solidity generation for: "${prompt.substring(0, 60)}..."`);

    const systemPrompt = this.getDirectSolidityPrompt();

    try {
      let code: string;
      if (this.aiProvider === 'gemini') {
        code = await this.generateCodeWithGemini(systemPrompt, prompt);
      } else {
        code = await this.generateCodeWithOllama(systemPrompt, prompt);
      }

      // Clean up: extract only the Solidity code
      code = this.extractSolidityCode(code);
      this.logger.log(`✅ Direct Solidity generated (${code.length} chars)`);
      return code;
    } catch (error) {
      this.logger.error(`❌ Direct Solidity generation failed: ${error.message}`);
      throw error;
    }
  }

  /**
   * Regenerate Solidity code with compilation error feedback.
   */
  async regenerateSolidityWithFeedback(
    previousCode: string,
    errorMessages: string[],
    errorContext: string,
  ): Promise<string> {
    this.logger.log(`🔄 Regenerating Solidity with error feedback...`);

    const fixPrompt = `Fix the following Solidity smart contract that has compilation errors.

CURRENT CODE:
\`\`\`solidity
${previousCode}
\`\`\`

COMPILATION ERRORS:
${errorMessages.join('\n')}

ERROR CONTEXT (lines around the error):
${errorContext}

RULES:
1. Output ONLY the complete fixed Solidity code
2. Keep the same contract logic and structure
3. Fix ALL syntax and type errors
4. Use Solidity ^0.8.20
5. Do NOT use any imports or external libraries
6. Make sure all variables are declared before use
7. Make sure all functions have correct return statements
8. Do NOT output explanations, only the complete Solidity code
9. Do NOT use NatSpec tags (@return, @param, @dev) — use plain // comments only
10. Keep functions short (max 10-12 local variables) to avoid "Stack too deep" errors — split big functions into helpers
11. Only use valid Solidity types: uint8/16/32/64/128/256, NOT uint252 or other non-standard sizes
12. NEVER use string.length — Solidity strings do NOT have a .length member. Use bytes(myString).length instead`;

    try {
      let code: string;
      if (this.aiProvider === 'gemini') {
        code = await this.generateCodeWithGemini(this.getDirectSolidityPrompt(), fixPrompt);
      } else {
        code = await this.generateCodeWithOllama(this.getDirectSolidityPrompt(), fixPrompt);
      }

      code = this.extractSolidityCode(code);
      this.logger.log(`✅ Fixed Solidity generated (${code.length} chars)`);
      return code;
    } catch (error) {
      this.logger.error(`❌ Solidity fix failed: ${error.message}`);
      throw error;
    }
  }

  /**
   * System prompt optimized for direct Solidity code generation
   */
  private getDirectSolidityPrompt(): string {
    return `You are an expert Solidity developer. Generate a COMPLETE, compilable Solidity smart contract.

ABSOLUTE RULES (violation = failure):
1. Start with: // SPDX-License-Identifier: MIT
2. Then: pragma solidity ^0.8.20;
3. NEVER use "import" statements. ZERO imports. Write ALL code from scratch.
4. NEVER reference OpenZeppelin, ERC20, IERC20, Ownable, ReentrancyGuard or any external contract
5. NEVER use template syntax like {{name}} or {contractName}
6. Use concrete names: "Lottery", "Auction", etc. NOT placeholders
7. Every function must have a complete body
8. All state variables must be declared with types and visibility
9. Include events for all important state changes
10. Include proper require() checks with error messages

CRITICAL SOLIDITY PITFALLS (NEVER do these):
11. NEVER use for-each loops like "for (Type var : array)". Solidity does NOT support this syntax. Use indexed loops: "for (uint i = 0; i < array.length; i++)"
12. NEVER put a mapping inside a struct if you need to assign the struct. Instead, use a separate mapping outside the struct.
13. NEVER hardcode Ethereum addresses like 0xAb8483F... in the contract. Use msg.sender, constructor parameters, or address(0) instead.
14. NEVER try to assign a struct containing a mapping with "= StructName({...})". Initialize struct fields individually.
15. NEVER use .push() on a fixed-size array. Only use .push() on dynamic arrays (declared without a size).
16. NEVER compare strings with ==. Use keccak256(abi.encodePacked(a)) == keccak256(abi.encodePacked(b)).
17. ALWAYS declare mappings as state variables, never inside structs that need assignment.
18. NEVER use NatSpec @return tags unless you specify the exact return variable name first (e.g. @return myVar The description). If unsure, do NOT use @return at all. Prefer plain // comments.
19. NEVER use @dev, @param, @return NatSpec tags — use plain // or /* */ comments only.
20. Keep functions SHORT — max 10-12 local variables per function to avoid "Stack too deep" errors. Split complex logic into helper functions.
21. ONLY use standard Solidity types: uint8, uint16, ..., uint256, int8, ..., int256, bytes1...bytes32. NEVER use non-standard types like uint252, uint12, bytes33, etc.
22. Avoid returning too many values from a single function (max 4-5). Use a struct return instead.
23. NEVER use string.length — Solidity strings do NOT have a .length member. To get string length use bytes(myString).length instead.

For access control, use this inline pattern:
    address public owner;
    modifier onlyOwner() {
        require(msg.sender == owner, "Not owner");
        _;
    }

For reentrancy protection, use this inline pattern:
    bool private _locked;
    modifier nonReentrant() {
        require(!_locked, "Reentrant call");
        _locked = true;
        _;
        _locked = false;
    }

For pseudo-randomness (NOT production-safe):
    uint256(keccak256(abi.encodePacked(block.timestamp, block.prevrandao, msg.sender)))

Output ONLY the complete Solidity code. No markdown, no explanations, no comments before the SPDX line.`;
  }

  /**
   * Direct code generation with Gemini
   */
  private async generateCodeWithGemini(systemPrompt: string, userPrompt: string): Promise<string> {
    const model = this.genAI.getGenerativeModel({
      model: 'gemini-2.5-flash-lite',
      generationConfig: {
        maxOutputTokens: 16384,
      },
    });

    const response = await model.generateContent({
      contents: [{ role: 'user', parts: [{ text: systemPrompt }, { text: userPrompt }] }],
    });

    // gemini-2.5-pro returns thinking parts first — skip them
    const parts2 = response.response.candidates?.[0]?.content?.parts || [];
    const content = parts2
      .filter((p: any) => !p.thought)
      .map((p: any) => p.text || '')
      .join('')
      .trim();
    if (!content) {
      throw new Error('No response from Gemini');
    }
    return content;
  }

  /**
   * Direct code generation with Ollama
   */
  private async generateCodeWithOllama(systemPrompt: string, userPrompt: string): Promise<string> {
    const response = await axios.post(`${this.ollamaUrl}/api/generate`, {
      model: this.ollamaModel,
      stream: false,
      prompt: `${systemPrompt}\n\nUser request: ${userPrompt}`,
      system: systemPrompt,
      options: {
        temperature: 0.2,
        top_p: 0.8,
        num_predict: 4096,
      },
    }, { timeout: 180000 });

    const content = response.data.response;
    if (!content) {
      throw new Error('Empty response from Ollama');
    }
    return content;
  }

  /**
   * Extract Solidity code from LLM response (strip markdown fences etc.)
   */
  private extractSolidityCode(raw: string): string {
    let code = raw;

    // Strip ALL markdown code fences (handles multiple blocks, optional language tag, spaces)
    // Match ```solidity or ``` at start/end, even with spaces or missing newlines
    const codeBlockMatch = raw.match(/```(?:solidity|sol)?\s*\n?([\s\S]*?)```/);
    if (codeBlockMatch) {
      code = codeBlockMatch[1].trim();
    }

    // Safety net: remove any remaining ``` lines that weren't matched
    code = code.replace(/^```(?:solidity|sol)?\s*$/gm, '').replace(/^```\s*$/gm, '');

    // If code still contains non-Solidity preamble, extract from SPDX/pragma
    if (!code.startsWith('//') && !code.startsWith('pragma')) {
      const spdxMatch = code.match(/(\/\/\s*SPDX[\s\S]*)/);
      if (spdxMatch) {
        code = spdxMatch[1].trim();
      } else {
        const pragmaMatch = code.match(/(pragma\s+solidity[\s\S]*)/);
        if (pragmaMatch) {
          code = pragmaMatch[1].trim();
        }
      }
    }

    // POST-PROCESSING: Remove import statements (common LLM mistake)
    // The prompt says "no imports" but LLMs often ignore this
    code = code.split('\n')
      .filter(line => !line.trim().startsWith('import '))
      .join('\n');

    // Remove inheritance from contracts that reference removed imports
    // e.g., "contract Lottery is Ownable, ReentrancyGuard {" → "contract Lottery {"
    code = code.replace(
      /contract\s+(\w+)\s+is\s+[^{]+\{/,
      (match, name) => `contract ${name} {`,
    );

    // Remove calls to super constructors that reference removed imports
    // e.g., "constructor() Ownable(msg.sender) {" → "constructor() {"
    code = code.replace(
      /constructor\s*\(([^)]*)\)\s+\w+\([^)]*\)\s*\{/g,
      (match, params) => `constructor(${params}) {`,
    );

    // Strip {{placeholder}} template syntax - replace with reasonable defaults
    code = code.replace(/\{\{contractName\}\}/g, 'GeneratedContract');
    code = code.replace(/\{\{(\w+)\}\}/g, '0');

    return code.trim();
  }
}
