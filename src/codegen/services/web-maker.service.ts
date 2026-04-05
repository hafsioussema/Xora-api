import { Injectable, Logger, HttpException, HttpStatus } from '@nestjs/common';
import { ConfigService } from '@nestjs/config';
import { GoogleGenerativeAI } from '@google/generative-ai';
import axios from 'axios';

@Injectable()
export class WebMakerService {
  private genAI: GoogleGenerativeAI;
  private ollamaUrl: string;
  private ollamaModel: string;
  private aiProvider: 'gemini' | 'ollama' | 'mock';
  private readonly logger = new Logger(WebMakerService.name);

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

    this.logger.log(`WebMakerService initialized with provider: ${this.aiProvider}`);
  }

  private getSystemPrompt(): string {
    return `
You are an expert Frontend AI Web Developer, acting like v0.dev.
Your goal is to generate pure, working React components styled with Tailwind CSS based on the user's prompt.
You MUST output ONLY valid JSX/TSX code. Do NOT wrap it in markdown code blocks like \`\`\`jsx. 
Do NOT include any explanations, greetings, or conclusions. Only output the code.
The code must be a single file starting with 'import React from "react";' and ending with 'export default function App() { ... }'.
You have access to Lucide icons via 'lucide-react' (e.g. import { Home, Settings } from 'lucide-react').
Ensure the Tailwind classes are correct and visually appealing. Use modern UI practices (cards, shadows, rounded corners, nice typography).
    `.trim();
  }

  async generateReactComponent(prompt: string, context?: any): Promise<string> {
    this.logger.log(`🎨 WebMaker generating component for prompt: "${prompt.substring(0, 50)}..."`);
    
    // Add Smart Contract context if provided
    let fullPrompt = `USER PROMPT: ${prompt}\n`;
    if (context && context.abi) {
        fullPrompt += `\nADDITIONAL CONTEXT (Smart Contract ABI to integrate):\n${JSON.stringify(context.abi)}\n`;
    }

    const systemPrompt = this.getSystemPrompt();

    try {
      let rawCode: string;

      if (this.aiProvider === 'gemini') {
        rawCode = await this.generateWithGemini(systemPrompt, fullPrompt);
      } else {
        rawCode = await this.generateWithOllama(systemPrompt, fullPrompt);
      }

      // Cleanup: remove markdown block markers if LLM still outputs them
      rawCode = rawCode.replace(/^\`\`\`(jsx|tsx|typescript|javascript|react)?\\n?/gi, '');
      rawCode = rawCode.replace(/\`\`\`$/gi, '');

      return rawCode.trim();

    } catch (error) {
      this.logger.error(`Error generating Web UI: ${error.message}`);
      throw new HttpException('Failed to generate React component', HttpStatus.INTERNAL_SERVER_ERROR);
    }
  }

  private async generateWithGemini(systemPrompt: string, userPrompt: string): Promise<string> {
    if (!this.genAI) throw new Error('Gemini API key is not configured');
    const model = this.genAI.getGenerativeModel({ model: 'gemini-1.5-pro' });
    const result = await model.generateContent([
      { text: systemPrompt },
      { text: userPrompt }
    ]);
    return result.response.text();
  }

  private async generateWithOllama(systemPrompt: string, userPrompt: string): Promise<string> {
    const response = await axios.post(`${this.ollamaUrl}/api/generate`, {
      model: this.ollamaModel,
      prompt: `${systemPrompt}\n\n${userPrompt}`,
      stream: false,
    });
    return response.data.response;
  }
}
