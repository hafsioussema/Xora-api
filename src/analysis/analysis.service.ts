import { Injectable, Logger } from '@nestjs/common';
import { ConfigService } from '@nestjs/config';
import { AnalyzeIntentDto } from './dto/analyze-intent.dto';

export interface AnalysisResponse {
    detectedType: string;
    summary: string;
    features: string[];
    parameters: Record<string, any>;
    risks: string[];
    suggestions: string[];
    advice: string[];
    confidenceScore: number;
    category: string;
    complexity: string;
    suggestedName: string;
}

@Injectable()
export class AnalysisService {
    private readonly logger = new Logger(AnalysisService.name);
    private readonly apiKey: string;
    private readonly apiUrl: string;

    constructor(private configService: ConfigService) {
        this.apiKey =
            this.configService.get<string>('OPENAI_API_KEY') ||
            this.configService.get<string>('GEMINI_API_KEY') ||
            '';
        this.apiUrl =
            this.configService.get<string>('LLM_API_URL') ||
            'https://generativelanguage.googleapis.com/v1beta';
    }

    /**
     * Analyze user intent from a natural language prompt
     */
    async analyzeIntent(dto: AnalyzeIntentDto): Promise<AnalysisResponse> {
        this.logger.log(`🔍 Analyzing intent for: "${dto.prompt.substring(0, 80)}..."`);

        try {
            const analysis = await this.callLLMForAnalysis(dto.prompt);
            this.logger.log(
                `✅ Analysis complete: type="${analysis.detectedType}", confidence=${analysis.confidenceScore}`,
            );
            return analysis;
        } catch (error) {
            this.logger.error(`❌ Analysis failed: ${error.message}`);
            // Return a basic fallback analysis
            return this.fallbackAnalysis(dto.prompt);
        }
    }

    /**
     * Call the LLM API to analyze the user's intent
     */
    private async callLLMForAnalysis(prompt: string): Promise<AnalysisResponse> {
        const systemPrompt = `You are a smart contract analysis AI. Given a user's natural language description, analyze their intent and extract:
1. detectedType: The type of smart contract (e.g., "ERC20", "ERC721", "DAO", "Staking", "Marketplace", etc.)
2. summary: A brief, clear summary of what the user wants (1-2 sentences)
3. features: An array of detected features (e.g., ["mint", "burn", "pause", "ownership"])
4. parameters: Key parameters mentioned (e.g., { "name": "MyToken", "symbol": "MTK", "initialSupply": "1000000" })
5. risks: An array of potential security risks or concerns for this type of contract (e.g., ["Reentrancy vulnerability if external calls are made", "Front-running risk on voting"])
6. suggestions: An array of actionable suggestions to improve the contract (e.g., ["Add a timelock for governance actions", "Implement a withdrawal pattern instead of direct transfers"])
7. advice: An array of beginner-friendly tips and best practices (e.g., ["Consider adding an emergency pause function", "Test thoroughly on a testnet before deploying to mainnet"])
8. confidenceScore: How confident you are in the analysis (0-100)
9. category: The broad category ("token", "nft", "defi", "governance", "security", "utility")
10. complexity: The complexity level ("beginner", "intermediate", "advanced")
11. suggestedName: A suggested contract name in PascalCase

IMPORTANT: Always provide at least 2 items for risks, suggestions, and advice. These help non-technical users understand what they are building.

Respond ONLY with valid JSON matching this structure.`;

        const apiKey = this.configService.get<string>('GEMINI_API_KEY');

        if (apiKey) {
            // Use Gemini API
            const response = await fetch(
                `${this.apiUrl}/models/gemini-2.5-flash:generateContent?key=${apiKey}`,
                {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        contents: [
                            {
                                parts: [
                                    { text: `${systemPrompt}\n\nUser prompt: "${prompt}"` },
                                ],
                            },
                        ],
                        generationConfig: {
                            temperature: 0.3,
                            maxOutputTokens: 1024,
                        },
                    }),
                },
            );

            if (!response.ok) {
                throw new Error(`Gemini API error: ${response.status} ${response.statusText}`);
            }

            const data = await response.json();
            const text = data.candidates?.[0]?.content?.parts?.[0]?.text || '';

            // Parse JSON from the response
            const jsonMatch = text.match(/\{[\s\S]*\}/);
            if (!jsonMatch) {
                throw new Error('No JSON found in LLM response');
            }

            return JSON.parse(jsonMatch[0]) as AnalysisResponse;
        }

        // If no API key, use fallback
        this.logger.warn('⚠️ No LLM API key configured, using fallback analysis');
        return this.fallbackAnalysis(prompt);
    }

    /**
     * Fallback analysis when LLM is unavailable.
     * Returns a generic result without hardcoded type classification.
     * The prompt will still be passed directly to the Solidity generator
     * which will interpret it freely.
     */
    private fallbackAnalysis(prompt: string): AnalysisResponse {
        const lower = prompt.toLowerCase();
        const features: string[] = [];
        const parameters: Record<string, any> = {};

        // Extract features dynamically from common keywords (not tied to any type)
        const featureKeywords = [
            'mint', 'burn', 'pause', 'owner', 'snapshot', 'permit',
            'vote', 'voting', 'royalt', 'whitelist', 'allowlist',
            'tax', 'fee', 'vesting', 'airdrop', 'upgrade', 'proxy',
            'stake', 'staking', 'lock', 'unlock', 'transfer', 'approve',
            'withdraw', 'deposit', 'reward', 'penalty', 'deadline',
        ];
        for (const kw of featureKeywords) {
            if (lower.includes(kw)) features.push(kw);
        }

        // Extract name
        const nameMatch = prompt.match(/called\s+["']?(\w+)["']?/i) ||
            prompt.match(/named?\s+["']?(\w+)["']?/i);
        if (nameMatch) {
            parameters['contractName'] = nameMatch[1];
            parameters['name'] = nameMatch[1];
        }

        // Extract symbol
        const symbolMatch = prompt.match(/symbol\s+["']?(\w{2,5})["']?/i);
        if (symbolMatch) {
            parameters['symbol'] = symbolMatch[1].toUpperCase();
        }

        // Extract supply
        const supplyMatch = prompt.match(/supply\s+(?:of\s+)?([0-9,]+)/i);
        if (supplyMatch) {
            parameters['initialSupply'] = supplyMatch[1].replace(/,/g, '');
        }

        return {
            detectedType: 'Custom',
            summary: `Generate a smart contract based on user requirements: ${prompt.substring(0, 120)}`,
            features,
            parameters,
            risks: ['Review the contract logic carefully before deploying', 'Consider potential reentrancy if using external calls'],
            suggestions: ['Add access control to sensitive functions', 'Include events for all state changes'],
            advice: ['Always test on a testnet before deploying to mainnet', 'Consider having the contract audited by a professional'],
            confidenceScore: 60,
            category: 'custom',
            complexity: 'intermediate',
            suggestedName: parameters['contractName'] || 'GeneratedContract',
        };
    }
}

