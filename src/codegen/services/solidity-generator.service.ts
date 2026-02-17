import { Injectable, Logger } from '@nestjs/common';
import { ContractBlueprint, StateVariable, ContractFunction, FunctionParameter } from '../interfaces/blueprint.interface';

@Injectable()
export class SolidityCodeGeneratorService {
  private readonly logger = new Logger(SolidityCodeGeneratorService.name);

  /**
   * Generate Solidity code from blueprint
   */
  generateCode(blueprint: ContractBlueprint): string {
    this.logger.log(`🔨 Generating Solidity code for ${blueprint.contractName}`);

    const parts: string[] = [];

    // 1. SPDX License
    parts.push(this.generateSPDX(blueprint.license));

    // Quick path: if blueprint looks like an ERC20 with common functions, emit a minimal standalone ERC20 implementation (no external imports)
    if (this.shouldEmitMinimalERC20(blueprint)) {
      return this.generateMinimalERC20(blueprint);
    }

    // 2. Pragma
    parts.push(this.generatePragma(blueprint.solidityVersion));

    // 3. Imports
    if (blueprint.imports && blueprint.imports.length > 0) {
      parts.push(this.generateImports(blueprint.imports));
    }

    // 4. Contract declaration with inheritance
    parts.push(this.generateContractDeclaration(blueprint));

    // 5. Events (before state variables for readability)
    if (blueprint.events && blueprint.events.length > 0) {
      parts.push(this.generateEvents(blueprint.events));
    }

    // 6. State variables
    if (blueprint.stateVariables && blueprint.stateVariables.length > 0) {
      parts.push(this.generateStateVariables(blueprint.stateVariables));
    }

    // 7. Modifiers
    if (blueprint.modifiers && blueprint.modifiers.length > 0) {
      parts.push(this.generateModifiers(blueprint.modifiers));
    }

    // 8. Constructor
    const constructorFunc = blueprint.functions.find((f) => f.name === 'constructor');
    if (constructorFunc) {
      parts.push(this.generateFunction(constructorFunc, blueprint));
    }

    // 9. Other functions
    const otherFunctions = blueprint.functions.filter((f) => f.name !== 'constructor');
    if (otherFunctions.length > 0) {
      parts.push(this.generateFunctions(otherFunctions, blueprint));
    }

    // 10. Close contract
    parts.push('}');

    const code = parts.join('\n\n');
    this.logger.log(`✅ Code generated (${code.length} chars)`);
    return code;
  }

  private shouldEmitMinimalERC20(blueprint: ContractBlueprint): boolean {
    if (!blueprint) return false;
    // Only use our feature-aware ERC20 generator as a FALLBACK
    // (when the blueprint comes from analysis with _isFallback=true,
    //  meaning the LLM failed to produce a good blueprint)
    const bp = blueprint as any;
    const isFallback = bp._isFallback === true;
    const isFromAnalysis = (!blueprint.imports || blueprint.imports.length === 0)
      && (!blueprint.functions || blueprint.functions.length === 0)
      && blueprint.stateVariables && blueprint.stateVariables.length > 0;
    if (isFallback && isFromAnalysis) return true;

    // Also catch cases where LLM returned functions without bodies
    const hasRealBodies = blueprint.functions && blueprint.functions.length > 0
      && blueprint.functions.some(f => f.name !== 'constructor' && f.body && f.body.trim().length > 10);
    if (!hasRealBodies && isFromAnalysis) return true;

    return false;
  }

  /**
   * Strip surrounding quotes from a string value if present.
   * e.g. '"VEST"' → 'VEST', "'TKN'" → 'TKN'
   */
  private stripQuotes(val: string): string {
    if (!val) return val;
    const trimmed = val.trim();
    if ((trimmed.startsWith('"') && trimmed.endsWith('"')) ||
        (trimmed.startsWith("'") && trimmed.endsWith("'"))) {
      return trimmed.slice(1, -1);
    }
    return trimmed;
  }

