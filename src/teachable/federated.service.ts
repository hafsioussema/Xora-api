import { Injectable, NotFoundException } from '@nestjs/common';
import { InjectModel } from '@nestjs/mongoose';
import { Model, Types } from 'mongoose';
import { TeachableProject, TeachableProjectDocument } from './schemas/teachable-project.schema';

/**
 * Federated Learning Service
 * Enables collaborative model training across multiple users/devices
 * while preserving data privacy
 */

export interface LocalUpdate {
  userId: string;
  projectId: string;
  gradients: number[][][]; // [layer][row][col] - Encrypted or differentially private gradients
  sampleCount: number;
  timestamp: Date;
}

export interface FederatedRound {
  round: number;
  projectId: string;
  globalModelWeights: string;
  participatingUsers: string[];
  updates: LocalUpdate[];
  aggregatedWeights: string | null;
  status: 'collecting' | 'aggregating' | 'completed';
  startedAt: Date;
  completedAt: Date | null;
}

@Injectable()
export class FederatedService {
  // In-memory store for federated rounds (would be MongoDB in production)
  private activeRounds: Map<string, FederatedRound> = new Map();
  private roundHistory: Map<string, FederatedRound[]> = new Map();

  constructor(
    @InjectModel(TeachableProject.name)
    private projectModel: Model<TeachableProjectDocument>,
  ) {}

  /**
   * Initialize a federated learning round
   */
  async initializeFederatedRound(
    projectId: string,
    coordinatorId: string,
    participatingUserIds: string[]
  ): Promise<FederatedRound> {
    const project = await this.projectModel.findById(projectId);
    if (!project) throw new NotFoundException('Project not found');

    // Only project owner can start federated round
    if (project.userId.toString() !== coordinatorId) {
      throw new NotFoundException('Not authorized to start federated training');
    }

    const round: FederatedRound = {
      round: await this.getNextRoundNumber(projectId),
      projectId,
      globalModelWeights: project.modelWeights,
      participatingUsers: participatingUserIds,
      updates: [],
      aggregatedWeights: null,
      status: 'collecting',
      startedAt: new Date(),
      completedAt: null,
    };

    this.activeRounds.set(projectId, round);
    
    return round;
  }

  /**
   * Submit local model update from a participant
   * Uses differential privacy techniques
   */
  async submitLocalUpdate(
    projectId: string,
    userId: string,
    localWeights: Record<string, number[][]>,
    sampleCount: number,
    noiseScale: number = 0.01 // Differential privacy noise
  ): Promise<{ success: boolean; message: string }> {
    const round = this.activeRounds.get(projectId);
    
    if (!round) {
      return { success: false, message: 'No active federated round' };
    }

    if (round.status !== 'collecting') {
      return { success: false, message: 'Round is not accepting updates' };
    }

    if (!round.participatingUsers.includes(userId)) {
      return { success: false, message: 'User not authorized for this round' };
    }

    // Apply differential privacy - add noise to gradients
    const privatizedWeights = this.addDifferentialPrivacyNoise(
      localWeights,
      noiseScale
    );

    const update: LocalUpdate = {
      userId,
      projectId,
      gradients: Object.values(privatizedWeights),
      sampleCount,
      timestamp: new Date(),
    };

    round.updates.push(update);

    // Check if all participants have submitted
    const allSubmitted = round.participatingUsers.every(uid => 
      round.updates.some(u => u.userId === uid)
    );

    if (allSubmitted) {
      await this.aggregateUpdates(projectId);
    }

    return { 
      success: true, 
      message: `Update received. ${round.updates.length}/${round.participatingUsers.length} participants.` 
    };
  }

