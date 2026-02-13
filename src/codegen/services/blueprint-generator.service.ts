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
If the error involves missing functions, ensure you are importing and inheriting from OpenZeppelin correctly.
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
Your task is to generate a detailed blueprint (in JSON format) for a Solidity smart contract based on user requirements.

The blueprint must be valid JSON following this exact structure:
{
  "contractName": "string",
  "description": "string",
  "version": "string",
  "author": "string (optional)",
  "license": "MIT" | "Apache-2.0" | "GPL-3.0" | "ISC",
  "solidityVersion": "^0.8.20",
  "inheritance": ["string array of base contracts"],
  "stateVariables": [
    {
      "name": "string",
      "type": "string (uint256, address, bool, string, etc)",
      "visibility": "public" | "private" | "internal" | "external",
      "isConstant": boolean,
      "isImmutable": boolean,
      "initialValue": "string (optional)",
      "description": "string (optional)"
    }
  ],
  "functions": [
    {
      "name": "string",
      "visibility": "public" | "private" | "internal" | "external",
      "isPayable": boolean,
      "isMutable": boolean (false = view/pure),
      "parameters": [
        {
          "name": "string",
          "type": "string",
          "description": "string (optional)",
          "isArray": boolean
        }
      ],
      "returnTypes": ["string array"],
      "description": "string",
      "modifiers": ["string array like onlyOwner"],
      "body": "string (optional implementation hints)"
    }
  ],
  "events": [
    {
      "name": "string",
      "parameters": [
        {
          "name": "string",
          "type": "string",
          "isArray": boolean
        }
      ]
    }
  ],
  "imports": ["string array like OpenZeppelin imports"],
  "usedLibraries": ["string array"],
  "constructorParams": [constructor parameters],
  "constructorBody": "string (optional implementation hints)",
  "confidence": 85 (0-100 score),
  "warnings": ["string array of any warnings"]
}

Guidelines:
1. Use best practices from OpenZeppelin and modern Solidity patterns.
2. SYSTEM CRITICAL: ALWAYS USE OpenZeppelin contracts for standard functionality (ERC20, ERC721, Ownable, etc.).
   - Example: For ERC20, inherit from '@openzeppelin/contracts/token/ERC20/ERC20.sol'
   - Example: For Access Control, inherit from '@openzeppelin/contracts/access/Ownable.sol'
   - DO NOT re-implement standard logic. Import it.
3. Include necessary security checks and state validations
4. Generate realistic, compilable contracts
5. Ensure proper event emissions for important state changes
6. Include proper access control (Ownable, roles, etc.)
6. Add comprehensive documentation/descriptions
7. Use checked math where appropriate
8. Set confidence score based on clarity of requirements

Return ONLY valid JSON, no additional text.`;
  }

  /**
   * Generate blueprint with Gemini API
   */
  private async generateWithGemini(systemPrompt: string, userPrompt: string): Promise<ContractBlueprint> {
    const model = this.genAI.getGenerativeModel({
      model: 'gemini-2.0-flash',
      generationConfig: {
        responseMimeType: 'application/json',
      },
    });

    const response = await model.generateContent([
      { text: systemPrompt },
      { text: userPrompt },
    ]);

    const content = response.response.candidates?.[0]?.content?.parts?.[0]?.text;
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
}
