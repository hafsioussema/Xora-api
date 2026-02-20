import { Injectable, Logger } from '@nestjs/common';
import { ConfigService } from '@nestjs/config';
import { CompilationResult, CompilationError } from '../interfaces/blueprint.interface';
import { execSync, spawn } from 'child_process';
import * as fs from 'fs';
import * as path from 'path';
import * as os from 'os';

@Injectable()
export class HardhatCompilerService {
  private readonly logger = new Logger(HardhatCompilerService.name);
  private workDir: string;
  private projectSetup = false;

  constructor(private configService: ConfigService) {
    this.workDir = this.configService.get<string>(
      'HARDHAT_WORK_DIR',
      path.join(os.tmpdir(), 'promptchain-hardhat'),
    );
  }

  /**
   * Initialize Hardhat project if not already done
   */
  private async initializeHardhatProject(): Promise<void> {
    if (this.projectSetup) return;

    try {
      if (!fs.existsSync(this.workDir)) {
        fs.mkdirSync(this.workDir, { recursive: true });
        this.logger.log(`📁 Created work directory: ${this.workDir}`);
      }

      const contractsDir = path.join(this.workDir, 'contracts');
      if (!fs.existsSync(contractsDir)) {
        fs.mkdirSync(contractsDir, { recursive: true });
      }

      // Create hardhat.config.js if doesn't exist
      const hardhatConfigPath = path.join(this.workDir, 'hardhat.config.js');
      if (!fs.existsSync(hardhatConfigPath)) {
        const hardhatConfig = this.generateHardhatConfig();
        fs.writeFileSync(hardhatConfigPath, hardhatConfig);
        this.logger.log('📝 Created hardhat.config.js');
      }

      // Create package.json if doesn't exist
      const packageJsonPath = path.join(this.workDir, 'package.json');
      if (!fs.existsSync(packageJsonPath)) {
        const packageJson = {
          name: 'promptchain-hardhat',
          version: '1.0.0',
          private: true,
          scripts: {
            compile: 'hardhat compile',
          },
          type: "module",
        };
        fs.writeFileSync(packageJsonPath, JSON.stringify(packageJson, null, 2));

        // Install dependencies
        this.logger.log('📦 Installing Hardhat dependencies...');
        try {
          execSync('npm install --save-dev hardhat@^2.28.6 @nomicfoundation/hardhat-toolbox@^6.1.0 @openzeppelin/contracts', {
            cwd: this.workDir,
            stdio: 'pipe',
          });
          this.logger.log('✅ Dependencies installed');
        } catch (error) {
          this.logger.warn('⚠️ Dependency installation failed, will attempt compilation anyway');
        }
      }

      this.projectSetup = true;
      this.logger.log('✅ Hardhat project initialized');
    } catch (error) {
      this.logger.error(`❌ Failed to initialize Hardhat: ${error.message}`);
      throw error;
    }
  }

