import { Injectable, Logger } from '@nestjs/common';
import { ConfigService } from '@nestjs/config';
import { GoogleGenerativeAI, GenerativeModel } from '@google/generative-ai';
import { AnalyzeIntentDto } from './dto/analyze-intent.dto';

export interface AnalysisResponse {
    detectedType: string;
    confidenceScore: number;
    summary: string;
    features: string[];
    parameters: Record<string, string | number>;
    risks: string[];
}

@Injectable()
export class AnalysisService {
    private genAI: GoogleGenerativeAI;
    private model: GenerativeModel;
    private ollamaUrl: string;
    private ollamaModel: string;
    private aiProvider: 'gemini' | 'ollama' | 'mock';
    private readonly logger = new Logger(AnalysisService.name);

    constructor(private configService: ConfigService) {
        this.aiProvider = this.configService.get<string>('AI_PROVIDER', 'ollama') as any;
        this.ollamaUrl = this.configService.get<string>('OLLAMA_API_URL', 'http://localhost:11434');
        this.ollamaModel = this.configService.get<string>('OLLAMA_MODEL', 'llama2');

        // Initialize Gemini if configured
        if (this.aiProvider === 'gemini') {
            const apiKey = this.configService.get<string>('GEMINI_API_KEY');
            if (!apiKey) {
                this.logger.warn('GEMINI_API_KEY is not set. Falling back to Ollama.');
                this.aiProvider = 'ollama';
            } else {
                this.genAI = new GoogleGenerativeAI(apiKey);
                this.model = this.genAI.getGenerativeModel({
                    model: "gemini-2.0-flash",
                    generationConfig: {
                        responseMimeType: "application/json",
                    }
                });
            }
        }

        this.logger.log(`AI Provider: ${this.aiProvider} (Ollama: ${this.ollamaUrl})`);
    }

    async analyzeIntent(dto: AnalyzeIntentDto): Promise<AnalysisResponse> {
        this.logger.log(`Analyzing intent for prompt: ${dto.prompt.substring(0, 50)}... (${this.aiProvider})`);

        const systemPrompt = `You are an expert Smart Contract Architect. Your role is to analyze the user's natural language request and extract structured technical requirements. Output ONLY a valid JSON object with no additional text.`;

        const userPrompt = `
Analyze this request and provide structured technical requirements.

User Request: "${dto.prompt}"

Output must be a strictly valid JSON object with this structure (no markdown, no extra text):
{
    "detectedType": "string (e.g., ERC20, DAO, NFT, DeFi)",
    "confidenceScore": number (0-100),
    "summary": "string (professional technical summary)",
    "features": ["string", "string"],
    "parameters": { "paramName": "value" },
    "risks": ["string", "string"]
}`;

        try {
            let result: AnalysisResponse;

            if (this.aiProvider === 'gemini' && this.model) {
                result = await this.analyzeWithGemini(userPrompt);
            } else if (this.aiProvider === 'ollama') {
                result = await this.analyzeWithOllama(userPrompt);
            } else {
                result = this.getSmartMockResponse(dto.prompt);
            }

            this.logger.debug(`Analysis result: ${JSON.stringify(result)}`);
            return result;
        } catch (error: any) {
            this.logger.error(`Error analyzing intent: ${error.message}`);
            this.logger.log('Returning Smart Mock Response due to API error.');
            return this.getSmartMockResponse(dto.prompt);
        }
    }

    private async analyzeWithGemini(prompt: string): Promise<AnalysisResponse> {
        try {
            const result = await this.model.generateContent(prompt);
            const response = result.response;
            const text = response.text();

            if (!text) {
                throw new Error('Empty response from Gemini');
            }

            return JSON.parse(text) as AnalysisResponse;
        } catch (error: any) {
            this.logger.error(`Gemini error: ${error.message}`);
            throw error;
        }
    }