  private generateMinimalERC20(blueprint: ContractBlueprint): string {
    const name = blueprint.contractName || 'MyToken';
    const rawSymbol = (blueprint.stateVariables && blueprint.stateVariables.find(v => v.name && /symbol/i.test(v.name)))?.initialValue || 'TKN';
    const symbol = this.stripQuotes(String(rawSymbol));
    const rawInitial = (blueprint.stateVariables && blueprint.stateVariables.find(v => /supply/i.test(v.name)))?.initialValue || '1000000 * 10 ** 18';
    const initial = this.stripQuotes(String(rawInitial)).replace(/[,\s]/g, '');

    // ── Detect features from blueprint ──
    const bp = blueprint as any;
    const features: string[] = bp.detectedFeatures || [];
    const featureParams = bp.featureParams || {};
    const desc = (blueprint.description || '').toLowerCase();

    const has = (f: string) => features.includes(f);
    const hasVesting = has('vesting') || desc.includes('vesting');
    const hasPausable = has('pausable');
    const hasBurnable = has('burnable') || desc.includes('burn');
    const hasMintable = has('mintable') || desc.includes('mint');
    const hasCapped = has('capped');
    const hasBlacklist = has('blacklist');
    const hasWhitelist = has('whitelist');
    const hasTax = has('tax');
    const hasMaxTxLimit = has('maxTxLimit');
    const hasPermit = has('permit');
    const hasReentrancyGuard = has('reentrancyGuard');
    const hasSnapshot = has('snapshot');

    const cap = featureParams.cap || '';
    const taxPercent = featureParams.taxPercent || '2';
    const maxTxPercent = featureParams.maxTxPercent || '1';

    // ── If only basic + vesting, use the legacy vesting generator ──
    if (hasVesting && !hasPausable && !hasBlacklist && !hasTax && !hasMaxTxLimit && !hasPermit && !hasReentrancyGuard) {
      return this.generateERC20WithVesting(name, symbol, initial);
    }

    // ── Build feature-aware contract ──
    const lines: string[] = [];

    lines.push('// SPDX-License-Identifier: MIT');
    lines.push('');
    lines.push('pragma solidity ^0.8.20;');
    lines.push('');

    // ── NatSpec ──
    const featureList = features.filter(f => f !== 'ownable').map(f => {
      const map: Record<string, string> = {
        pausable: 'Pausable', burnable: 'Burnable', mintable: 'Mintable',
        capped: 'Capped Supply', blacklist: 'Blacklist', whitelist: 'Whitelist',
        tax: 'Transfer Tax', maxTxLimit: 'Anti-Whale', permit: 'EIP-2612 Permit',
        reentrancyGuard: 'ReentrancyGuard', vesting: 'Vesting', snapshot: 'Snapshot',
        votes: 'Votes',
      };
      return map[f] || f;
    });
    lines.push('/**');
    lines.push(` * @title ${name}`);
    lines.push(` * @dev ERC20 Token${featureList.length > 0 ? ' with ' + featureList.join(', ') : ''}`);
    lines.push(' */');

    lines.push(`contract ${name} {`);
    lines.push(`    string public name = "${name}";`);
    lines.push(`    string public symbol = "${symbol}";`);
    lines.push('    uint8 public decimals = 18;');
    lines.push('    uint256 public totalSupply;');
    lines.push('    address public owner;');
    lines.push('');
    lines.push('    mapping(address => uint256) public balanceOf;');
    lines.push('    mapping(address => mapping(address => uint256)) public allowance;');

    // ── Feature: Pausable ──
    if (hasPausable) {
      lines.push('');
      lines.push('    // ── Pausable ──');
      lines.push('    bool public paused;');
    }

    // ── Feature: Capped ──
    if (hasCapped && cap) {
      lines.push('');
      lines.push('    // ── Capped Supply ──');
      lines.push(`    uint256 public immutable cap = ${cap} * 10 ** 18;`);
    }

    // ── Feature: Tax ──
    if (hasTax) {
      lines.push('');
      lines.push('    // ── Transfer Tax ──');
      lines.push(`    uint256 public taxPercent = ${taxPercent};`);
      lines.push('    address public treasury;');
      lines.push('    mapping(address => bool) public taxExempt;');
    }

    // ── Feature: Anti-whale ──
    if (hasMaxTxLimit) {
      lines.push('');
      lines.push('    // ── Anti-Whale ──');
      lines.push(`    uint256 public maxTxPercent = ${maxTxPercent};`);
    }

    // ── Feature: Blacklist ──
    if (hasBlacklist) {
      lines.push('');
      lines.push('    // ── Blacklist ──');
      lines.push('    mapping(address => bool) public blacklisted;');
    }

    // ── Feature: Whitelist ──
    if (hasWhitelist) {
      lines.push('');
      lines.push('    // ── Whitelist ──');
      lines.push('    mapping(address => bool) public whitelisted;');
    }

    // ── Feature: ReentrancyGuard ──
    if (hasReentrancyGuard) {
      lines.push('');
      lines.push('    // ── ReentrancyGuard ──');
      lines.push('    bool private _locked;');
    }

    // ── Feature: Permit (EIP-2612) ──
    if (hasPermit) {
      lines.push('');
      lines.push('    // ── EIP-2612 Permit ──');
      lines.push('    bytes32 public DOMAIN_SEPARATOR;');
      lines.push('    bytes32 public constant PERMIT_TYPEHASH = keccak256("Permit(address owner,address spender,uint256 value,uint256 nonce,uint256 deadline)");');
      lines.push('    mapping(address => uint256) public nonces;');
    }

    // ── Events ──
    lines.push('');
    lines.push('    event Transfer(address indexed from, address indexed to, uint256 value);');
    lines.push('    event Approval(address indexed owner, address indexed spender, uint256 value);');
    if (hasPausable) {
      lines.push('    event Paused(address account);');
      lines.push('    event Unpaused(address account);');
    }
    if (hasBlacklist) lines.push('    event Blacklisted(address indexed account);');
    if (hasBlacklist) lines.push('    event UnBlacklisted(address indexed account);');
    if (hasTax) lines.push('    event TaxUpdated(uint256 oldTax, uint256 newTax);');
    if (hasTax) lines.push('    event TreasuryUpdated(address oldTreasury, address newTreasury);');

    // ── Modifiers ──
    lines.push('');
    lines.push('    modifier onlyOwner() {');
    lines.push('        require(msg.sender == owner, "Not owner");');
    lines.push('        _;');
    lines.push('    }');

    if (hasPausable) {
      lines.push('');
      lines.push('    modifier whenNotPaused() {');
      lines.push('        require(!paused, "Contract is paused");');
      lines.push('        _;');
      lines.push('    }');
    }

    if (hasReentrancyGuard) {
      lines.push('');
      lines.push('    modifier nonReentrant() {');
      lines.push('        require(!_locked, "ReentrancyGuard: reentrant call");');
      lines.push('        _locked = true;');
      lines.push('        _;');
      lines.push('        _locked = false;');
      lines.push('    }');
    }

    if (hasBlacklist) {
      lines.push('');
      lines.push('    modifier notBlacklisted(address account) {');
      lines.push('        require(!blacklisted[account], "Address is blacklisted");');
      lines.push('        _;');
      lines.push('    }');
    }

    // ── Constructor ──
    lines.push('');
    if (hasTax) {
      lines.push(`    constructor(address _treasury) {`);
    } else {
      lines.push('    constructor() {');
    }
    lines.push('        owner = msg.sender;');
    lines.push(`        totalSupply = ${initial} * 10 ** decimals;`);
    lines.push('        balanceOf[msg.sender] = totalSupply;');
    if (hasTax) {
      lines.push('        treasury = _treasury;');
      lines.push('        taxExempt[msg.sender] = true;');
      lines.push('        taxExempt[_treasury] = true;');
    }
    if (hasPermit) {
      lines.push('        DOMAIN_SEPARATOR = keccak256(abi.encode(');
      lines.push('            keccak256("EIP712Domain(string name,string version,uint256 chainId,address verifyingContract)"),');
      lines.push(`            keccak256(bytes("${name}")),`);
      lines.push('            keccak256(bytes("1")),');
      lines.push('            block.chainid,');
      lines.push('            address(this)');
      lines.push('        ));');
    }
    lines.push('    }');

    // ── Transfer (feature-aware) ──
    const transferModifiers = ['public'];
    if (hasPausable) transferModifiers.push('whenNotPaused');
    if (hasReentrancyGuard) transferModifiers.push('nonReentrant');

    lines.push('');
    if (hasBlacklist) {
      lines.push(`    function transfer(address to, uint256 amount) ${transferModifiers.join(' ')} notBlacklisted(msg.sender) notBlacklisted(to) returns (bool) {`);
    } else {
      lines.push(`    function transfer(address to, uint256 amount) ${transferModifiers.join(' ')} returns (bool) {`);
    }
    lines.push('        require(to != address(0), "Transfer to zero address");');
    lines.push('        require(balanceOf[msg.sender] >= amount, "Insufficient balance");');
    if (hasMaxTxLimit) {
      lines.push('        require(amount <= (totalSupply * maxTxPercent) / 100, "Exceeds max transaction limit");');
    }
    if (hasTax) {
      lines.push('        if (!taxExempt[msg.sender] && !taxExempt[to]) {');
      lines.push('            uint256 taxAmount = (amount * taxPercent) / 100;');
      lines.push('            uint256 netAmount = amount - taxAmount;');
      lines.push('            balanceOf[msg.sender] -= amount;');
      lines.push('            balanceOf[to] += netAmount;');
      lines.push('            balanceOf[treasury] += taxAmount;');
      lines.push('            emit Transfer(msg.sender, treasury, taxAmount);');
      lines.push('            emit Transfer(msg.sender, to, netAmount);');
      lines.push('        } else {');
      lines.push('            balanceOf[msg.sender] -= amount;');
      lines.push('            balanceOf[to] += amount;');
      lines.push('            emit Transfer(msg.sender, to, amount);');
      lines.push('        }');
    } else {
      lines.push('        balanceOf[msg.sender] -= amount;');
      lines.push('        balanceOf[to] += amount;');
      lines.push('        emit Transfer(msg.sender, to, amount);');
    }
    lines.push('        return true;');
    lines.push('    }');

    // ── Approve ──
    lines.push('');
    lines.push('    function approve(address spender, uint256 amount) public returns (bool) {');
    lines.push('        allowance[msg.sender][spender] = amount;');
    lines.push('        emit Approval(msg.sender, spender, amount);');
    lines.push('        return true;');
    lines.push('    }');

    // ── TransferFrom (feature-aware) ──
    lines.push('');
    if (hasBlacklist) {
      lines.push(`    function transferFrom(address from, address to, uint256 amount) ${transferModifiers.join(' ')} notBlacklisted(from) notBlacklisted(to) returns (bool) {`);
    } else {
      lines.push(`    function transferFrom(address from, address to, uint256 amount) ${transferModifiers.join(' ')} returns (bool) {`);
    }
    lines.push('        require(to != address(0), "Transfer to zero address");');
    lines.push('        require(balanceOf[from] >= amount, "Insufficient balance");');
    lines.push('        require(allowance[from][msg.sender] >= amount, "Allowance exceeded");');
    if (hasMaxTxLimit) {
      lines.push('        require(amount <= (totalSupply * maxTxPercent) / 100, "Exceeds max transaction limit");');
    }
    lines.push('        allowance[from][msg.sender] -= amount;');
    if (hasTax) {
      lines.push('        if (!taxExempt[from] && !taxExempt[to]) {');
      lines.push('            uint256 taxAmount = (amount * taxPercent) / 100;');
      lines.push('            uint256 netAmount = amount - taxAmount;');
      lines.push('            balanceOf[from] -= amount;');
      lines.push('            balanceOf[to] += netAmount;');
      lines.push('            balanceOf[treasury] += taxAmount;');
      lines.push('            emit Transfer(from, treasury, taxAmount);');
      lines.push('            emit Transfer(from, to, netAmount);');
      lines.push('        } else {');
      lines.push('            balanceOf[from] -= amount;');
      lines.push('            balanceOf[to] += amount;');
      lines.push('            emit Transfer(from, to, amount);');
      lines.push('        }');
    } else {
      lines.push('        balanceOf[from] -= amount;');
      lines.push('        balanceOf[to] += amount;');
      lines.push('        emit Transfer(from, to, amount);');
    }
    lines.push('        return true;');
    lines.push('    }');

    // ── Mint ──
    if (hasMintable) {
      lines.push('');
      const mintMods = ['public', 'onlyOwner'];
      if (hasReentrancyGuard) mintMods.push('nonReentrant');
      lines.push(`    function mint(address to, uint256 amount) ${mintMods.join(' ')} returns (bool) {`);
      lines.push('        require(to != address(0), "Mint to zero address");');
      if (hasCapped && cap) {
        lines.push('        require(totalSupply + amount <= cap, "Cap exceeded");');
      }
      lines.push('        totalSupply += amount;');
      lines.push('        balanceOf[to] += amount;');
      lines.push('        emit Transfer(address(0), to, amount);');
      lines.push('        return true;');
      lines.push('    }');
    }

    // ── Burn ──
    if (hasBurnable) {
      lines.push('');
      lines.push('    function burn(uint256 amount) public returns (bool) {');
      lines.push('        require(balanceOf[msg.sender] >= amount, "Insufficient balance");');
      lines.push('        balanceOf[msg.sender] -= amount;');
      lines.push('        totalSupply -= amount;');
      lines.push('        emit Transfer(msg.sender, address(0), amount);');
      lines.push('        return true;');
      lines.push('    }');
      lines.push('');
      lines.push('    function burnFrom(address from, uint256 amount) public returns (bool) {');
      lines.push('        require(balanceOf[from] >= amount, "Insufficient balance");');
      lines.push('        require(allowance[from][msg.sender] >= amount, "Allowance exceeded");');
      lines.push('        allowance[from][msg.sender] -= amount;');
      lines.push('        balanceOf[from] -= amount;');
      lines.push('        totalSupply -= amount;');
      lines.push('        emit Transfer(from, address(0), amount);');
      lines.push('        return true;');
      lines.push('    }');
    }

    // ── Pausable functions ──
    if (hasPausable) {
      lines.push('');
      lines.push('    // ── Pausable Functions ──');
      lines.push('');
      lines.push('    function pause() external onlyOwner {');
      lines.push('        paused = true;');
      lines.push('        emit Paused(msg.sender);');
      lines.push('    }');
      lines.push('');
      lines.push('    function unpause() external onlyOwner {');
      lines.push('        paused = false;');
      lines.push('        emit Unpaused(msg.sender);');
      lines.push('    }');
    }

    // ── Blacklist functions ──
    if (hasBlacklist) {
      lines.push('');
      lines.push('    // ── Blacklist Functions ──');
      lines.push('');
      lines.push('    function addToBlacklist(address account) external onlyOwner {');
      lines.push('        require(account != owner, "Cannot blacklist owner");');
      lines.push('        blacklisted[account] = true;');
      lines.push('        emit Blacklisted(account);');
      lines.push('    }');
      lines.push('');
      lines.push('    function removeFromBlacklist(address account) external onlyOwner {');
      lines.push('        blacklisted[account] = false;');
      lines.push('        emit UnBlacklisted(account);');
      lines.push('    }');
    }

    // ── Tax management functions ──
    if (hasTax) {
      lines.push('');
      lines.push('    // ── Tax Management ──');
      lines.push('');
      lines.push('    function setTaxPercent(uint256 _taxPercent) external onlyOwner {');
      lines.push('        require(_taxPercent <= 10, "Tax too high (max 10%)");');
      lines.push('        emit TaxUpdated(taxPercent, _taxPercent);');
      lines.push('        taxPercent = _taxPercent;');
      lines.push('    }');
      lines.push('');
      lines.push('    function setTreasury(address _treasury) external onlyOwner {');
      lines.push('        require(_treasury != address(0), "Invalid treasury");');
      lines.push('        emit TreasuryUpdated(treasury, _treasury);');
      lines.push('        treasury = _treasury;');
      lines.push('    }');
      lines.push('');
      lines.push('    function setTaxExempt(address account, bool exempt) external onlyOwner {');
      lines.push('        taxExempt[account] = exempt;');
      lines.push('    }');
    }

    // ── Anti-whale management ──
    if (hasMaxTxLimit) {
      lines.push('');
      lines.push('    // ── Anti-Whale ──');
      lines.push('');
      lines.push('    function setMaxTxPercent(uint256 _maxTxPercent) external onlyOwner {');
      lines.push('        require(_maxTxPercent >= 1 && _maxTxPercent <= 100, "Invalid percentage");');
      lines.push('        maxTxPercent = _maxTxPercent;');
      lines.push('    }');
    }

    // ── Permit (EIP-2612) ──
    if (hasPermit) {
      lines.push('');
      lines.push('    // ── EIP-2612 Permit (Gasless Approvals) ──');
      lines.push('');
      lines.push('    function permit(');
      lines.push('        address _owner,');
      lines.push('        address spender,');
      lines.push('        uint256 value,');
      lines.push('        uint256 deadline,');
      lines.push('        uint8 v,');
      lines.push('        bytes32 r,');
      lines.push('        bytes32 s');
      lines.push('    ) external {');
      lines.push('        require(block.timestamp <= deadline, "Permit expired");');
      lines.push('        bytes32 structHash = keccak256(abi.encode(');
      lines.push('            PERMIT_TYPEHASH, _owner, spender, value, nonces[_owner]++, deadline');
      lines.push('        ));');
      lines.push('        bytes32 hash = keccak256(abi.encodePacked("\\x19\\x01", DOMAIN_SEPARATOR, structHash));');
      lines.push('        address signer = ecrecover(hash, v, r, s);');
      lines.push('        require(signer != address(0) && signer == _owner, "Invalid signature");');
      lines.push('        allowance[_owner][spender] = value;');
      lines.push('        emit Approval(_owner, spender, value);');
      lines.push('    }');
    }

    // ── Ownership transfer ──
    lines.push('');
    lines.push('    // ── Ownership ──');
    lines.push('');
    lines.push('    function transferOwnership(address newOwner) external onlyOwner {');
    lines.push('        require(newOwner != address(0), "Invalid new owner");');
    lines.push('        owner = newOwner;');
    lines.push('    }');

    lines.push('}');
    lines.push('');

    return lines.join('\n');
  }