  /**
   * Compile Solidity code using Hardhat
   */
  async compileCode(solidityCode: string, contractName: string): Promise<CompilationResult> {
    this.logger.log(`🔨 Compiling ${contractName} with Hardhat...`);
    const startTime = Date.now();
    const contractsDir = path.join(this.workDir, 'contracts');
    const contractPath = path.join(contractsDir, `${contractName}.sol`);
    try {
      // Initialize project if needed
      await this.initializeHardhatProject();

      // CRITICAL: Clean contracts dir — remove ALL other .sol files to prevent
      // old broken contracts from poisoning the compilation.
      if (fs.existsSync(contractsDir)) {
        const existingFiles = fs.readdirSync(contractsDir).filter(f => f.endsWith('.sol'));
        for (const file of existingFiles) {
          const filePath = path.join(contractsDir, file);
          try {
            fs.unlinkSync(filePath);
          } catch (e) {
            this.logger.warn(`⚠️ Failed to remove old contract: ${file}`);
          }
        }
        // Also clean artifacts & cache to force fresh compilation
        const artifactsDir = path.join(this.workDir, 'artifacts');
        const cacheDir = path.join(this.workDir, 'cache');
        for (const dir of [artifactsDir, cacheDir]) {
          if (fs.existsSync(dir)) {
            try {
              fs.rmSync(dir, { recursive: true, force: true });
            } catch (e) {
              this.logger.warn(`⚠️ Failed to clean dir: ${dir}`);
            }
          }
        }
        this.logger.log(`🧹 Cleaned contracts directory for fresh compilation`);
      }

      // Write contract file
      fs.writeFileSync(contractPath, solidityCode);
      this.logger.log(`📝 Wrote contract to ${contractPath}`);

      // Try Hardhat compile (non-interactive)
      let compileOutput = '';
      let compileError = '';
      let hasArtifact = false;
      try {
        compileOutput = execSync('CI=true npx hardhat compile --quiet', {
          cwd: this.workDir,
          encoding: 'utf-8',
          stdio: 'pipe',
        });
      } catch (error) {
        // IMPORTANT: Hardhat outputs errors to stderr, check it first.
        // error.stdout may be an empty string (falsy) while stderr has the actual errors.
        const errStderr = (error.stderr || '').toString().trim();
        const errStdout = (error.stdout || '').toString().trim();
        compileError = errStderr || errStdout || error.message || 'Unknown compilation error';
        this.logger.warn(`⚠️ Hardhat initial compile failed: ${compileError.substring(0, 200)}`);

        // Single retry: sometimes Hardhat fails due to transient install/lock issues.
        this.logger.warn('⚠️ Retrying once before falling back');
        try {
          // Retry with verbose stack traces to help debug intermittent failures
          compileOutput = execSync('CI=true npx hardhat compile --show-stack-traces', {
            cwd: this.workDir,
            encoding: 'utf-8',
            stdio: 'pipe',
          });
          // clear previous error if retry succeeded
          compileError = '';
        } catch (err2) {
          // preserve original error plus retry output for debugging
          const retryStderr = (err2.stderr || '').toString().trim();
          const retryStdout = (err2.stdout || '').toString().trim();
          const retryOut = retryStderr || retryStdout || err2.message || '';
          compileError = `${compileError}\n[retry] ${retryOut}`;
        }
      }

      // Check for artifacts
      const artifactsDir = path.join(this.workDir, 'artifacts', 'contracts', `${contractName}.sol`);
      if (fs.existsSync(artifactsDir)) {
        const jsonFiles = fs.readdirSync(artifactsDir).filter((f) => f.endsWith('.json'));
        hasArtifact = jsonFiles.length > 0;
        if (hasArtifact) {
          const artifactPath = path.join(artifactsDir, `${contractName}.json`);
          if (fs.existsSync(artifactPath)) {
            const artifact = JSON.parse(fs.readFileSync(artifactPath, 'utf-8'));
            return {
              success: true,
              code: solidityCode,
              abi: JSON.stringify(artifact.abi, null, 2),
              bytecode: artifact.bytecode || '',
              compileTime: Date.now() - startTime,
            };
          }
        }
      }

      // If Hardhat failed, log details and fallback to solc-js
      this.logger.warn('⚠️ Hardhat compile failed or no artifact found, falling back to solc-js');
      if (compileError && compileError.toString) {
        try {
          const CE = compileError.toString();
          this.logger.error(`[Hardhat compile output]\n${CE}`);
          // also persist to a temp file for easier inspection
          try {
            fs.writeFileSync(path.join(os.tmpdir(), 'promptchain-hardhat-compile-error.log'), CE, { encoding: 'utf8' });
            this.logger.log(`📝 Wrote Hardhat compile details to ${path.join(os.tmpdir(), 'promptchain-hardhat-compile-error.log')}`);
          } catch (wfErr) {
            this.logger.warn(`⚠️ Failed to write Hardhat compile details file: ${wfErr.message}`);
          }
        } catch (logErr) {
          this.logger.warn(`⚠️ Failed to log Hardhat compile error: ${logErr.message}`);
        }
      }
      // Install solc if needed
      try {
        const solc = require('solc');
        const source = fs.readFileSync(contractPath, 'utf8');
        const input = {
          language: 'Solidity',
          sources: { [`${contractName}.sol`]: { content: source } },
          settings: { outputSelection: { '*': { '*': ['abi', 'evm.bytecode', 'evm.deployedBytecode', 'metadata'] } } },
        };
        const output = JSON.parse(solc.compile(JSON.stringify(input)));
        if (output.errors && output.errors.length) {
          const errors = output.errors.map((e: any) => ({
            file: e.sourceLocation?.file || contractName,
            line: e.sourceLocation?.start?.line || 0,
            column: e.sourceLocation?.start?.column || 0,
            message: e.formattedMessage,
            severity: e.severity,
          }));

          const hasErrors = errors.some(e => e.severity === 'error');

          if (hasErrors) {
            return {
              success: false,
              code: solidityCode,
              errors,
              compileTime: Date.now() - startTime,
            };
          }
          // If only warnings, proceed to return success (with warnings if needed, but current interface doesn't strictly require them for success=true)
        }

        // Get ABI from output
        const contractOut = output.contracts[`${contractName}.sol`]?.[contractName];
        const solcBytecode = contractOut?.evm?.bytecode?.object || '';
        return {
          success: true,
          code: solidityCode,
          abi: JSON.stringify(contractOut?.abi, null, 2),
          bytecode: solcBytecode ? `0x${solcBytecode}` : '',
          compileTime: Date.now() - startTime,
        };
      } catch (solcErr) {
        this.logger.error(`❌ solc-js fallback failed: ${solcErr.message}`);
        return {
          success: false,
          code: solidityCode,
          errors: [
            {
              file: contractName,
              line: 0,
              column: 0,
              message: `solc-js fallback error: ${solcErr.message}`,
              severity: 'error',
            },
          ],
          compileTime: Date.now() - startTime,
        };
      }
    } catch (error) {
      this.logger.error(`❌ Compilation failed: ${error.message}`);
      return {
        success: false,
        code: solidityCode,
        errors: [
          {
            file: contractName,
            line: 0,
            column: 0,
            message: `Compilation error: ${error.message}`,
            severity: 'error',
          },
        ],
        compileTime: Date.now() - startTime,
      };
    }
  }

