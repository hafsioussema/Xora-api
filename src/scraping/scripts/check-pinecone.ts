import { Pinecone } from '@pinecone-database/pinecone';
import * as dotenv from 'dotenv';
import * as path from 'path';

dotenv.config({ path: path.join(__dirname, '../../.env') });

async function checkStats() {
    const pineconeKey = process.env.PINECONE_API_KEY;
    const indexName = process.env.PINECONE_INDEX_NAME || 'promptchain-workflows';

    if (!pineconeKey) {
        console.error('PINECONE_API_KEY not found');
        return;
    }

    const pc = new Pinecone({ apiKey: pineconeKey });
    const index = pc.index(indexName);

    try {
        const stats = await index.describeIndexStats();
        console.log('Index Stats:', JSON.stringify(stats, null, 2));
    } catch (error) {
        console.error('Error getting stats:', error.message);
    }
}

checkStats();
