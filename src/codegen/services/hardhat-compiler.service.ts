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

        // Install dependencies — pin OZ v4.9.6 (AI models generate v4-style imports)
        this.logger.log('📦 Installing Hardhat dependencies...');
        try {
          execSync('npm install --save-dev hardhat@^2.28.6 && npm install @openzeppelin/contracts@4.9.6', {
            cwd: this.workDir,
            stdio: 'pipe',
            timeout: 120_000,
          });
          this.logger.log('✅ Dependencies installed (OZ v4.9.6)');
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

      // Fix common LLM Solidity mistakes (NatSpec, type typos, SPDX, _updateDecimals, etc.)
      // Run sanitize FIRST so SPDX + _updateDecimals are fixed before any other transforms
      solidityCode = this.sanitizeSolidityCode(solidityCode);

      // Remap OZ v5 import paths to v4 equivalents (AI may generate either)
      solidityCode = this.remapOpenZeppelinImports(solidityCode);

      // Strip imports for libraries that are not installed
      solidityCode = this.stripUnavailableImports(solidityCode);

      // Fix Java/C++ style for-each loops that AI sometimes generates
      solidityCode = this.fixForEachLoops(solidityCode);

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

        // ── Auto-install only whitelisted missing libraries (fast) ──
        const INSTALL_WHITELIST = ['@openzeppelin/contracts'];
        const missingLibMatch = compileError.match(/The library ([\w@/.-]+),? imported from/);
        if (missingLibMatch) {
          const libName = missingLibMatch[1];
          if (INSTALL_WHITELIST.includes(libName)) {
            this.logger.log(`📦 Auto-installing whitelisted library: ${libName}...`);
            try {
              execSync(`npm install ${libName}@4.9.6`, {
                cwd: this.workDir,
                encoding: 'utf-8',
                stdio: 'pipe',
                timeout: 30_000,
              });
              this.logger.log(`✅ Installed ${libName}`);
            } catch (installErr) {
              this.logger.warn(`⚠️ Failed to auto-install ${libName}: ${(installErr as any).message?.substring(0, 150)}`);
            }
          } else {
            this.logger.warn(`⚠️ Library ${libName} not in whitelist — stripping import and retrying`);
            // Re-read the contract, strip the import, re-write
            try {
              let code = fs.readFileSync(contractPath, 'utf-8');
              code = this.stripImportsForPackage(code, libName);
              fs.writeFileSync(contractPath, code);
            } catch (stripErr) {
              this.logger.warn(`⚠️ Failed to strip import for ${libName}`);
            }
          }
        }

        // ── Auto-fix type errors (e.g. mapping declared as bool but used as uint256) ──
        if (/Type \w+ is not implicitly convertible to expected type \w+/.test(compileError)) {
          try {
            let code = fs.readFileSync(contractPath, 'utf-8');
            const fixedCode = this.autoFixTypeErrors(code, compileError);
            if (fixedCode !== code) {
              fs.writeFileSync(contractPath, fixedCode);
              // Clear artifacts/cache so Hardhat re-compiles from scratch
              for (const dir of [path.join(this.workDir, 'artifacts'), path.join(this.workDir, 'cache')]) {
                if (fs.existsSync(dir)) fs.rmSync(dir, { recursive: true, force: true });
              }
            }
          } catch (fixErr) {
            this.logger.warn(`⚠️ Auto-fix type errors failed: ${(fixErr as any).message}`);
          }
        }

        // Retry after potential install / auto-fix
        this.logger.warn('⚠️ Retrying once before falling back');
        try {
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
        const jsonFiles = fs.readdirSync(artifactsDir).filter((f) => f.endsWith('.json') && !f.endsWith('.dbg.json'));
        hasArtifact = jsonFiles.length > 0;
        if (hasArtifact) {
          // Try primary contract name first, then scan all artifacts for one with deployable bytecode
          const tryOrder = [
            `${contractName}.json`,
            ...jsonFiles.filter(f => f !== `${contractName}.json`),
          ];
          for (const jsonFile of tryOrder) {
            const artifactPath = path.join(artifactsDir, jsonFile);
            if (!fs.existsSync(artifactPath)) continue;
            const artifact = JSON.parse(fs.readFileSync(artifactPath, 'utf-8'));
            const hBytecode = artifact.bytecode || '';
            if (!hBytecode || hBytecode.replace(/^0x/, '').length < 2) {
              this.logger.warn(`⚠️ Artifact ${jsonFile} has empty bytecode (abstract/interface) — trying next...`);
              continue;
            }
            const foundName = jsonFile.replace('.json', '');
            this.logger.log(`✅ Hardhat compiled successfully — using ${foundName}, bytecode ${hBytecode.length} chars`);
            return {
              success: true,
              code: solidityCode,
              abi: JSON.stringify(artifact.abi, null, 2),
              bytecode: hBytecode,
              compileTime: Date.now() - startTime,
            };
          }
          this.logger.warn(`⚠️ All ${jsonFiles.length} Hardhat artifacts have empty bytecode — falling through to solc-js`);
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
      // Fallback to solc-js with import resolution
      try {
        const solc = require('solc');
        const source = fs.readFileSync(contractPath, 'utf8');
        const input = {
          language: 'Solidity',
          sources: { [`${contractName}.sol`]: { content: source } },
          settings: { outputSelection: { '*': { '*': ['abi', 'evm.bytecode', 'evm.deployedBytecode', 'metadata'] } } },
        };

        // Import callback to resolve @openzeppelin and other node_modules imports
        const findImports = (importPath: string) => {
          const searchPaths = [
            path.join(this.workDir, 'node_modules', importPath),
            path.join(this.workDir, importPath),
          ];
          for (const p of searchPaths) {
            if (fs.existsSync(p)) {
              return { contents: fs.readFileSync(p, 'utf8') };
            }
          }
          return { error: `File not found: ${importPath}` };
        };

        const output = JSON.parse(solc.compile(JSON.stringify(input), { import: findImports }));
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
        if (!contractOut) {
          // Contract name mismatch — try to find any contract in the output
          const fileContracts = output.contracts[`${contractName}.sol`];
          const contractNames = fileContracts ? Object.keys(fileContracts) : [];
          this.logger.warn(`⚠️ Contract "${contractName}" not found in solc output. Available: [${contractNames.join(', ')}]`);
          if (contractNames.length > 0) {
            const fallbackName = contractNames[0];
            this.logger.log(`↪️ Using "${fallbackName}" instead`);
            const fallbackContract = fileContracts[fallbackName];
            const fbBytecode = fallbackContract?.evm?.bytecode?.object || '';
            return {
              success: fbBytecode.length > 0,
              code: solidityCode,
              abi: JSON.stringify(fallbackContract?.abi, null, 2),
              bytecode: fbBytecode ? `0x${fbBytecode}` : '',
              compileTime: Date.now() - startTime,
              errors: fbBytecode.length === 0 ? [{ file: contractName, line: 0, column: 0, message: 'Compilation produced no bytecode', severity: 'error' }] : undefined,
            };
          }
          return {
            success: false,
            code: solidityCode,
            errors: [{ file: contractName, line: 0, column: 0, message: `Contract "${contractName}" not found in compilation output. Available: [${contractNames.join(', ')}]`, severity: 'error' }],
            compileTime: Date.now() - startTime,
          };
        }
        const solcBytecode = contractOut?.evm?.bytecode?.object || '';
        if (!solcBytecode) {
          this.logger.warn(`⚠️ solc-js compiled but bytecode is empty`);
          return {
            success: false,
            code: solidityCode,
            errors: [{ file: contractName, line: 0, column: 0, message: 'Compilation succeeded but produced no bytecode (abstract contract or interface?)', severity: 'error' }],
            compileTime: Date.now() - startTime,
          };
        }
        this.logger.log(`✅ solc-js compiled successfully — bytecode ${solcBytecode.length} hex chars`);
        return {
          success: true,
          code: solidityCode,
          abi: JSON.stringify(contractOut?.abi, null, 2),
          bytecode: `0x${solcBytecode}`,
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
    return `/** @type import('hardhat/config').HardhatUserConfig */
const config = {
  solidity: {
    compilers: [
      { version: "0.8.20", settings: { viaIR: true, optimizer: { enabled: true, runs: 200 } } },
      { version: "0.8.24", settings: { viaIR: true, optimizer: { enabled: true, runs: 200 } } },
      { version: "0.8.28", settings: { viaIR: true, optimizer: { enabled: true, runs: 200 } } },
    ],
  },
  networks: { hardhat: { chainId: 1337 } },
};

export default config;
`;
  }

  /**
   * Remap OpenZeppelin import paths between v4 ↔ v5.
   * AI models may generate either version's paths; we normalise to
   * whichever version is actually installed (v4.9.6 by default).
   */
  private remapOpenZeppelinImports(code: string): string {
    // v5 → v4 remappings (most common direction since we ship v4)
    const v5ToV4: Record<string, string> = {
      '@openzeppelin/contracts/utils/ReentrancyGuard.sol':  '@openzeppelin/contracts/security/ReentrancyGuard.sol',
      '@openzeppelin/contracts/utils/Pausable.sol':          '@openzeppelin/contracts/security/Pausable.sol',
      '@openzeppelin/contracts/utils/PullPayment.sol':       '@openzeppelin/contracts/security/PullPayment.sol',
    };

    // v4 → v5 remappings (in case someone installs v5 later)
    const v4ToV5: Record<string, string> = {};
    for (const [v5Path, v4Path] of Object.entries(v5ToV4)) {
      v4ToV5[v4Path] = v5Path;
    }

    // Detect installed version by checking if security/ dir exists
    const ozBase = path.join(this.workDir, 'node_modules', '@openzeppelin', 'contracts');
    const isV4 = fs.existsSync(path.join(ozBase, 'security'));
    const mappings = isV4 ? v5ToV4 : v4ToV5;

    let modified = code;
    for (const [from, to] of Object.entries(mappings)) {
      if (modified.includes(from)) {
        modified = modified.split(from).join(to);
        this.logger.log(`🔄 Remapped import: ${from} → ${to}`);
      }
    }

    // ── Fix v5 → v4 constructor / API pattern differences ──
    if (isV4) {
      // OZ v4 Ownable() takes no args; v5 takes initialOwner address.
      // Rewrite  Ownable(msg.sender)  →  Ownable()
      //          Ownable(initialOwner) →  Ownable()   (common AI pattern)
      const ownableCtorRe = /\bOwnable\s*\(\s*(msg\.sender|initialOwner|_owner|owner)\s*\)/g;
      if (ownableCtorRe.test(modified)) {
        modified = modified.replace(
          /\bOwnable\s*\(\s*(msg\.sender|initialOwner|_owner|owner)\s*\)/g,
          'Ownable()',
        );
        this.logger.log('🔄 Patched Ownable(msg.sender) → Ownable() for OZ v4');
      }

      // OZ v4 ERC20Permit takes (name); v5 constructor signature is the same,
      // but Votes()/EIP712() might differ. Handle the most common:
      //   ERC20(name_, symbol_) — same in both, no change needed.

      // OZ v4 uses _setupRole; v5 uses _grantRole — but v4 also has _grantRole,
      // so no remapping needed.

      // OZ v4 has Counters library; v5 removed it. If code imports Counters,
      // it should compile fine with v4.
    }

    return modified;
  }

  /**
   * Strip import lines for packages that are not installed in node_modules.
   * This prevents compilation from failing on AI-hallucinated dependencies
   * like @chainlink/contracts, @uniswap/v3-core, etc.
   */
  private stripUnavailableImports(code: string): string {
    const lines = code.split('\n');
    const stripped: string[] = [];
    const removedSymbols: string[] = [];
    // Match: import ... from "@scope/package/..." or import "package/..."
    const importRe = /^\s*import\s+.*["'](@[\w-]+\/[\w.-]+|[\w.-]+)\//;
    // Extract the contract/interface name from the import path
    // e.g. "@chainlink/contracts/src/v0.8/VRFConsumerBaseV2.sol" → "VRFConsumerBaseV2"
    const symbolFromPath = /\/([\w]+)\.sol["']/;
    // Also handle named imports: import { Foo, Bar } from "..."
    const namedImportRe = /^\s*import\s*\{([^}]+)\}\s*from/;

    for (const line of lines) {
      const m = line.match(importRe);
      if (m) {
        const pkg = m[1]; // e.g. "@chainlink/contracts"
        const pkgDir = path.join(this.workDir, 'node_modules', ...pkg.split('/'));
        if (!fs.existsSync(pkgDir)) {
          this.logger.warn(`🗑️ Stripping unavailable import: ${line.trim()}`);
          stripped.push(`// [STRIPPED — library not available] ${line.trim()}`);

          // Collect symbol names to remove from inheritance & constructor
          const namedMatch = line.match(namedImportRe);
          if (namedMatch) {
            // import { Foo, Bar } from "..."
            namedMatch[1].split(',').map(s => s.trim()).filter(Boolean).forEach(s => removedSymbols.push(s));
          } else {
            // import "path/Foo.sol" — extract Foo
            const symMatch = line.match(symbolFromPath);
            if (symMatch) removedSymbols.push(symMatch[1]);
          }
          continue;
        }
      }
      stripped.push(line);
    }

    if (removedSymbols.length === 0) return stripped.join('\n');

    // Now clean up references to removed symbols from inheritance and constructors
    let result = stripped.join('\n');
    for (const sym of removedSymbols) {
      this.logger.warn(`🗑️ Removing references to stripped symbol: ${sym}`);

      // IMPORTANT: Constructor modifier regexes (with parenthesized args) must run
      // BEFORE simpler inheritance regexes, otherwise ", SymbolName\b" matches
      // and leaves dangling "(args)" from constructor calls.

      // Remove constructor modifier calls: ", SymbolName(...)"  or "SymbolName(...), "
      // e.g. ") Ownable(), VRFConsumerBaseV2(vrfCoordinatorAddress) {"
      result = result.replace(new RegExp(`,\\s*${sym}\\s*\\([^)]*\\)`, 'g'), '');
      result = result.replace(new RegExp(`${sym}\\s*\\([^)]*\\)\\s*,\\s*`, 'g'), '');
      // Standalone: "Ownable() VRFConsumerBaseV2(...) {" → "Ownable() {"
      result = result.replace(new RegExp(`\\)\\s+${sym}\\s*\\([^)]*\\)\\s*\\{`, 'g'), ') {');

      // Remove from "is A, B, C" inheritance list
      // Pattern: ", SymbolName" or "SymbolName, " (with optional whitespace)
      result = result.replace(new RegExp(`,\\s*${sym}\\b`, 'g'), '');
      result = result.replace(new RegExp(`\\b${sym}\\s*,\\s*`, 'g'), '');
      // If it's the only parent after "is": "contract X is SymbolName {"
      result = result.replace(new RegExp(`\\bis\\s+${sym}\\s*\\{`, 'g'), '{');

    }

    // Phase 2: Replace removed type names with 'address' in non-comment lines
    // This handles state variable declarations (e.g. "VRFCoordinatorV2Interface private immutable vrfCoordinator;")
    // and type casts (e.g. "VRFCoordinatorV2Interface(addr)")
    const interfaceVarMap: Map<string, string[]> = new Map();
    for (const sym of removedSymbols) {
      // Track variable names declared with this type before replacing
      // Matches: SymbolName [modifiers...] varName ;|=|,|)
      const varDeclRe = new RegExp(
        `\\b${sym}\\s+(?:(?:private|public|internal|external|immutable|constant|override|memory|storage|calldata)\\s+)*(\\w+)\\s*[;=,)]`,
        'g',
      );
      const trackedVars: string[] = [];
      let dm: RegExpExecArray | null;
      while ((dm = varDeclRe.exec(result)) !== null) {
        if (dm[1] && dm[1].length > 2 && !['returns', 'memory', 'storage', 'calldata', 'private', 'public', 'internal', 'external'].includes(dm[1])) {
          trackedVars.push(dm[1]);
        }
      }
      interfaceVarMap.set(sym, trackedVars);

      // Replace type name with 'address' only in non-comment lines
      const rl = result.split('\n');
      for (let i = 0; i < rl.length; i++) {
        if (/^\s*(\/\/|\/\*|\*)/.test(rl[i])) continue;
        rl[i] = rl[i].replace(new RegExp(`\\b${sym}\\b`, 'g'), 'address');
      }
      result = rl.join('\n');
      if (trackedVars.length > 0) {
        this.logger.warn(`🗑️ Replaced type ${sym} → address (affected vars: ${trackedVars.join(', ')})`);
      }
    }

    // Phase 3: Comment out method calls on variables whose interface type was replaced with address
    // 'address' type has no custom methods — calls like vrfCoordinator.requestRandomWords(...) would fail
    const allAffectedVars = Array.from(interfaceVarMap.values()).flat();
    if (allAffectedVars.length > 0) {
      const methodLines = result.split('\n');
      for (let i = 0; i < methodLines.length; i++) {
        if (/^\s*(\/\/|\/\*|\*)/.test(methodLines[i])) continue;
        for (const vn of allAffectedVars) {
          if (new RegExp(`\\b${vn}\\s*\\.\\s*\\w+\\s*\\(`).test(methodLines[i])) {
            this.logger.warn(`🗑️ Commenting out method call on stripped var ${vn}: ${methodLines[i].trim().substring(0, 60)}`);

            // Check if the first line declares a variable: "Type varName = obj.method(...)"
            // If so, keep the declaration with a default value to avoid "Undeclared identifier" later
            const varDeclMatch = methodLines[i].match(
              /^(\s*)(uint\d*|int\d*|address|bool|bytes\d*|string)\s+(\w+)\s*=/,
            );
            let preservedDecl = '';
            if (varDeclMatch) {
              const indent = varDeclMatch[1];
              const typeName = varDeclMatch[2];
              const declaredVar = varDeclMatch[3];
              const defaults: Record<string, string> = {
                bool: 'false', address: 'address(0)', string: '""',
              };
              const defaultVal = defaults[typeName] || '0';
              preservedDecl = `${indent}${typeName} ${declaredVar} = ${defaultVal}; // default — original call unavailable`;
              this.logger.warn(`🗑️ Preserving declaration: ${typeName} ${declaredVar} = ${defaultVal}`);
            }

            // Handle multi-line statements: track parenthesis depth until statement ends with ;
            let parenDepth = 0;
            let j = i;
            do {
              for (const ch of methodLines[j]) {
                if (ch === '(') parenDepth++;
                if (ch === ')') parenDepth--;
              }
              methodLines[j] = `// [STRIPPED — unavailable method] ${methodLines[j].trim()}`;
              if (parenDepth <= 0 && /;/.test(methodLines[j])) break;
              j++;
            } while (j < methodLines.length);

            // Insert the preserved declaration after the commented-out block
            if (preservedDecl) {
              methodLines.splice(j + 1, 0, preservedDecl);
            }

            i = j; // Skip past the commented block
            break;
          }
        }
      }
      result = methodLines.join('\n');
    }

    // Phase 4: Remove orphaned 'override' from functions that only overrode a stripped parent
    // This prevents "Function has override specified but does not override anything"
    const ozOverrideFunctions = new Set([
      'renounceOwnership', 'transferOwnership', 'owner', '_checkOwner',
      '_beforeTokenTransfer', '_afterTokenTransfer', '_update',
      '_burn', '_mint', 'tokenURI', '_baseURI', 'supportsInterface',
      '_transfer', '_approve', '_spendAllowance', '_authorizeUpgrade',
      '_msgSender', '_msgData', 'decimals', 'name', 'symbol',
    ]);
    result = result.replace(
      /\bfunction\s+(\w+)\b([^{]*?)\boverride\b/g,
      (fullMatch, funcName) => {
        if (ozOverrideFunctions.has(funcName)) return fullMatch;
        this.logger.warn(`🗑️ Removing orphaned 'override' from function: ${funcName}`);
        return fullMatch.replace(/\s*\boverride\b/, '');
      },
    );

    return result;
  }

  /**
   * Attempt to auto-fix Solidity type errors detected during compilation.
   * Focuses on mapping value-type mismatches (e.g., mapping declared as
   * `mapping(uint256 => bool)` but assigned / read as `uint256`).
   * Returns the fixed code, or the original code if no fixes could be applied.
   */
  private autoFixTypeErrors(code: string, compileErrors: string): string {
    let fixed = code;
    let anyFix = false;

    // Pattern: "Type X is not implicitly convertible to expected type Y."
    // followed by  --> file:line:col:\n    |\nNN | <source line>
    const typeErrRe =
      /Type (\w[\w\[\]]*) is not implicitly convertible to expected type (\w[\w\[\]]*)\.[\s\S]*?\n\s*\d+\s*\|\s*(.*)/g;

    // Collect mapping fixes: mappingName → { fromType (wrong), toType (correct) }
    const mappingFixes = new Map<string, { fromType: string; toType: string }>();

    let m: RegExpExecArray | null;
    while ((m = typeErrRe.exec(compileErrors)) !== null) {
      const sourceType = m[1]; // type of the value being assigned
      const targetType = m[2]; // declared / expected type (the wrong one)
      const srcLine = m[3].trim();

      // Case 1: mapping assignment   mappingName[key] = value;
      const assignMatch = srcLine.match(/(\w+)\s*\[.*?\]\s*=/);
      if (assignMatch) {
        mappingFixes.set(assignMatch[1], { fromType: targetType, toType: sourceType });
        continue;
      }

      // Case 2: mapping read   Type varName = mappingName[key];
      const readMatch = srcLine.match(/=\s*(\w+)\s*\[.*?\]\s*;/);
      if (readMatch && !mappingFixes.has(readMatch[1])) {
        mappingFixes.set(readMatch[1], { fromType: sourceType, toType: targetType });
      }
    }

    // Apply mapping declaration fixes
    for (const [mappingName, { fromType, toType }] of mappingFixes) {
      // Match:  mapping( KeyType => <fromType> ) ... <mappingName>
      const declRe = new RegExp(
        `(mapping\\s*\\([^)]*=>\\s*)${fromType}(\\s*\\)[^;]*\\b${mappingName}\\b)`,
        'g',
      );
      const newCode = fixed.replace(declRe, `$1${toType}$2`);
      if (newCode !== fixed) {
        this.logger.log(
          `🔧 Auto-fix: Changed mapping ${mappingName} value type from ${fromType} to ${toType}`,
        );
        fixed = newCode;
        anyFix = true;
      }
    }

    if (anyFix) {
      this.logger.log(`🔧 Applied ${mappingFixes.size} type-error auto-fix(es)`);
    }
    return fixed;
  }

  /**
   * Sanitize AI-generated Solidity code to fix common LLM mistakes
   * that cause compilation failures.
   */
  private sanitizeSolidityCode(code: string): string {
    let result = code;

    // 0a. Fix or add SPDX license identifier
    if (!/SPDX-License-Identifier/i.test(result)) {
      result = '// SPDX-License-Identifier: MIT\n' + result;
      this.logger.log('🔧 Auto-prepended SPDX-License-Identifier: MIT');
    } else {
      // Normalize corrupted SPDX lines (e.g. "// SPDX-License-Identifier: MIT // [Migrated from Ethereum]")
      result = result.replace(
        /\/\/\s*SPDX-License-Identifier\s*:\s*([\w.\-]+)\s*\/\/.*/i,
        '// SPDX-License-Identifier: $1',
      );
    }

    // 0b. Fix hallucinated _updateDecimals(N) / _setupDecimals(N) — replace with decimals() override
    // OZ v4 doesn't have these; correct approach is overriding decimals()
    const decMatch = result.match(/_(?:update|setup)Decimals\s*\(\s*(\d+)\s*\)\s*;/);
    if (decMatch) {
      const decimalsVal = decMatch[1];
      // Remove the bad call
      result = result.replace(/_(?:update|setup)Decimals\s*\(\s*\d+\s*\)\s*;[^\n]*/, '');
      // Check if a decimals() override already exists
      if (!/function\s+decimals\s*\(/.test(result)) {
        // Insert an override after the closing brace of the constructor
        // Find the contract's closing area — append the override before the last }
        const lastBrace = result.lastIndexOf('}');
        if (lastBrace > 0) {
          const override = `\n    function decimals() public view virtual override returns (uint8) {\n        return ${decimalsVal};\n    }\n`;
          result = result.slice(0, lastBrace) + override + result.slice(lastBrace);
          this.logger.log(`🔧 Replaced _updateDecimals(${decimalsVal}) with decimals() override`);
        }
      }
    }

    // 1. Fix NatSpec @return tags that don't contain parameter names
    // Hardhat requires @return tags to name the return variable for multi-return functions.
    // Safest fix: remove all @return lines (they're documentation only, not functional).
    result = result.replace(/^\s*\*?\s*@return\s+.*$/gm, (match) => {
      // Keep it if it looks like it has a valid param name: "@return paramName Description"
      if (/^\s*\*?\s*@return\s+[a-zA-Z_]\w*\s/.test(match)) {
        return match;
      }
      this.logger.warn(`🔧 Removing malformed @return tag: ${match.trim()}`);
      return '';
    });

    // 2. Fix common type typos (e.g. uint252 → uint256, uint12 → uint128, etc.)
    const validUintSizes = new Set([8, 16, 24, 32, 40, 48, 56, 64, 72, 80, 88, 96, 104, 112, 120, 128, 136, 144, 152, 160, 168, 176, 184, 192, 200, 208, 216, 224, 232, 240, 248, 256]);
    const validIntSizes = new Set(validUintSizes);
    const validBytesSizes = new Set([1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23, 24, 25, 26, 27, 28, 29, 30, 31, 32]);

    // Fix uint/int with invalid bit width
    result = result.replace(/\b(u?int)(\d+)\b/g, (match, prefix, sizeStr) => {
      const size = parseInt(sizeStr, 10);
      const validSizes = prefix === 'uint' ? validUintSizes : validIntSizes;
      if (validSizes.has(size)) return match; // already valid
      // Find nearest valid size; on tie prefer the LARGER size (e.g. 252 → 256)
      const sorted = [...validSizes].sort((a, b) => {
        const diffA = Math.abs(a - size);
        const diffB = Math.abs(b - size);
        return diffA !== diffB ? diffA - diffB : b - a; // prefer larger on tie
      });
      const nearest = sorted[0];
      this.logger.warn(`🔧 Fixed type typo: ${match} → ${prefix}${nearest}`);
      return `${prefix}${nearest}`;
    });

    // Fix bytes with invalid size
    result = result.replace(/\bbytes(\d+)\b/g, (match, sizeStr) => {
      const size = parseInt(sizeStr, 10);
      if (validBytesSizes.has(size)) return match;
      // Prefer larger on tie
      const sorted = [...validBytesSizes].sort((a, b) => {
        const diffA = Math.abs(a - size);
        const diffB = Math.abs(b - size);
        return diffA !== diffB ? diffA - diffB : b - a;
      });
      const nearest = sorted[0];
      this.logger.warn(`🔧 Fixed type typo: ${match} → bytes${nearest}`);
      return `bytes${nearest}`;
    });

    // 3. Remove empty NatSpec comment blocks (left after stripping bad @return)
    result = result.replace(/\/\*\*\s*\n(\s*\*\s*\n)*\s*\*\//g, '');

    // 4. Fix duplicate semicolons
    result = result.replace(/;(\s*);/g, ';');

    return result;
  }

  /**
   * Fix Java/C++ style for-each loops ("for (Type x : arr)") that AI sometimes generates.
   * Solidity does not support for-each — convert to indexed for loops.
   */
  private fixForEachLoops(code: string): string {
    // Match: for (Type varName : arrayExpression) {
    const forEachRe = /^(\s*)for\s*\(\s*(\w[\w\[\]]*(?:\s+(?:memory|storage|calldata))?)\s+(\w+)\s*:\s*([^)]+)\)\s*\{/;
    const lines = code.split('\n');
    const result: string[] = [];
    let loopCounter = 0;

    for (let i = 0; i < lines.length; i++) {
      const m = lines[i].match(forEachRe);
      if (m) {
        const indent = m[1];
        const typeName = m[2];
        const varName = m[3];
        const arrayExpr = m[4].trim();
        const idxVar = `_i${loopCounter > 0 ? loopCounter : ''}`;
        loopCounter++;

        this.logger.warn(`🔄 Converting for-each loop to indexed: for (${typeName} ${varName} : ${arrayExpr})`);
        result.push(`${indent}for (uint256 ${idxVar} = 0; ${idxVar} < ${arrayExpr}.length; ${idxVar}++) {`);
        result.push(`${indent}    ${typeName} ${varName} = ${arrayExpr}[${idxVar}];`);
      } else {
        result.push(lines[i]);
      }
    }

    return result.join('\n');
  }

  /**
   * Strip all import lines referencing a specific package name.
   */
  private stripImportsForPackage(code: string, packageName: string): string {
    return code.split('\n').map(line => {
      if (/^\s*import\s+/.test(line) && line.includes(packageName)) {
        this.logger.warn(`🗑️ Stripping import for ${packageName}: ${line.trim()}`);
        return `// [STRIPPED — ${packageName} not available] ${line.trim()}`;
      }
      return line;
    }).join('\n');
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
