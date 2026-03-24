import { Injectable, Logger } from '@nestjs/common';
import { ConfigService } from '@nestjs/config';
import { GoogleGenerativeAI } from '@google/generative-ai';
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
    private genAI: GoogleGenerativeAI | null = null;

    constructor(private configService: ConfigService) {
        const apiKey = this.configService.get<string>('GEMINI_API_KEY');
        if (apiKey) {
            this.genAI = new GoogleGenerativeAI(apiKey);
            this.logger.log('AnalysisService initialized with Gemini SDK');
        }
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
        } catch (firstError) {
            this.logger.warn(`⚠️ First analysis attempt failed: ${firstError.message}, retrying...`);
            // Retry once before falling back — LLM JSON is non-deterministic
            try {
                const analysis = await this.callLLMForAnalysis(dto.prompt);
                this.logger.log(
                    `✅ Analysis complete (retry): type="${analysis.detectedType}", confidence=${analysis.confidenceScore}`,
                );
                return analysis;
            } catch (retryError) {
                this.logger.error(`❌ Analysis failed after retry: ${retryError.message}`);
                // Return a basic fallback analysis
                return this.fallbackAnalysis(dto.prompt);
            }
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

        if (this.genAI) {
            // Use Gemini SDK (same path as code generation — reliable)
            const model = this.genAI.getGenerativeModel({
                model: 'gemini-2.5-flash-lite',
                generationConfig: {
                    temperature: 0.3,
                    maxOutputTokens: 4096,
                    responseMimeType: 'application/json',
                } as any,
            });

            const response = await model.generateContent([
                { text: systemPrompt },
                { text: `User prompt: "${prompt}"` },
            ]);

            // gemini-2.5-pro returns thinking parts first — skip them
            const parts = response.response.candidates?.[0]?.content?.parts || [];
            const text = parts
                .filter((p: any) => !p.thought)
                .map((p: any) => p.text || '')
                .join('')
                .trim();

            if (!text) {
                throw new Error('Empty response from Gemini');
            }

            // Parse JSON from the response (with repair for common LLM mistakes)
            return this.extractAndParseJson(text);
        }

        // If no API key, use fallback
        this.logger.warn('⚠️ No Gemini API key configured, using fallback analysis');
        return this.fallbackAnalysis(prompt);
    }

    /**
     * Extract JSON from LLM text and repair common formatting issues.
     */
    private extractAndParseJson(text: string): AnalysisResponse {
        // 1. Try to find a JSON block in the response
        let jsonStr: string | null = null;

        // Strip markdown code fences if present
        const fenceMatch = text.match(/```(?:json)?\s*\n([\s\S]*?)```/);
        if (fenceMatch) {
            jsonStr = fenceMatch[1].trim();
        }

        if (!jsonStr) {
            // Greedy match outermost { ... }
            const braceMatch = text.match(/\{[\s\S]*\}/);
            if (braceMatch) {
                jsonStr = braceMatch[0];
            }
        }

        if (!jsonStr) {
            throw new Error('No JSON found in LLM response');
        }

        // 2. Try parsing as-is first
        try {
            return JSON.parse(jsonStr) as AnalysisResponse;
        } catch {
            // Continue to repair
        }

        // 3. Repair common LLM JSON mistakes
        let repaired = jsonStr;

        // Remove single-line comments (// ...) but NOT inside strings
        repaired = repaired.replace(/\/\/[^\n]*/g, '');

        // Remove multi-line comments (/* ... */)
        repaired = repaired.replace(/\/\*[\s\S]*?\*\//g, '');

        // Fix literal (unescaped) newlines inside string values:
        // Replace any newline that appears between unmatched quotes with \\n
        repaired = this.escapeNewlinesInStrings(repaired);

        // Remove trailing commas before } or ]
        repaired = repaired.replace(/,\s*([}\]])/g, '$1');

        // Replace single-quoted strings with double-quoted strings
        repaired = repaired.replace(/'([^'\n]*)'/g, '"$1"');

        // Remove control characters (except \n, \t, \r)
        repaired = repaired.replace(/[\x00-\x08\x0B\x0C\x0E-\x1F]/g, '');

        // Fix missing commas between properties: }\n"key" or ]\n"key" or "value"\n"key"
        repaired = repaired.replace(/(["}\]])\s*\n\s*(")/g, '$1,\n$2');

        // Fix unquoted keys: { key: "value" } -> { "key": "value" }
        repaired = repaired.replace(/([{,]\s*)([a-zA-Z_][a-zA-Z0-9_]*)\s*:/g, '$1"$2":');

        // Fix doubled double-quotes from nested repairs: ""value"" -> "value"
        repaired = repaired.replace(/""+/g, '"');

        // 4. Try parsing the repaired JSON
        try {
            return JSON.parse(repaired) as AnalysisResponse;
        } catch (e) {
            // 5. More aggressive repair: strip everything that isn't valid JSON structure
            try {
                const aggressive = this.aggressiveJsonRepair(repaired);
                return JSON.parse(aggressive) as AnalysisResponse;
            } catch {
                // fall through
            }

            // 6. Last resort: try to extract balanced braces
            const balanced = this.extractBalancedJson(repaired);
            if (balanced && balanced !== repaired) {
                try {
                    return JSON.parse(balanced) as AnalysisResponse;
                } catch {
                    // fall through
                }
            }

            // 7. If all repair fails, return fallback instead of throwing
            this.logger.warn(`⚠️ JSON repair failed, using fallback analysis`);
            throw new Error(`Failed to parse LLM JSON after repair: ${(e as Error).message}`);
        }
    }

    /**
     * Escape literal newlines that appear inside JSON string values.
     * LLMs often output multi-line strings without properly escaping newlines.
     */
    private escapeNewlinesInStrings(json: string): string {
        const chars = json.split('');
        const result: string[] = [];
        let inString = false;
        let escaped = false;

        for (let i = 0; i < chars.length; i++) {
            const ch = chars[i];
            if (escaped) {
                escaped = false;
                result.push(ch);
                continue;
            }
            if (ch === '\\') {
                escaped = true;
                result.push(ch);
                continue;
            }
            if (ch === '"') {
                inString = !inString;
                result.push(ch);
                continue;
            }
            if (inString && ch === '\n') {
                result.push('\\n');
                continue;
            }
            if (inString && ch === '\r') {
                result.push('\\r');
                continue;
            }
            if (inString && ch === '\t') {
                result.push('\\t');
                continue;
            }
            result.push(ch);
        }
        return result.join('');
    }

    /**
     * Aggressive JSON repair — try to rebuild from key-value pairs.
     */
    private aggressiveJsonRepair(text: string): string {
        // Try to close any unclosed strings, arrays, or objects
        let result = text;

        // Count unmatched braces/brackets
        let braces = 0;
        let brackets = 0;
        let inStr = false;
        let esc = false;

        for (const ch of result) {
            if (esc) { esc = false; continue; }
            if (ch === '\\') { esc = true; continue; }
            if (ch === '"') { inStr = !inStr; continue; }
            if (inStr) continue;
            if (ch === '{') braces++;
            if (ch === '}') braces--;
            if (ch === '[') brackets++;
            if (ch === ']') brackets--;
        }

        // Close unclosed strings
        if (inStr) result += '"';

        // Close unclosed arrays and objects
        while (brackets > 0) { result += ']'; brackets--; }
        while (braces > 0) { result += '}'; braces--; }

        // Remove trailing commas again (closing may have created new ones)
        result = result.replace(/,\s*([}\]])/g, '$1');

        return result;
    }

    /**
     * Extract balanced JSON object from a string by brace counting.
     */
    private extractBalancedJson(text: string): string | null {
        const start = text.indexOf('{');
        if (start === -1) return null;

        let depth = 0;
        let inString = false;
        let escape = false;

        for (let i = start; i < text.length; i++) {
            const ch = text[i];
            if (escape) {
                escape = false;
                continue;
            }
            if (ch === '\\') {
                escape = true;
                continue;
            }
            if (ch === '"') {
                inString = !inString;
                continue;
            }
            if (inString) continue;
            if (ch === '{') depth++;
            if (ch === '}') {
                depth--;
                if (depth === 0) {
                    return text.substring(start, i + 1);
                }
            }
        }
        return null;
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

