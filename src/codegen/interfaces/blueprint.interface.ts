/**
 * Blueprint Interface - Generated AI representation of Solidity contract
 * This is the intermediate format between LLM and Solidity Code Generator
 */

export interface FunctionParameter {
  name: string;
  type: string;
  description?: string;
  isArray?: boolean;
  isMutable?: boolean;
}

export interface StateVariable {
  name: string;
  type: string;
  visibility: 'public' | 'private' | 'internal' | 'external';
  isConstant?: boolean;
  isImmutable?: boolean;
  isArray?: boolean;
  initialValue?: string;
  description?: string;
}

export interface ContractFunction {
  name: string;
  visibility: 'public' | 'private' | 'internal' | 'external';
  isPayable?: boolean;
  isMutable?: boolean; // If false, view/pure
  parameters: FunctionParameter[];
  returnTypes?: string[];
  description?: string;
  modifiers?: string[];
  body?: string; // Optional implementation hint for code generator
}

export interface EventDefinition {
  name: string;
  parameters: FunctionParameter[];
  description?: string;
}

export interface ModifierDefinition {
  name: string;
  parameters: FunctionParameter[];
  body?: string;
  description?: string;
}

export interface ContractBlueprint {
  // Metadata
  contractName: string;
  description: string;
  version: string;
  author?: string;
  license: 'MIT' | 'Apache-2.0' | 'GPL-3.0' | 'ISC';
  
  // Solidity version
  solidityVersion: string; // e.g., "^0.8.20"
  
  // Core structure
  inheritance?: string[]; // e.g., ["ERC20", "Ownable"]
  stateVariables: StateVariable[];
  functions: ContractFunction[];
  events?: EventDefinition[];
  modifiers?: ModifierDefinition[];
  
  // Implementation details
  constructorParams?: FunctionParameter[];
  constructorBody?: string;
  
  // Metadata for code generation
  imports?: string[];
  usedLibraries?: string[];
  customImplementations?: Record<string, string>; // function name -> implementation
  
  // Generation metadata
  confidence: number; // 0-100
  warnings?: string[];
  generationId?: string;
  iterationCount?: number;
}

/**
 * Compilation error information
 */
export interface CompilationError {
  file: string;
  line: number;
  column: number;
  message: string;
  severity: 'error' | 'warning';
  code?: string;
}

/**
 * Compilation result
 */
export interface CompilationResult {
  success: boolean;
  code?: string; // Generated Solidity code
  errors?: CompilationError[];
  warnings?: CompilationError[];
  abi?: string; // JSON ABI
  bytecode?: string;
  devDoc?: string; // Natspec dev comments
  userDoc?: string; // Natspec user comments
  gasEstimates?: Record<string, any>;
  compileTime?: number; // ms
}

/**
 * Code generation request
 */
export interface CodeGenerationRequest {
  prompt: string;
  blueprintOverride?: Partial<ContractBlueprint>;
  maxIterations?: number; // Default: 3
  targetNetwork?: 'ethereum' | 'polygon' | 'arbitrum' | 'optimism';
}

/**
 * Code generation response with feedback loop info
 */
export interface CodeGenerationResponse {
  success: boolean;
  blueprint: ContractBlueprint;
  code: string;
  compilation: CompilationResult;
  iterations: CodeGenerationIteration[];
  totalIterations: number;
  generationTime: number; // ms
}

/**
 * Single iteration in the feedback loop
 */
export interface CodeGenerationIteration {
  iteration: number;
  blueprint: ContractBlueprint;
  code: string;
  compilation: CompilationResult;
  errors: CompilationError[];
  feedback?: string; // LLM feedback for next iteration
  timestamp: number;
}
