import axios from 'axios';

const API_URL = 'http://localhost:3001/api';
const BOT_TOKEN = '8119030050:AAFdkOrddQ_EFpnkvyAUW_CVIGuGB_KG2yk';

async function runTest() {
    try {
        // 1. Register
        const email = `test-${Date.now()}@example.com`;
        const password = 'Password@123';
        console.log(`Registering user: ${email}`);

        await axios.post(`${API_URL}/auth/register`, {
            email,
            password,
            firstName: 'Test',
            lastName: 'User'
        });

        // 2. Login
        console.log('Logging in...');
        const loginRes = await axios.post(`${API_URL}/auth/login`, {
            email,
            password
        });
        const token = loginRes.data.access_token;
        console.log('Got token:', token ? 'YES' : 'NO');

        // 3. Create Workflow
        console.log('Creating workflow...');
        const workflowRes = await axios.post(
            `${API_URL}/workflows`,
            {
                name: 'Test Deployment Bot',
                description: 'Automated test deployment',
                triggerType: 'telegram',
                templateId: 'telegram/command-bot',
                metadata: {
                    telegramBotToken: BOT_TOKEN,
                    prompt: 'Command bot test',
                    commands: [
                        { command: '/price', description: 'Check token price', response: 'The current price is 1.23 USDT' },
                        { command: '/status', description: 'Bot status', response: 'All systems operational!' }
                    ]
                },
                isActive: true
            },
            {
                headers: { Authorization: `Bearer ${token}` }
            }
        );

        console.log('Workflow Creation Response:', JSON.stringify(workflowRes.data, null, 2));

        if (workflowRes.data.n8nActive) {
            console.log('✅ SUCCESS: Workflow is active in n8n!');
            console.log(`N8n Workflow ID: ${workflowRes.data.n8nWorkflowId}`);
        } else {
            console.error('❌ FAILURE: Workflow created but not active in n8n.');
        }

    } catch (error: any) {
        console.error('❌ Error:', error.response?.data || error.message);
    }
}

runTest();
