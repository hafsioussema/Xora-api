import { Injectable, Logger } from '@nestjs/common';
import { ConfigService } from '@nestjs/config';
import Groq from 'groq-sdk';
import { IAiProvider } from '../../interfaces/ai-provider.interface';

@Injectable()
export class GroqProvider implements IAiProvider {
    private readonly logger = new Logger(GroqProvider.name);
    private groq: Groq;

    constructor(private configService: ConfigService) {
        const apiKey = this.configService.get<string>('GROQ_API_KEY');
        if (!apiKey) {
            this.logger.warn('GROQ_API_KEY is not set. AI features will not work.');
        }
        this.groq = new Groq({ apiKey });
    }

    async generateWorkflow(prompt: string): Promise<any> {
        this.logger.log(`Generating workflow for prompt: ${prompt}`);

        try {
            const completion = await this.groq.chat.completions.create({
                messages: [
                    {
                        role: 'system',
                        content: `You are an expert n8n workflow generator. 
            Your task is to convert user descriptions into valid n8n workflow JSON.
            Return ONLY the valid JSON object, no markdown formatting, no explanations.
            The JSON must follow the standard n8n workflow structure.`,
                    },
                    {
                        role: 'user',
                        content: prompt,
                    },
                ],
                model: 'llama-3.3-70b-versatile',
                temperature: 0.5,
                max_tokens: 4096,
            });

            const content = completion.choices[0]?.message?.content;
            if (!content) {
                throw new Error('Empty response from Groq');
            }

            // Basic cleanup to ensure we get valid JSON
            const jsonString = content.replace(/```json\n?|```/g, '').trim();
            return JSON.parse(jsonString);

        } catch (error) {
            this.logger.error('Failed to generate workflow', error);
            throw error;
        }
    }
}