  /**
   * Generate a full ERC20 token with vesting schedule for team members
   */
  private generateERC20WithVesting(name: string, symbol: string, totalSupplyRaw: string): string {
    return [
      '// SPDX-License-Identifier: MIT',
      '',
      'pragma solidity ^0.8.20;',
      '',
      `/**`,
      ` * @title ${name}`,
      ` * @dev ERC20 Token with linear vesting schedule for team members`,
      ` */`,
      `contract ${name} {`,
      `    string public name = "${name}";`,
      `    string public symbol = "${symbol}";`,
      '    uint8 public decimals = 18;',
      '    uint256 public totalSupply;',
      '    address public owner;',
      '',
      '    mapping(address => uint256) public balanceOf;',
      '    mapping(address => mapping(address => uint256)) public allowance;',
      '',
      '    // ── Vesting ──',
      '    struct VestingSchedule {',
      '        uint256 totalAmount;',
      '        uint256 startTime;',
      '        uint256 cliffDuration;',
      '        uint256 vestingDuration;',
      '        uint256 released;',
      '        bool revoked;',
      '    }',
      '',
      '    mapping(address => VestingSchedule) public vestingSchedules;',
      '    address[] public vestingBeneficiaries;',
      '    uint256 public totalVested;',
      '',
      '    event Transfer(address indexed from, address indexed to, uint256 value);',
      '    event Approval(address indexed owner, address indexed spender, uint256 value);',
      '    event VestingCreated(address indexed beneficiary, uint256 amount, uint256 startTime, uint256 cliffDuration, uint256 vestingDuration);',
      '    event TokensReleased(address indexed beneficiary, uint256 amount);',
      '    event VestingRevoked(address indexed beneficiary, uint256 unvestedAmount);',
      '',
      '    modifier onlyOwner() {',
      '        require(msg.sender == owner, "Not owner");',
      '        _;',
      '    }',
      '',
      `    constructor() {`,
      `        owner = msg.sender;`,
      `        totalSupply = ${totalSupplyRaw} * 10 ** decimals;`,
      `        balanceOf[msg.sender] = totalSupply;`,
      '    }',
      '',
      '    // ── ERC20 Functions ──',
      '',
      '    function transfer(address to, uint256 amount) public returns (bool) {',
      '        require(balanceOf[msg.sender] >= amount, "Insufficient balance");',
      '        balanceOf[msg.sender] -= amount;',
      '        balanceOf[to] += amount;',
      '        emit Transfer(msg.sender, to, amount);',
      '        return true;',
      '    }',
      '',
      '    function approve(address spender, uint256 amount) public returns (bool) {',
      '        allowance[msg.sender][spender] = amount;',
      '        emit Approval(msg.sender, spender, amount);',
      '        return true;',
      '    }',
      '',
      '    function transferFrom(address from, address to, uint256 amount) public returns (bool) {',
      '        require(balanceOf[from] >= amount, "Insufficient balance");',
      '        require(allowance[from][msg.sender] >= amount, "Allowance exceeded");',
      '        allowance[from][msg.sender] -= amount;',
      '        balanceOf[from] -= amount;',
      '        balanceOf[to] += amount;',
      '        emit Transfer(from, to, amount);',
      '        return true;',
      '    }',
      '',
      '    function mint(address to, uint256 amount) public onlyOwner returns (bool) {',
      '        totalSupply += amount;',
      '        balanceOf[to] += amount;',
      '        emit Transfer(address(0), to, amount);',
      '        return true;',
      '    }',
      '',
      '    function burn(uint256 amount) public returns (bool) {',
      '        require(balanceOf[msg.sender] >= amount, "Insufficient balance");',
      '        balanceOf[msg.sender] -= amount;',
      '        totalSupply -= amount;',
      '        emit Transfer(msg.sender, address(0), amount);',
      '        return true;',
      '    }',
      '',
      '    // ── Vesting Functions ──',
      '',
      '    /**',
      '     * @dev Creates a vesting schedule for a team member',
      '     * @param beneficiary Address of the team member',
      '     * @param amount Total tokens to vest',
      '     * @param cliffDuration Cliff period in seconds (e.g., 180 days = 15552000)',
      '     * @param vestingDuration Total vesting duration in seconds (e.g., 730 days = 63072000)',
      '     */',
      '    function createVestingSchedule(',
      '        address beneficiary,',
      '        uint256 amount,',
      '        uint256 cliffDuration,',
      '        uint256 vestingDuration',
      '    ) external onlyOwner {',
      '        require(beneficiary != address(0), "Invalid beneficiary");',
      '        require(amount > 0, "Amount must be > 0");',
      '        require(vestingDuration > cliffDuration, "Vesting must exceed cliff");',
      '        require(vestingSchedules[beneficiary].totalAmount == 0, "Schedule exists");',
      '        require(balanceOf[msg.sender] >= amount, "Insufficient balance");',
      '',
      '        // Lock tokens from owner',
      '        balanceOf[msg.sender] -= amount;',
      '        totalVested += amount;',
      '',
      '        vestingSchedules[beneficiary] = VestingSchedule({',
      '            totalAmount: amount,',
      '            startTime: block.timestamp,',
      '            cliffDuration: cliffDuration,',
      '            vestingDuration: vestingDuration,',
      '            released: 0,',
      '            revoked: false',
      '        });',
      '',
      '        vestingBeneficiaries.push(beneficiary);',
      '        emit VestingCreated(beneficiary, amount, block.timestamp, cliffDuration, vestingDuration);',
      '    }',
      '',
      '    /**',
      '     * @dev Calculate vested amount for a beneficiary',
      '     */',
      '    function vestedAmount(address beneficiary) public view returns (uint256) {',
      '        VestingSchedule memory schedule = vestingSchedules[beneficiary];',
      '        if (schedule.totalAmount == 0 || schedule.revoked) return 0;',
      '        if (block.timestamp < schedule.startTime + schedule.cliffDuration) return 0;',
      '        if (block.timestamp >= schedule.startTime + schedule.vestingDuration) {',
      '            return schedule.totalAmount;',
      '        }',
      '        return (schedule.totalAmount * (block.timestamp - schedule.startTime)) / schedule.vestingDuration;',
      '    }',
      '',
      '    /**',
      '     * @dev Release vested tokens to the caller',
      '     */',
      '    function releaseVestedTokens() external {',
      '        VestingSchedule storage schedule = vestingSchedules[msg.sender];',
      '        require(schedule.totalAmount > 0, "No vesting schedule");',
      '        require(!schedule.revoked, "Vesting revoked");',
      '',
      '        uint256 vested = vestedAmount(msg.sender);',
      '        uint256 releasable = vested - schedule.released;',
      '        require(releasable > 0, "Nothing to release");',
      '',
      '        schedule.released += releasable;',
      '        totalVested -= releasable;',
      '        balanceOf[msg.sender] += releasable;',
      '        emit TokensReleased(msg.sender, releasable);',
      '        emit Transfer(address(this), msg.sender, releasable);',
      '    }',
      '',
      '    /**',
      '     * @dev Revoke vesting schedule (only owner)',
      '     */',
      '    function revokeVesting(address beneficiary) external onlyOwner {',
      '        VestingSchedule storage schedule = vestingSchedules[beneficiary];',
      '        require(schedule.totalAmount > 0, "No vesting schedule");',
      '        require(!schedule.revoked, "Already revoked");',
      '',
      '        uint256 vested = vestedAmount(beneficiary);',
      '        uint256 unvested = schedule.totalAmount - vested;',
      '',
      '        schedule.revoked = true;',
      '',
      '        // Release vested portion to beneficiary',
      '        uint256 releasable = vested - schedule.released;',
      '        if (releasable > 0) {',
      '            schedule.released += releasable;',
      '            balanceOf[beneficiary] += releasable;',
      '            totalVested -= releasable;',
      '            emit TokensReleased(beneficiary, releasable);',
      '        }',
      '',
      '        // Return unvested to owner',
      '        if (unvested > 0) {',
      '            balanceOf[owner] += unvested;',
      '            totalVested -= unvested;',
      '        }',
      '',
      '        emit VestingRevoked(beneficiary, unvested);',
      '    }',
      '',
      '    /**',
      '     * @dev Get vesting info for a beneficiary',
      '     */',
      '    function getVestingInfo(address beneficiary) external view returns (',
      '        uint256 total,',
      '        uint256 vested,',
      '        uint256 released,',
      '        uint256 releasable,',
      '        bool revoked',
      '    ) {',
      '        VestingSchedule memory schedule = vestingSchedules[beneficiary];',
      '        uint256 _vested = vestedAmount(beneficiary);',
      '        return (',
      '            schedule.totalAmount,',
      '            _vested,',
      '            schedule.released,',
      '            _vested - schedule.released,',
      '            schedule.revoked',
      '        );',
      '    }',
      '',
      '    /**',
      '     * @dev Get number of vesting beneficiaries',
      '     */',
      '    function getVestingBeneficiaryCount() external view returns (uint256) {',
      '        return vestingBeneficiaries.length;',
      '    }',
      '}',
      '',
    ].join('\n');
  }

