import axios from 'axios';
import { randomUUID } from 'crypto';

const API_URL = 'http://localhost:3000/api/codegen/generate';
const AUTH_TOKEN = process.env.TEST_AUTH_TOKEN; // Requires a valid JWT token

async function runRaceConditionTest() {
  if (!AUTH_TOKEN) {
    console.error('⚠️ Please set TEST_AUTH_TOKEN env variable to a valid JWT.');
    process.exit(1);
  }

  const idempotencyKey = `test-idempotency-${randomUUID()}`;
  console.log(`🚀 Starting race condition test with idempotencyKey: ${idempotencyKey}`);

  const payload = {
    prompt: 'Create a simple ERC20 token for testing idempotency',
    maxIterations: 1
  };

  const headers = {
    'Authorization': `Bearer ${AUTH_TOKEN}`,
    'x-idempotency-key': idempotencyKey,
    'Content-Type': 'application/json'
  };

  const makeRequest = async (index: number) => {
    try {
      console.log(`[Req ${index}] Sending request...`);
      const response = await axios.post(API_URL, payload, { headers });
      console.log(`✅ [Req ${index}] Success! Status: ${response.status}`);
      return { index, status: response.status, data: response.data };
    } catch (error: any) {
      console.log(`❌ [Req ${index}] Failed! Status: ${error.response?.status} - ${error.response?.data?.message || error.message}`);
      return { index, status: error.response?.status, error: error.response?.data };
    }
  };

  // Fire 5 concurrent requests
  const promises = Array.from({ length: 5 }).map((_, i) => makeRequest(i + 1));
  const results = await Promise.all(promises);

  const successes = results.filter(r => r.status === 200 || r.status === 201);
  const conflicts = results.filter(r => r.status === 409);

  console.log('\n📊 --- TEST RESULTS ---');
  console.log(`Successful charges: ${successes.length} (Expected: 1)`);
  console.log(`Conflict rejections: ${conflicts.length} (Expected: 4)`);

  if (successes.length === 1 && conflicts.length === 4) {
    console.log('🎉 Race condition test PASSED! Only 1 request won the lock.');
  } else {
    console.log('⚠️ Test FAILED! Unexpected concurrency behavior.');
  }
}

runRaceConditionTest();
