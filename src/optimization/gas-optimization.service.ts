import { Injectable, Logger } from '@nestjs/common';
import { ContractBlueprint } from '../codegen/interfaces/blueprint.interface';

/**
 * Service for gas optimization recommendations and analysis
 */
@Injectable()
export class GasOptimizationService {
  private readonly logger = new Logger(GasOptimizationService.name);

  /**
   * Analyze contract for gas optimization opportunities
   */
  analyzeForOptimization(blueprint: ContractBlueprint): {
    optimizations: GasOptimization[];
    estimatedSavings: number;
    totalIssues: number;
  } {
    this.logger.log(`⛽ Analyzing ${blueprint.contractName} for gas optimization`);

    const optimizations: GasOptimization[] = [];

    // Check 1: State variable packing
    const packingOptimizations = this.checkStateVariablePacking(blueprint);
    optimizations.push(...packingOptimizations);

    // Check 2: Function visibility
    const visibilityOptimizations = this.checkFunctionVisibility(blueprint);
    optimizations.push(...visibilityOptimizations);

    // Check 3: Storage vs Memory
    const storageOptimizations = this.checkStorageUsage(blueprint);
    optimizations.push(...storageOptimizations);

    // Check 4: Loop optimization
    const loopOptimizations = this.checkLoopOptimization(blueprint);
    optimizations.push(...loopOptimizations);

    // Check 5: Library usage
    const libraryOptimizations = this.checkLibraryUsage(blueprint);
    optimizations.push(...libraryOptimizations);

    const estimatedSavings = optimizations.reduce((sum, opt) => sum + opt.gasSaved, 0);

    this.logger.log(
      `✅ Found ${optimizations.length} optimization opportunities (est. ${estimatedSavings} gas saved)`,
    );

    return {
      optimizations,
      estimatedSavings,
      totalIssues: optimizations.length,
    };
  }

  /**
   * Generate optimized Solidity code
   */
  generateOptimizedCode(blueprint: ContractBlueprint, code: string): string {
    this.logger.log(`🔧 Generating optimized code`);

    let optimized = code;

    // Optimization 1: Use unchecked for safe arithmetic
    optimized = this.applyUncheckedOptimization(optimized);

    // Optimization 2: Pack state variables
    optimized = this.applyStatePacking(optimized, blueprint);

    // Optimization 3: Use efficient loops
    optimized = this.applyLoopOptimization(optimized);

    // Optimization 4: Optimize storage access
    optimized = this.applyStorageOptimization(optimized);

    // Optimization 5: Use assembly for critical paths
    if (this.shouldUseAssembly(blueprint)) {
      optimized = this.applyAssemblyOptimization(optimized);
    }

    return optimized;
  }

  /**
   * Check for state variable packing opportunities
   */
  private checkStateVariablePacking(blueprint: ContractBlueprint): GasOptimization[] {
    const optimizations: GasOptimization[] = [];

    const vars = blueprint.stateVariables || [];

    // Group by size
    let packedSize = 0;
    let canPackMore = true;

    for (const variable of vars) {
      const size = this.getVariableSize(variable.type);
      if (packedSize + size <= 32) {
        packedSize += size;
      } else {
        canPackMore = false;
        break;
      }
    }

    if (canPackMore && packedSize < 32) {
      optimizations.push({
        type: 'STATE_PACKING',
        severity: 'medium',
        description: `Consider packing state variables to save storage slots`,
        solution: `Group uint256 with smaller types (uint8, bool, address, etc)`,
        gasSaved: 20000, // Approximate
      });
    }

    return optimizations;
  }

  /**
   * Check function visibility
   */
  private checkFunctionVisibility(blueprint: ContractBlueprint): GasOptimization[] {
    const optimizations: GasOptimization[] = [];

    const publicFunctions = (blueprint.functions || []).filter(
      (f) => f.visibility === 'public',
    );

    if (publicFunctions.length > 3) {
      optimizations.push({
        type: 'FUNCTION_VISIBILITY',
        severity: 'low',
        description: 'Consider using external instead of public for functions not called internally',
        solution: 'Change visibility from public to external where applicable',
        gasSaved: 500, // Approximate
      });
    }

    return optimizations;
  }

  /**
   * Check storage/memory usage
   */
  private checkStorageUsage(blueprint: ContractBlueprint): GasOptimization[] {
    const optimizations: GasOptimization[] = [];

    const hasArrays = (blueprint.stateVariables || []).some(
      (v) => v.isArray,
    );

    if (hasArrays) {
      optimizations.push({
        type: 'STORAGE_OPTIMIZATION',
        severity: 'medium',
        description: 'Dynamic arrays in storage can be expensive',
        solution: 'Consider using mappings instead of arrays when possible',
        gasSaved: 15000,
      });
    }

    return optimizations;
  }