    private async analyzeWithOllama(prompt: string): Promise<AnalysisResponse> {
        try {
            // Strict JSON prompt with low temperature for consistency
            const fullPrompt = `You are an expert Smart Contract Architect. Analyze this request and respond with ONLY valid JSON.

User Request: "${prompt}"

CRITICAL TYPE CLASSIFICATION RULES:
- If request mentions "vote", "ballot", "election", "governance", "dao" -> detectedType MUST be "DAO/Governance" or "Voting"
- If request mentions "token", "coin", "currency", "mint" -> detectedType MUST be "ERC20"
- If request mentions "nft", "art", "collection", "image" -> detectedType MUST be "ERC721"
- If request mentions "multi-sig", "owners", "signatures" -> detectedType MUST be "Multi-Sig Wallet"

INSTRUCTIONS:
1. Extract ALL numeric values mentioned (e.g., 3, 5, 10%)
2. Use CONSISTENT and DESCRIPTIVE parameter keys
3. Ensure confidenceScore is a NUMBER (0-100)
4. Features and risks must be simple, concise strings in arrays
5. Escape all quotes and special characters in string values
6. IMPORTANT: If previous structure is mentioned, MAINTAIN EXACT parameter key names

Respond with this exact JSON structure - DO NOT CHANGE KEY NAMES:
{
    "detectedType": "string (Use specific types based on rules above)",
    "confidenceScore": number (0-100),
    "summary": "string (clear explanation)",
    "features": ["feature1", "feature2"],
    "parameters": { "keyName": "value or number" },
    "risks": ["risk1", "risk2"]
}`;

            const response = await fetch(`${this.ollamaUrl}/api/generate`, {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                },
                body: JSON.stringify({
                    model: this.ollamaModel,
                    prompt: fullPrompt,
                    stream: false,
                    temperature: 0.1, // Lower temperature for more deterministic results
                    top_p: 0.5,
                    num_predict: 500,
                }),
            });

            if (!response.ok) {
                throw new Error(`Ollama API error: ${response.statusText}`);
            }

            const data = await response.json();
            let text = data.response || '';

            // Robust JSON extraction and parsing with fallback
            // Match the first valid JSON object structure
            const jsonMatch = text.match(/\{[\s\S]*\}/);

            if (jsonMatch) {
                let jsonStr = jsonMatch[0];

                try {
                    // 1. Direct parse attempt
                    const parsed = JSON.parse(jsonStr);
                    return this.validateAndFixResponse(parsed);
                } catch (e) {
                    this.logger.debug(`Direct parse failed, attempting repairs: ${e.message}`);

                    // 2. Aggressive Repair Strategy
                    try {
                        // Fix 1: Remove trailing commas before closing braces/brackets
                        jsonStr = jsonStr.replace(/,\s*([}\]])/g, '$1');

                        // Fix 2: Quote unquoted keys (simple implementation)
                        jsonStr = jsonStr.replace(/([{,]\s*)([a-zA-Z0-9_]+)\s*:/g, '$1"$2":');

                        // Fix 3: Remove newlines within strings (basic)
                        jsonStr = jsonStr.replace(/\n(?=(?:[^"]*"[^"]*")*[^"]*$)/g, ' ');

                        const parsed = JSON.parse(jsonStr);
                        return this.validateAndFixResponse(parsed);
                    } catch (e2) {
                        // 3. Fallback: Try to use a JSON repair library approach (simplified custom implementation here) or just fail gracefully
                        // If the error is likely due to truncation (common with local LLMs), try to close the object
                        if (e2.message.includes('Unexpected end of JSON')) {
                            try {
                                jsonStr += '"}'; // Try closing a string and object
                                const parsed = JSON.parse(jsonStr);
                                return this.validateAndFixResponse(parsed);
                            } catch (e3) {
                                try {
                                    jsonStr = jsonStr.substring(0, jsonStr.lastIndexOf(',')) + '}'; // Try truncating last property
                                    const parsed = JSON.parse(jsonStr);
                                    return this.validateAndFixResponse(parsed);
                                } catch (e4) { }
                            }
                        }

                        this.logger.error(`JSON Repair failed: ${e2.message}. Raw: ${jsonStr.substring(0, 100)}...`);
                        throw new Error(`Failed to parse Ollama JSON after repairs: ${e2.message}`);
                    }
                }
            }

            throw new Error('No valid JSON found in Ollama response');
        } catch (error: any) {
            this.logger.error(`Ollama error: ${error.message}`);
            throw error;
        }
    }

    // Validate and normalize AI response
    private validateAndFixResponse(response: any): AnalysisResponse {
        return {
            detectedType: String(response.detectedType || 'Unknown'),
            confidenceScore: Number(response.confidenceScore || 50),
            summary: String(response.summary || ''),
            features: Array.isArray(response.features) ? response.features.map(String) : [],
            parameters: response.parameters && typeof response.parameters === 'object' ? response.parameters : {},
            risks: Array.isArray(response.risks) ? response.risks.map(String) : [],
        };
    }

    private getSmartMockResponse(prompt: string): AnalysisResponse {
        const promptLower = prompt.toLowerCase();
        let mockResponse: AnalysisResponse;

        if (promptLower.includes('vote') || promptLower.includes('dao') || promptLower.includes('governance')) {
            mockResponse = {
                detectedType: 'DAO/Governance',
                confidenceScore: 85,
                summary: 'A decentralized autonomous organization (DAO) structure with voting capabilities and proposal management.',
                features: ['Voting', 'Proposal Creation', 'Quorum', 'Timelock'],
                parameters: {
                    votingPeriod: '3 days',
                    quorumPercentage: '4%',
                    proposalThreshold: '100 tokens',
                },
                risks: ['Governance Attack', 'Low Participation'],
            };
        } else if (promptLower.includes('nft') || promptLower.includes('collection') || promptLower.includes('art')) {
            mockResponse = {
                detectedType: 'ERC721/NFT Collection',
                confidenceScore: 92,
                summary: 'A standard NFT collection implementing ERC721 with metadata support.',
                features: ['Minting', 'URI Storage', 'Royalties (EIP-2981)', 'Enumerable'],
                parameters: {
                    maxSupply: '10000',
                    mintPrice: '0.05 ETH',
                    baseURI: 'ipfs://...',
                },
                risks: ['Metadata Centralization', 'Reentrancy'],
            };
        } else if (promptLower.includes('stake') || promptLower.includes('staking') || promptLower.includes('reward')) {
            mockResponse = {
                detectedType: 'Staking/DeFi',
                confidenceScore: 88,
                summary: 'A staking contract allowing users to lock tokens in exchange for rewards over time.',
                features: ['Staking', 'Rewards Distribution', 'Lockup Period', 'Early Withdrawal Penalty'],
                parameters: {
                    rewardRate: '5% APY',
                    lockDuration: '30 days',
                    stakingToken: 'ERC20',
                },
                risks: ['Slippage', 'Impermanent Loss (if applicable)'],
            };
        } else {
            // Default to ERC20
            mockResponse = {
                detectedType: 'ERC20 Token',
                confidenceScore: 95,
                summary: 'A standard fungible token implementing the ERC20 interface with optional extensions.',
                features: ['Mintable', 'Burnable', 'Ownable', 'Pausable'],
                parameters: {
                    name: 'MyToken',
                    symbol: 'MTK',
                    initialSupply: '1,000,000',
                    decimals: 18,
                },
                risks: ['Centralized Ownership', 'Unlimited Minting'],
            };
        }

        return mockResponse;
    }
}