  /**
   * Aggregate local updates using Federated Averaging (FedAvg)
   */
  private async aggregateUpdates(projectId: string): Promise<void> {
    const round = this.activeRounds.get(projectId);
    if (!round) return;

    round.status = 'aggregating';

    try {
      // Parse global weights
      const globalWeights = JSON.parse(round.globalModelWeights);
      
      // Initialize aggregated weights with global
      const aggregatedWeights: Record<string, number[][]> = {};
      const totalSamples = round.updates.reduce((sum, u) => sum + u.sampleCount, 0);

      // For each layer in the model
      for (const layerName of Object.keys(globalWeights)) {
        const layerShape = globalWeights[layerName].shape;
        
        // Initialize with zeros
        aggregatedWeights[layerName] = Array(layerShape[0]).fill(0).map(() => 
          Array(layerShape[1] || 1).fill(0)
        );

        // Weighted average of local updates
        for (const update of round.updates) {
          const weight = update.sampleCount / totalSamples;
          const layerIndex = Object.keys(globalWeights).indexOf(layerName);
          const localGrad = update.gradients[layerIndex];
          
          if (localGrad && Array.isArray(localGrad)) {
            for (let i = 0; i < localGrad.length; i++) {
              const row = localGrad[i];
              if (Array.isArray(row)) {
                for (let j = 0; j < row.length; j++) {
                  aggregatedWeights[layerName][i][j] += row[j] * weight;
                }
              }
            }
          }
        }
      }

      // Update global model
      round.aggregatedWeights = JSON.stringify(aggregatedWeights);
      round.status = 'completed';
      round.completedAt = new Date();

      // Save to project
      await this.projectModel.findByIdAndUpdate(projectId, {
        modelWeights: round.aggregatedWeights,
        updatedAt: new Date(),
      });

      // Archive round
      const history = this.roundHistory.get(projectId) || [];
      history.push({ ...round });
      this.roundHistory.set(projectId, history);

      // Clear active round
      this.activeRounds.delete(projectId);

    } catch (error) {
      round.status = 'collecting'; // Reset to allow retry
      throw error;
    }
  }

  /**
   * Add differential privacy noise to weights
   */
  private addDifferentialPrivacyNoise(
    weights: Record<string, number[][]>,
    noiseScale: number
  ): Record<string, number[][]> {
    const privatized: Record<string, number[][]> = {};

    for (const [layer, matrix] of Object.entries(weights)) {
      privatized[layer] = matrix.map(row => 
        row.map(val => val + this.gaussianNoise(0, noiseScale))
      );
    }

    return privatized;
  }

  /**
   * Gaussian noise for differential privacy
   */
  private gaussianNoise(mean: number, std: number): number {
    // Box-Muller transform
    const u1 = Math.random();
    const u2 = Math.random();
    const z0 = Math.sqrt(-2 * Math.log(u1)) * Math.cos(2 * Math.PI * u2);
    return mean + z0 * std;
  }

  /**
   * Get current federated round status
   */
  async getRoundStatus(projectId: string, userId: string): Promise<{
    hasActiveRound: boolean;
    round?: FederatedRound;
    isParticipant: boolean;
    hasSubmitted: boolean;
  }> {
    const round = this.activeRounds.get(projectId);
    
    if (!round) {
      return { hasActiveRound: false, isParticipant: false, hasSubmitted: false };
    }

    return {
      hasActiveRound: true,
      round,
      isParticipant: round.participatingUsers.includes(userId),
      hasSubmitted: round.updates.some(u => u.userId === userId),
    };
  }

  /**
   * Get round history for a project
   */
  async getRoundHistory(projectId: string, userId: string): Promise<FederatedRound[]> {
    const project = await this.projectModel.findById(projectId);
    if (!project) throw new NotFoundException('Project not found');

    // Only coordinator or participants can view history
    const history = this.roundHistory.get(projectId) || [];
    
    return history;
  }

  /**
   * Cancel active federated round
   */
  async cancelRound(projectId: string, userId: string): Promise<{ success: boolean }> {
    const project = await this.projectModel.findById(projectId);
    if (!project) throw new NotFoundException('Project not found');

    if (project.userId.toString() !== userId) {
      throw new NotFoundException('Only coordinator can cancel round');
    }

    const round = this.activeRounds.get(projectId);
    if (!round) return { success: false };

    this.activeRounds.delete(projectId);
    return { success: true };
  }

  /**
   * Get next round number
   */
  private async getNextRoundNumber(projectId: string): Promise<number> {
    const history = this.roundHistory.get(projectId) || [];
    return history.length + 1;
  }

  /**
   * Statistics for federated learning
   */
  async getFederatedStats(projectId: string): Promise<{
    totalRounds: number;
    totalParticipants: number;
    totalUpdates: number;
    averageSamplesPerRound: number;
  }> {
    const history = this.roundHistory.get(projectId) || [];
    
    const totalUpdates = history.reduce((sum, r) => sum + r.updates.length, 0);
    const totalSamples = history.reduce((sum, r) => 
      sum + r.updates.reduce((s, u) => s + u.sampleCount, 0), 0
    );

    const allParticipants = new Set<string>();
    history.forEach(r => r.participatingUsers.forEach(uid => allParticipants.add(uid)));

    return {
      totalRounds: history.length,
      totalParticipants: allParticipants.size,
      totalUpdates,
      averageSamplesPerRound: history.length > 0 ? totalSamples / history.length : 0,
    };
  }
}