  /**
   * Parse error output from Hardhat
   */
  private parseErrors(errorOutput: string): CompilationError[] {
    const errors: CompilationError[] = [];
    if (!errorOutput) return errors;

    // Match Solidity error format: Error message
    const errorRegex = /Error: (.+?)(?:\n|$)/g;
    let match;

    while ((match = errorRegex.exec(errorOutput)) !== null) {
      errors.push({
        file: 'contract',
        line: 0,
        column: 0,
        message: match[1],
        severity: 'error',
      });
    }

    // Also match hardhat format
    const hardhatErrorRegex = /(\d+):(\d+): (Error|Warning): (.+)/g;
    while ((match = hardhatErrorRegex.exec(errorOutput)) !== null) {
      errors.push({
        file: 'contract',
        line: parseInt(match[1], 10),
        column: parseInt(match[2], 10),
        message: match[4],
        severity: match[3].toLowerCase() as 'error' | 'warning',
      });
    }

    return errors;
  }

  /**
   * Parse warning output
   */
  private parseWarnings(output: string): CompilationError[] {
    const warnings: CompilationError[] = [];
    if (!output) return warnings;

    const warningRegex = /(Warning|warning): (.+?)(?:\n|$)/g;
    let match;

    while ((match = warningRegex.exec(output)) !== null) {
      warnings.push({
        file: 'contract',
        line: 0,
        column: 0,
        message: match[2],
        severity: 'warning',
      });
    }

    return warnings;
  }

  /**
   * Generate hardhat.config.js
   */
  private generateHardhatConfig(): string {
    return `import "@nomicfoundation/hardhat-toolbox";

/** @type import('hardhat/config').HardhatUserConfig */
const config = {
  solidity: {
    version: "0.8.20",
    settings: { optimizer: { enabled: true, runs: 200 } },
  },
  networks: { hardhat: { chainId: 1337 } },
};

export default config;
`;
  }

  /**
   * Clean up compilation artifacts
   */
  async cleanup(): Promise<void> {
    try {
      const cacheDir = path.join(this.workDir, '.cache');
      const artifactsDir = path.join(this.workDir, 'artifacts');

      [cacheDir, artifactsDir].forEach((dir) => {
        if (fs.existsSync(dir)) {
          fs.rmSync(dir, { recursive: true, force: true });
        }
      });

      this.logger.log('♻️ Cleanup completed');
    } catch (error) {
      this.logger.warn(`⚠️ Cleanup warning: ${error.message}`);
    }
  }
}