  /**
   * Generate SPDX license identifier
   */
  private generateSPDX(license: string): string {
    const licenseMap: Record<string, string> = {
      'MIT': 'MIT',
      'Apache-2.0': 'Apache-2.0',
      'GPL-3.0': 'GPL-3.0',
      'ISC': 'ISC',
    };

    const licenseStr = licenseMap[license] || 'MIT';
    return `// SPDX-License-Identifier: ${licenseStr}`;
  }

  /**
   * Generate pragma directive
   */
  private generatePragma(version: string): string {
    return `pragma solidity ${version};`;
  }

  /**
   * Generate import statements
   */
  private generateImports(imports: string[]): string {
    return imports
      .map((imp) => {
        let normalized = imp;
        // If the import path includes a 'contracts/...' segment, normalize to @openzeppelin/contracts/<path>
        const m = imp.match(/contracts\/(.*)$/i);
        if (m && m[1]) {
          normalized = `@openzeppelin/contracts/${m[1]}`;
        } else {
          normalized = normalized
            .replace(/OpenZeppelin\/?openzeppelin-solidity/i, '@openzeppelin/contracts')
            .replace(/openzeppelin-solidity/i, '@openzeppelin/contracts')
            .replace(/OpenZeppelin/i, '@openzeppelin/contracts');
        }
        return `import "${normalized}";`;
      })
      .join('\n');
  }

