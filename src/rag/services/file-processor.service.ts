import { Injectable } from '@nestjs/common';
import * as mammoth from 'mammoth';
import * as fs from 'fs/promises';
import { RecursiveCharacterTextSplitter } from '@langchain/textsplitters';

interface ProcessedDocument {
    filename: string;
    content: string;
    chunks: Array<{
        text: string;
        metadata: {
            filename: string;
            chunkIndex: number;
            totalChunks: number;
            pageNumber?: number;
        };
    }>;
    tokenCount: number;
}

@Injectable()
export class FileProcessorService {
    private textSplitter: RecursiveCharacterTextSplitter;

    constructor() {
        this.textSplitter = new RecursiveCharacterTextSplitter({
            chunkSize: 1000,        // ~250 words
            chunkOverlap: 200,      // Overlap for context
            separators: ['\n\n', '\n', '. ', ' ', '']
        });
    }

    async processFile(
        filePath: string,
        filename: string,
        mimeType: string
    ): Promise<ProcessedDocument> {
        let text: string;

        // Extract text based on file type
        switch (mimeType) {
            case 'application/pdf':
                text = await this.extractTextFromPDF(filePath);
                break;

            case 'application/vnd.openxmlformats-officedocument.wordprocessingml.document':
            case 'application/msword':
                text = await this.extractTextFromDOCX(filePath);
                break;

            case 'text/plain':
            case 'text/markdown':
                text = await this.extractTextFromText(filePath);
                break;

            default:
                throw new Error(`Unsupported file type: ${mimeType}`);
        }

        // Clean text
        text = this.cleanText(text);

        // Split into chunks
        const chunks = await this.chunkText(text, filename);

        // Estimate tokens
        const tokenCount = this.estimateTokenCount(text);

        return {
            filename,
            content: text,
            chunks,
            tokenCount
        };
    }

    private async extractTextFromPDF(filePath: string): Promise<string> {
        const dataBuffer = await fs.readFile(filePath);

        try {
            // pdf-parse v2.x requires instantiation of the PDFParse class
            const { PDFParse } = require('pdf-parse');
            if (PDFParse && typeof PDFParse === 'function') {
                const pdf = new PDFParse({ data: dataBuffer });
                const result = await pdf.getText();
                return result.text;
            }
        } catch (error) {
            console.error('Failed to parse PDF using PDFParse class API:', error);
        }

        // Fallback or explicit throw if class wasn't found
        throw new Error('Could not initialize PDFParse. Ensure pdf-parse >= 2.x is installed.');
    }

    private async extractTextFromDOCX(filePath: string): Promise<string> {
        const dataBuffer = await fs.readFile(filePath);
        const result = await mammoth.extractRawText({ buffer: dataBuffer });
        return result.value;
    }

    private async extractTextFromText(filePath: string): Promise<string> {
        return fs.readFile(filePath, 'utf-8');
    }

    private cleanText(text: string): string {
        return text
            .replace(/\r\n/g, '\n')           // Normalize line endings
            .replace(/\n{3,}/g, '\n\n')       // Remove excessive newlines
            .replace(/[^\S\n]+/g, ' ')        // Normalize whitespace
            .trim();
    }

    private async chunkText(
        text: string,
        filename: string
    ): Promise<Array<{ text: string; metadata: any }>> {
        const docs = await this.textSplitter.createDocuments([text]);

        return docs.map((doc, index) => ({
            text: doc.pageContent,
            metadata: {
                filename,
                chunkIndex: index,
                totalChunks: docs.length
            }
        }));
    }

    private estimateTokenCount(text: string): number {
        // Rough estimate: 1 token ≈ 4 characters
        return Math.ceil(text.length / 4);
    }
}