  /**
   * Check loop optimization opportunities
   */
  private checkLoopOptimization(blueprint: ContractBlueprint): GasOptimization[] {
    const optimizations: GasOptimization[] = [];

    const hasComplexFunctions = (blueprint.functions || []).some(
      (f) => f.description?.includes('loop') || f.description?.includes('iterate'),
    );

    if (hasComplexFunctions) {
      optimizations.push({
        type: 'LOOP_OPTIMIZATION',
        severity: 'high',
        description: 'Loops can consume significant gas',
        solution: 'Use unchecked increment, limit loop iterations, consider off-chain processing',
        gasSaved: 50000,
      });
    }

    return optimizations;
  }

  /**
   * Check library usage
   */
  private checkLibraryUsage(blueprint: ContractBlueprint): GasOptimization[] {
    const optimizations: GasOptimization[] = [];

    const imports = blueprint.imports || [];

    if (imports.length === 0) {
      optimizations.push({
        type: 'LIBRARY_USAGE',
        severity: 'low',
        description: 'Consider using SafeMath library alternatives',
        solution: 'Use Solidity 0.8+ builtin overflow checks or OpenZeppelin SafeMath',
        gasSaved: 10000,
      });
    }

    return optimizations;
  }

  /**
   * Get variable size in bytes
   */
  private getVariableSize(type: string): number {
    if (type.startsWith('uint')) {
      const match = type.match(/uint(\d+)/);
      return match ? parseInt(match[1]) / 8 : 32;
    }
    if (type.startsWith('int')) {
      const match = type.match(/int(\d+)/);
      return match ? parseInt(match[1]) / 8 : 32;
    }
    if (type === 'address') return 20;
    if (type === 'bool') return 1;
    if (type.includes('[]')) return 32; // Dynamic arrays use one slot
    return 32; // Default
  }

  /**
   * Check if assembly optimization makes sense
   */
  private shouldUseAssembly(blueprint: ContractBlueprint): boolean {
    // Use assembly only for critical mathematical operations
    const hasMath = (blueprint.functions || []).some(
      (f) => f.name.includes('calc') || f.name.includes('compute'),
    );
    return hasMath;
  }

  /**
   * Apply unchecked optimization
   */
  private applyUncheckedOptimization(code: string): string {
    // This would add 'unchecked' blocks for safe arithmetic
    // Pattern: i++, i+=1, etc.
    return code.replace(
      /for\s*\(\s*(\w+)\s*=\s*0;\s*\1\s*<\s*(.+?);\s*\1\+\+\s*\)/g,
      'for (unchecked { uint256 $1 = 0 }; $1 < $2; unchecked { $1++ })',
    );
  }

  /**
   * Apply state variable packing
   */
  private applyStatePacking(code: string, blueprint: ContractBlueprint): string {
    // This would reorder state variables for optimal packing
    return code;
  }

  /**
   * Apply loop optimization
   */
  private applyLoopOptimization(code: string): string {
    // Add unchecked blocks to loops
    return code.replace(
      /(\w+)\+\+/g,
      'unchecked { $1++ }',
    );
  }

  /**
   * Apply storage optimization
   */
  private applyStorageOptimization(code: string): string {
    // Optimize storage reads/writes
    return code;
  }

  /**
   * Apply assembly optimization
   */
  private applyAssemblyOptimization(code: string): string {
    // Add assembly blocks for critical paths
    return code;
  }

  /**
   * Get optimization recommendations as string
   */
  getRecommendationsText(optimizations: GasOptimization[]): string {
    const highPriority = optimizations.filter((o) => o.severity === 'high');
    const mediumPriority = optimizations.filter((o) => o.severity === 'medium');
    const lowPriority = optimizations.filter((o) => o.severity === 'low');

    const text: string[] = ['Gas Optimization Recommendations:\n'];

    if (highPriority.length > 0) {
      text.push('🔴 HIGH PRIORITY:');
      highPriority.forEach((o) => {
        text.push(`  - ${o.description}`);
        text.push(`    Solution: ${o.solution}`);
        text.push(`    Est. savings: ${o.gasSaved} gas\n`);
      });
    }

    if (mediumPriority.length > 0) {
      text.push('\n🟠 MEDIUM PRIORITY:');
      mediumPriority.forEach((o) => {
        text.push(`  - ${o.description}`);
        text.push(`    Solution: ${o.solution}`);
        text.push(`    Est. savings: ${o.gasSaved} gas\n`);
      });
    }

    if (lowPriority.length > 0) {
      text.push('\n🟡 LOW PRIORITY:');
      lowPriority.forEach((o) => {
        text.push(`  - ${o.description}`);
        text.push(`    Solution: ${o.solution}`);
        text.push(`    Est. savings: ${o.gasSaved} gas\n`);
      });
    }

    return text.join('\n');
  }
}

/**
 * Gas optimization data structure
 */
interface GasOptimization {
  type: string;
  severity: 'low' | 'medium' | 'high';
  description: string;
  solution: string;
  gasSaved: number; // Approximate gas saved
}

export { GasOptimization };