  /**
   * Generate contract declaration
   */
  private generateContractDeclaration(blueprint: ContractBlueprint): string {
    let declaration = `contract ${blueprint.contractName}`;

    if (blueprint.inheritance && blueprint.inheritance.length > 0) {
      declaration += ` is ${blueprint.inheritance.join(', ')}`;
    }

    declaration += ' {';
    return declaration;
  }

  /**
   * Generate state variables
   */
  private generateStateVariables(variables: StateVariable[]): string {
    const declarations = variables.map((variable) => {
      let declaration = '';

      if (variable.description) {
        declaration += `    /// @dev ${variable.description}\n`;
      }

      // Emit: <type>[[]] <visibility> <name> [= value];
      declaration += '    ';
      declaration += variable.type + (variable.isArray ? '[]' : '');
      declaration += ' ' + (variable.visibility || 'public');
      // Insert constant/immutable after visibility and before name
      if (variable.isConstant) {
        declaration += ' constant';
      }
      if (variable.isImmutable) {
        declaration += ' immutable';
      }

      declaration += ' ' + variable.name;

      if (variable.initialValue !== undefined) {
        let val: any = variable.initialValue;
        // Sanitize: remove commas from numeric-looking values
        if (typeof val === 'string') {
          val = val.replace(/[,]/g, '');
        }
        // If the value is a quoted string that looks like an expression, remove outer quotes
        if (typeof val === 'string') {
          const trimmed = val.trim();
          if ((/^".*"$/).test(trimmed) || (/^'.*'$/).test(trimmed)) {
            const inner = trimmed.substring(1, trimmed.length - 1);
            if (/^[0-9\s\*\+\-\/\^\(\)]+$/.test(inner)) {
              val = inner;
            }
          }
        }
        // For string types, ensure the value is wrapped in quotes
        if (variable.type === 'string') {
          const strVal = String(val).trim();
          if (!strVal.startsWith('"') && !strVal.startsWith("'")) {
            val = `"${strVal}"`;
          }
        }
        declaration += ' = ' + val;
      }
      declaration += ';';
      return declaration;
    });

    return declarations.join('\n');
  }

