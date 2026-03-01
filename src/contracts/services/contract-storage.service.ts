import { Injectable, Logger } from '@nestjs/common';
import { InjectModel } from '@nestjs/mongoose';
import { Model } from 'mongoose';
import { GeneratedContract } from '../schemas/generated-contract.schema';
import { CodeGenerationResponse } from '../../codegen/interfaces/blueprint.interface';

/**
 * Service for persisting generated smart contracts to MongoDB
 */
@Injectable()
export class ContractStorageService {
  private readonly logger = new Logger(ContractStorageService.name);

  constructor(
    @InjectModel(GeneratedContract.name)
    private contractModel: Model<GeneratedContract>,
  ) {}

  /**
   * Save generated contract to database
   */
  async saveGeneratedContract(
    userPrompt: string,
    codeGenResponse: CodeGenerationResponse,
    userId?: string,
    tags?: string[],
  ): Promise<GeneratedContract> {
    this.logger.log(`💾 Saving contract: ${codeGenResponse.blueprint.contractName}`);

    try {
      const contract = new this.contractModel({
        contractName: codeGenResponse.blueprint.contractName,
        userPrompt,
        blueprint: codeGenResponse.blueprint,
        solidityCode: codeGenResponse.code,
        compilation: codeGenResponse.compilation,
        success: codeGenResponse.success,
        totalIterations: codeGenResponse.totalIterations,
        abi: codeGenResponse.compilation.abi,
        bytecode: codeGenResponse.compilation.bytecode,
        userId,
        tags: tags || [],
        status: codeGenResponse.success ? 'validated' : 'draft',
      });

      const saved = await contract.save();
      this.logger.log(`✅ Contract saved with ID: ${saved._id}`);
      return saved;
    } catch (error) {
      this.logger.error(`❌ Failed to save contract: ${error.message}`);
      throw error;
    }
  }

  /**
   * Get all contracts (paginated)
   */
  async getAllContracts(
    limit: number = 20,
    skip: number = 0,
  ): Promise<{ contracts: GeneratedContract[]; total: number }> {
    const [contracts, total] = await Promise.all([
      this.contractModel
        .find()
        .sort({ createdAt: -1 })
        .limit(limit)
        .skip(skip)
        .exec(),
      this.contractModel.countDocuments().exec(),
    ]);
    return { contracts, total };
  }

  /**
   * Get contract by ID
   */
  async getContractById(contractId: string): Promise<GeneratedContract> {
    return this.contractModel.findById(contractId).exec();
  }

  /**
   * Get all contracts for a user
   */
  async getUserContracts(
    userId: string,
    limit: number = 10,
    skip: number = 0,
  ): Promise<GeneratedContract[]> {
    return this.contractModel
      .find({ userId })
      .sort({ createdAt: -1 })
      .limit(limit)
      .skip(skip)
      .exec();
  }

  /**
   * Search contracts
   */
  async searchContracts(
    query: string,
    userId?: string,
    status?: string,
  ): Promise<GeneratedContract[]> {
    const filter: any = {
      $or: [
        { contractName: { $regex: query, $options: 'i' } },
        { userPrompt: { $regex: query, $options: 'i' } },
        { tags: { $in: [query] } },
      ],
    };

    if (userId) filter.userId = userId;
    if (status) filter.status = status;

    return this.contractModel.find(filter).sort({ createdAt: -1 }).exec();
  }

  /**
   * Update contract Solidity source code
   */
  async updateContractCode(
    contractId: string,
    solidityCode: string,
    contractName?: string,
  ): Promise<GeneratedContract> {
    const update: Record<string, any> = { solidityCode };
    if (contractName) update.contractName = contractName;
    return this.contractModel
      .findByIdAndUpdate(contractId, update, { new: true })
      .exec();
  }

  /**
   * Update contract status
   */
  async updateContractStatus(
    contractId: string,
    status: 'draft' | 'validated' | 'deployed' | 'archived',
  ): Promise<GeneratedContract> {
    return this.contractModel
      .findByIdAndUpdate(contractId, { status }, { new: true })
      .exec();
  }

  /**
   * Mark contract as deployed
   */
  async markDeployed(
    contractId: string,
    deploymentData: {
      address: string;
      network: string;
      txHash: string;
    },
  ): Promise<GeneratedContract> {
    return this.contractModel
      .findByIdAndUpdate(
        contractId,
        {
          status: 'deployed',
          deploymentAddress: deploymentData.address,
          deploymentNetwork: deploymentData.network,
          deploymentHash: deploymentData.txHash,
        },
        { new: true },
      )
      .exec();
  }

  /**
   * Save audit result on a contract
   */
  async saveAuditResult(
    contractId: string,
    auditResult: Record<string, any>,
  ): Promise<GeneratedContract> {
    this.logger.log(`🔒 Saving audit result for contract: ${contractId}`);
    return this.contractModel
      .findByIdAndUpdate(
        contractId,
        { auditResult, lastAuditedAt: new Date() },
        { new: true },
      )
      .exec();
  }

  /**
   * Get contracts that have been audited
   */
  async getAuditedContracts(
    limit: number = 20,
    skip: number = 0,
  ): Promise<{ contracts: GeneratedContract[]; total: number }> {
    const filter = { auditResult: { $exists: true, $ne: null } };
    const [contracts, total] = await Promise.all([
      this.contractModel
        .find(filter)
        .sort({ lastAuditedAt: -1 })
        .limit(limit)
        .skip(skip)
        .exec(),
      this.contractModel.countDocuments(filter).exec(),
    ]);
    return { contracts, total };
  }

  /**
   * Get deployment statistics
   */
  async getDeploymentStats(userId?: string): Promise<{
    total: number;
    successful: number;
    deployed: number;
    byNetwork: Record<string, number>;
  }> {
    const filter: any = {};
    if (userId) filter.userId = userId;

    const contracts = await this.contractModel.find(filter).exec();

    const stats = {
      total: contracts.length,
      successful: contracts.filter((c) => c.success).length,
      deployed: contracts.filter((c) => c.status === 'deployed').length,
      byNetwork: {} as Record<string, number>,
    };

    contracts.forEach((c) => {
      if (c.deploymentNetwork) {
        stats.byNetwork[c.deploymentNetwork] =
          (stats.byNetwork[c.deploymentNetwork] || 0) + 1;
      }
    });

    return stats;
  }

  /**
   * Delete contract
   */
  async deleteContract(contractId: string): Promise<void> {
    await this.contractModel.findByIdAndDelete(contractId).exec();
    this.logger.log(`🗑️ Contract deleted: ${contractId}`);
  }
}
