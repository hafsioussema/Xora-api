import { Injectable, NotFoundException, ForbiddenException, UnauthorizedException, BadRequestException, InternalServerErrorException } from '@nestjs/common';
import { InjectModel } from '@nestjs/mongoose';
import { Model, Types } from 'mongoose';
import { randomBytes } from 'crypto';
import * as tf from '@tensorflow/tfjs';
import { TeachableProject, TeachableProjectDocument } from './schemas/teachable-project.schema';

@Injectable()
export class TeachableService {
    constructor(
        @InjectModel(TeachableProject.name)
        private projectModel: Model<TeachableProjectDocument>,
    ) {}

    async createProject(userId: string, data: Partial<TeachableProject>) {
        const shareToken = randomBytes(16).toString('hex');
        const project = new this.projectModel({
            ...data,
            userId: new Types.ObjectId(userId),
            shareToken,
        });
        return project.save();
    }

    async getUserProjects(userId: string) {
        return this.projectModel
            .find({ userId: new Types.ObjectId(userId) })
            .sort({ updatedAt: -1 })
            .select('-modelWeights -deployedModelTopology -deployedModelWeightSpecs -deployedModelWeightData')
            .lean();
    }

    async getProjectById(userId: string, projectId: string) {
        const project = await this.projectModel.findById(projectId).lean();
        if (!project) throw new NotFoundException('Project not found');
        if (project.userId.toString() !== userId) throw new ForbiddenException('Not your project');
        return project;
    }

    async updateProject(userId: string, projectId: string, data: Partial<TeachableProject>) {
        const project = await this.projectModel.findById(projectId);
        if (!project) throw new NotFoundException('Project not found');
        if (project.userId.toString() !== userId) throw new ForbiddenException('Not your project');

        Object.assign(project, data);
        return project.save();
    }

    async deleteProject(userId: string, projectId: string) {
        const project = await this.projectModel.findById(projectId);
        if (!project) throw new NotFoundException('Project not found');
        if (project.userId.toString() !== userId) throw new ForbiddenException('Not your project');
        await project.deleteOne();
        return { message: 'Project deleted' };
    }

    async generateShareLink(userId: string, projectId: string) {
        const project = await this.projectModel.findById(projectId);
        if (!project) throw new NotFoundException('Project not found');
        if (project.userId.toString() !== userId) throw new ForbiddenException('Not your project');

        project.isPublic = true;
        if (!project.shareToken) {
            project.shareToken = randomBytes(16).toString('hex');
        }
        await project.save();

        return { shareToken: project.shareToken };
    }

    async getSharedProject(shareToken: string) {
        const project = await this.projectModel
            .findOne({ shareToken, isPublic: true })
            .select('-deployedModelTopology -deployedModelWeightSpecs -deployedModelWeightData')
            .lean();
        if (!project) throw new NotFoundException('Shared project not found');
        return project;
    }

    // ── API Deployment ──

    async deployAsApi(userId: string, data: {
        name: string;
        modality: string;
        modelTopology: string;
        modelWeightSpecs: string;
        modelWeightData?: string;
        classLabels: { index: number; id: string; name: string }[];
        classes?: any[];
        hyperparameters?: any;
        modelWeights?: string;
    }) {
        const apiKey = `tm_${randomBytes(24).toString('hex')}`;

        // Create a new project (or could update existing)
        const project = new this.projectModel({
            userId: new Types.ObjectId(userId),
            name: data.name || 'API Model',
            modality: data.modality || 'image',
            classes: data.classes || data.classLabels.map(l => ({ id: l.id, name: l.name, sampleCount: 0 })),
            modelWeights: data.modelWeights || '{}',
            hyperparameters: data.hyperparameters || { epochs: 50, learningRate: 0.001, batchSize: 16 },
            shareToken: randomBytes(16).toString('hex'),
            isPublic: false,
            apiKey,
            isDeployed: true,
            deployedModelTopology: data.modelTopology,
            deployedModelWeightSpecs: data.modelWeightSpecs,
            deployedModelWeightData: data.modelWeightData,
            deployedClassLabels: data.classLabels,
            apiCallCount: 0,
        });

        await project.save();

        return {
            apiKey,
            projectId: project._id.toString(),
            endpoint: `/teachable/api/predict`,
            classLabels: data.classLabels,
        };
    }

    async predictWithApiKey(apiKey: string, inputData: number[]) {
        const project = await this.projectModel.findOne({ apiKey, isDeployed: true });
        if (!project) throw new UnauthorizedException('Invalid API key or model not deployed');

        // Increment call count
        project.apiCallCount = (project.apiCallCount || 0) + 1;
        await project.save();

        try {
            let predictions: Record<string, number> = {};

            if (project.deployedModelTopology && project.deployedModelTopology.includes('"type":"knn"')) {
                // KNN models are harder to dynamically run off-client without custom algorithms
                // For this true API upgrade, we return a fallback response asking for sequential models
                throw new BadRequestException('API Inference is currently only supported for Advanced Training (Transfer Learning) models, not Quick KNN models.');
            } else if (project.deployedModelTopology && project.deployedModelWeightData) {
                // Transfer Learning Sequential Model
                const topology = JSON.parse(project.deployedModelTopology);
                const weightSpecs = JSON.parse(project.deployedModelWeightSpecs);
                const b = Buffer.from(project.deployedModelWeightData, 'base64');
                const arrayBuffer = b.buffer.slice(b.byteOffset, b.byteOffset + b.byteLength);

                // Load TF.js sequentially
                const ioHandler = tf.io.fromMemory(
                    topology,
                    weightSpecs,
                    arrayBuffer
                );
                const model = await tf.loadLayersModel(ioHandler);

                // Assuming inputData contains the exact extracted feature array [1xDIM]
                let inputTensor = tf.tensor2d([inputData]);

                // Run prediction
                const predTensor = model.predict(inputTensor) as tf.Tensor;
                const probabilities = await predTensor.data();

                // Format with labels
                const classesWithData = project.deployedClassLabels || [];
                classesWithData.forEach((lbl, idx) => {
                    predictions[lbl.name || lbl.id] = probabilities[idx];
                });

                // Cleanup
                inputTensor.dispose();
                predTensor.dispose();
            } else {
                throw new BadRequestException('Invalid model artifacts stored. Redeploy model.');
            }

            return {
                modelName: project.name,
                modality: project.modality,
                predictions,
            };

        } catch (error: any) {
            console.error('TFJS Inference Error:', error.message);
            throw new InternalServerErrorException('Model reasoning failed: ' + error.message);
        }
    }

    async getApiInfo(apiKey: string) {
        const project = await this.projectModel
            .findOne({ apiKey, isDeployed: true })
            .select('name modality deployedClassLabels apiCallCount createdAt')
            .lean();
        if (!project) throw new NotFoundException('API not found');
        return project;
    }

    async getUserApis(userId: string) {
        return this.projectModel
            .find({ userId: new Types.ObjectId(userId), isDeployed: true })
            .sort({ updatedAt: -1 })
            .select('name modality apiKey deployedClassLabels apiCallCount isDeployed createdAt updatedAt')
            .lean();
    }

    async revokeApiKey(userId: string, projectId: string) {
        const project = await this.projectModel.findById(projectId);
        if (!project) throw new NotFoundException('Project not found');
        if (project.userId.toString() !== userId) throw new ForbiddenException('Not your project');

        project.isDeployed = false;
        project.apiKey = null;
        await project.save();

        return { message: 'API key revoked' };
    }
}