  /**
   * Generate events
   */
  private generateEvents(events: any[]): string {
    const eventDeclarations = events.map((event) => {
      let declaration = '';

      if (event.description) {
        declaration += `    /// @notice ${event.description}\n`;
      }

      declaration += `    event ${event.name}(`;

      if (event.parameters && event.parameters.length > 0) {
        const paramDecls = event.parameters.map((param: FunctionParameter) => {
          let paramStr = `${param.type}`;
          if (param.isArray) {
            paramStr += '[]';
          }
          // Only mark indexed for common indexed types
          if (param.type === 'address' || param.type.startsWith('uint') || param.type === 'uint256') {
            paramStr += ` indexed ${param.name}`;
          } else {
            paramStr += ` ${param.name}`;
          }
          return paramStr;
        });
        declaration += paramDecls.join(', ');
      }

      declaration += ');';
      return declaration;
    });

    return eventDeclarations.join('\n');
  }

  /**
   * Generate modifiers
   */
  private generateModifiers(modifiers: any[]): string {
    const modifierDeclarations = modifiers.map((modifier) => {
      let declaration = '';

      if (modifier.description) {
        declaration += `    /// @dev ${modifier.description}\n`;
      }

      declaration += `    modifier ${modifier.name}(`;

      if (modifier.parameters && modifier.parameters.length > 0) {
        const paramDecls = modifier.parameters.map(
          (param: FunctionParameter) => `${param.type} ${param.name}`,
        );
        declaration += paramDecls.join(', ');
      }

      declaration += ') {\n';

      if (modifier.body) {
        declaration += modifier.body;
      } else {
        declaration += '        _;\n';
      }

      declaration += '    }';
      return declaration;
    });

    return modifierDeclarations.join('\n\n');
  }

