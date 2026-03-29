import { Injectable, Logger } from '@nestjs/common';
import { ConfigService } from '@nestjs/config';
import Groq from 'groq-sdk';
import { Readable } from 'stream';
import * as fs from 'fs';
import * as path from 'path';
import * as os from 'os';

/**
 * Speech-to-text service using Groq Whisper model
 */
@Injectable()
export class SpeechToTextService {
    private readonly logger = new Logger(SpeechToTextService.name);
    private groq: Groq;

    constructor(private configService: ConfigService) {
        const groqKey = this.configService.get<string>('GROQ_API_KEY');
        if (groqKey) {
            this.groq = new Groq({ apiKey: groqKey });
        } else {
            this.logger.warn('GROQ_API_KEY not configured. Speech-to-text will not work.');
        }
    }

    /**
     * Transcribe audio to text using Groq Whisper
     * @param audioBuffer Audio file buffer
     * @param filename Audio filename (e.g., 'audio.wav', 'audio.mp3')
     * @returns Transcribed text
     */
    async transcribeAudio(audioBuffer: Buffer, filename: string = 'audio.wav'): Promise<string> {
        if (!this.groq) {
            throw new Error('Groq API key not configured');
        }

        let tempFilePath: string | null = null;

        try {
            this.logger.log(`🎤 Transcribing audio file: ${filename}`);

            // Write buffer to temporary file
            tempFilePath = path.join(os.tmpdir(), `groq-${Date.now()}-${filename}`);
            fs.writeFileSync(tempFilePath, audioBuffer);

            // Create read stream for the temporary file
            const fileStream = fs.createReadStream(tempFilePath);

            // Call Groq Whisper API with the stream
            const transcription = await this.groq.audio.transcriptions.create({
                file: fileStream as any,
                model: 'whisper-large-v3-turbo',
                language: 'en',
            });

            const text = transcription.text.trim();
            this.logger.log(`✅ Transcription complete: "${text.substring(0, 100)}..."`);

            return text;
        } catch (error) {
            this.logger.error(`Failed to transcribe audio: ${error.message}`);
            throw error;
        } finally {
            // Clean up temporary file
            if (tempFilePath && fs.existsSync(tempFilePath)) {
                try {
                    fs.unlinkSync(tempFilePath);
                    this.logger.debug(`🗑️ Cleaned up temporary file: ${tempFilePath}`);
                } catch (cleanupError) {
                    this.logger.warn(`Failed to clean up temp file: ${cleanupError.message}`);
                }
            }
        }
    }

    /**
     * Transcribe audio stream to text
     * @param stream Audio stream
     * @param filename Audio filename
     * @returns Transcribed text
     */
    async transcribeStream(stream: Readable, filename: string = 'audio.wav'): Promise<string> {
        if (!this.groq) {
            throw new Error('Groq API key not configured');
        }

        try {
            this.logger.log(`🎤 Transcribing audio stream: ${filename}`);

            // Convert stream to buffer
            const chunks: Buffer[] = [];
            for await (const chunk of stream) {
                chunks.push(chunk);
            }
            const audioBuffer = Buffer.concat(chunks);

            return this.transcribeAudio(audioBuffer, filename);
        } catch (error) {
            this.logger.error(`Failed to transcribe audio stream: ${error.message}`);
            throw error;
        }
    }
}
