import { Logger } from '@nestjs/common';
import { HardhatCompilerService } from '../codegen/services/hardhat-compiler.service';
import * as fs from 'fs';
import * as path from 'path';
import * as os from 'os';

// Mock ConfigService
class MockConfigService {
    get(key: string, defaultValue: any) {
        if (key === 'HARDHAT_WORK_DIR') {
            return path.join(process.cwd(), 'test-hardhat-workdir');
        }
        return defaultValue;
    }
}

async function runTest() {
    console.log('🧪 Starting Manual Verification of Hardhat Optimization...');

    // 1. Force full cleanup of the work directory BEFORE initializing service
    const workDir = path.join(process.cwd(), 'test-hardhat-workdir');
    console.log(`🧹 Full cleanup of work directory: ${workDir}`);
    if (fs.existsSync(workDir)) {
        fs.rmSync(workDir, { recursive: true, force: true });
    }

    const configService = new MockConfigService() as any;
    const compiler = new HardhatCompilerService(configService);

    // 2. Define a contract that uses OpenZeppelin
    // This verifies that @openzeppelin/contracts is correctly installed and accessible
    const contractCode = `
// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

import "@openzeppelin/contracts/token/ERC20/ERC20.sol";

contract TestToken is ERC20 {
    constructor() ERC20("TestToken", "TTK") {
        _mint(msg.sender, 1000000 * 10 ** decimals());
    }
}
`;

    // 3. Attempt compilation
    console.log('🔨 Compiling contract with OpenZeppelin imports...');
    const result = await compiler.compileCode(contractCode, 'TestToken');

    if (result.success) {
        console.log('✅ SUCCESS: Contract compiled successfully with OpenZeppelin!');
        console.log('⏱️ Compile time:', result.compileTime, 'ms');
    } else {
        console.error('❌ FAILURE: Compilation failed.');
        console.error('Errors:', result.errors);
        process.exit(1);
    }
}

runTest().catch(console.error);