  /**
   * Generate constructor
   */
  private generateFunction(func: ContractFunction, blueprint: ContractBlueprint): string {
    let code = '';

    if (func.description) {
      code += `    /// @notice ${func.description}\n`;
    }
    // Handle constructor specially
    if (func.name === 'constructor') {
      code += `    constructor(`;
      if (func.parameters && func.parameters.length > 0) {
        const paramDecls = func.parameters.map(
          (param: FunctionParameter) => `${param.type}${param.isArray ? '[]' : ''} ${param.name}`,
        );
        code += paramDecls.join(', ');
      }
      code += ')';
      if (func.modifiers && func.modifiers.length > 0) {
        code += ` ${func.modifiers.join(' ')}`;
      }
      code += ' {\n';
      if (func.body) {
        code += func.body;
      } else {
        code += this.generateDefaultFunctionBody(func, blueprint);
      }
      code += '    }';
      return code;
    }

    // Normal functions
    if (func.returnTypes && func.returnTypes.length > 0) {
      code += `    /// @return ${func.returnTypes.join(', ')}\n`;
    }

    code += `    function ${func.name}(`;
    if (func.parameters && func.parameters.length > 0) {
      const paramDecls = func.parameters.map(
        (param: FunctionParameter) => `${param.type}${param.isArray ? '[]' : ''} ${param.name}`,
      );
      code += paramDecls.join(', ');
    }
    code += ')';

    // Visibility
    if (func.visibility) {
      code += ` ${func.visibility}`;
    }

    if (func.isPayable) {
      code += ' payable';
    }

    if (func.isMutable === false) {
      code += ' view';
    }

    if (func.modifiers && func.modifiers.length > 0) {
      code += ` ${func.modifiers.join(' ')}`;
    }

    if (func.returnTypes && func.returnTypes.length > 0) {
      code += ` returns (${func.returnTypes.join(', ')})`;
    }

    code += ' {\n';
    if (func.body) {
      code += func.body;
    } else {
      code += this.generateDefaultFunctionBody(func, blueprint);
    }
    code += '    }';
    return code;
  }

