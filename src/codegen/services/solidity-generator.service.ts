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
    const nameLooksLikeToken = !!blueprint.contractName && /token/i.test(blueprint.contractName);
    return nameLooksLikeToken;
  }

  private generateMinimalERC20(blueprint: ContractBlueprint): string {
    const name = blueprint.contractName || 'MyToken';
    const symbol = (blueprint.stateVariables && blueprint.stateVariables.find(v => v.name && /symbol/i.test(v.name)))?.initialValue || 'TKN';
    const initial = (blueprint.stateVariables && blueprint.stateVariables.find(v => /supply/i.test(v.name)))?.initialValue || '1000000 * 10 ** 18';

    return `// SPDX-License-Identifier: MIT\n\npragma solidity ^0.8.20;\n\ncontract ${name} {\n    string public name = "${name}";\n    string public symbol = "${symbol}";\n    uint8 public decimals = 18;\n    uint256 public totalSupply = ${initial};\n\n    mapping(address => uint256) public balanceOf;\n    mapping(address => mapping(address => uint256)) public allowance;\n\n    event Transfer(address indexed from, address indexed to, uint256 value);\n    event Approval(address indexed owner, address indexed spender, uint256 value);\n\n    constructor() {\n        balanceOf[msg.sender] = totalSupply;\n    }\n\n    function transfer(address to, uint256 amount) public returns (bool) {\n        require(balanceOf[msg.sender] >= amount, "Insufficient balance");\n        balanceOf[msg.sender] -= amount;\n        balanceOf[to] += amount;\n        emit Transfer(msg.sender, to, amount);\n        return true;\n    }\n\n    function approve(address spender, uint256 amount) public returns (bool) {\n        allowance[msg.sender][spender] = amount;\n        emit Approval(msg.sender, spender, amount);\n        return true;\n    }\n\n    function transferFrom(address from, address to, uint256 amount) public returns (bool) {\n        require(balanceOf[from] >= amount, "Insufficient balance");\n        require(allowance[from][msg.sender] >= amount, "Allowance exceeded");\n        allowance[from][msg.sender] -= amount;\n        balanceOf[from] -= amount;\n        balanceOf[to] += amount;\n        emit Transfer(from, to, amount);\n        return true;\n    }\n\n    function mint(address to, uint256 amount) public returns (bool) {\n        totalSupply += amount;\n        balanceOf[to] += amount;\n        emit Transfer(address(0), to, amount);\n        return true;\n    }\n\n    function burn(uint256 amount) public returns (bool) {\n        require(balanceOf[msg.sender] >= amount, "Insufficient balance");\n        balanceOf[msg.sender] -= amount;\n        totalSupply -= amount;\n        emit Transfer(msg.sender, address(0), amount);\n        return true;\n    }\n}\n`;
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
