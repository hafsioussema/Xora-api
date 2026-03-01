import { GoogleGenerativeAI } from '@google/generative-ai';
import * as dotenv from 'dotenv';
import * as path from 'path';

dotenv.config({ path: '/Users/chkilisaif/4 SIM/PIM/PromptChain-api/.env' });

async function listModels() {
    const geminiKey = process.env.GEMINI_API_KEY;
    if (!geminiKey) {
        console.error('GEMINI_API_KEY not found');
        return;
    }

    const genAI = new GoogleGenerativeAI(geminiKey);
    // There is no direct listModels in the client SDK usually, 
    // but we can try to use the fetch API or just try a few model names.

    const models = [
        'gemini-embedding-001',
        'text-embedding-004'
    ];

    for (const modelName of models) {
        try {
            const model = genAI.getGenerativeModel({ model: modelName });
            const result = await model.embedContent('test');
            console.log(`✅ Model "${modelName}" is available. Dimensions: ${result.embedding.values.length}`);
        } catch (error) {
            console.log(`❌ Model "${modelName}" failed: ${error.message}`);
        }
    }
}

listModels();