  /**
   * Generate all functions except constructor
   */
  private generateFunctions(functions: ContractFunction[], blueprint: ContractBlueprint): string {
    return functions
      .map((func) => {
        let code = '';

        if (func.description) {
          code += `    /// @notice ${func.description}\n`;
        }

        if (func.returnTypes && func.returnTypes.length > 0) {
          code += `    /// @return ${func.returnTypes.join(', ')}\n`;
        }

        // function signature: function name(params) visibility [payable] [view/pure] [modifiers] returns (...)
        code += `    function ${func.name}(`;

        if (func.parameters && func.parameters.length > 0) {
          const paramDecls = func.parameters.map(
            (param: FunctionParameter) => `${param.type}${param.isArray ? '[]' : ''} ${param.name}`,
          );
          code += paramDecls.join(', ');
        }

        code += ')';

        if (func.visibility) {
          code += ` ${func.visibility}`;
        }

        if (func.isPayable) {
          code += ' payable';
        }

        if (func.isMutable === false) {
          code += ' view';
        }

        if (func.modifiers && func.modifiers.length > 0) {
          code += ` ${func.modifiers.join(' ')}`;
        }

        if (func.returnTypes && func.returnTypes.length > 0) {
          code += ` returns (${func.returnTypes.join(', ')})`;
        }

        code += ' {\n';

        if (func.body) {
          code += func.body;
        } else {
          code += this.generateDefaultFunctionBody(func, blueprint);
        }

        code += '    }';
        return code;
      })
      .join('\n\n');
  }

  /**
   * Generate default function body when not specified
   */
  private generateDefaultFunctionBody(func: ContractFunction, blueprint: ContractBlueprint): string {
    let body = '';

    // If view/pure, provide minimal return
    if (!func.isMutable && func.returnTypes && func.returnTypes.length > 0) {
      body += `        revert("Not implemented");\n`;
      return body;
    }

    // For mutable functions, provide basic require check
    if (func.modifiers && func.modifiers.includes('onlyOwner')) {
      body += `        // Only owner can execute\n`;
    }

    // Add empty line for implementation
    body += `        // TODO: Implement ${func.name}\n`;

    return body;
  }
}
