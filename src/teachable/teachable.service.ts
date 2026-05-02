import { Injectable, NotFoundException, ForbiddenException, UnauthorizedException, BadRequestException, InternalServerErrorException } from '@nestjs/common';
import { InjectModel } from '@nestjs/mongoose';
import { ConfigService } from '@nestjs/config';
import { Model, Types } from 'mongoose';
import { randomBytes } from 'crypto';
import * as tf from '@tensorflow/tfjs';
import * as fs from 'fs';
import * as fsPromises from 'fs/promises';
import * as path from 'path';
import { TeachableProject, TeachableProjectDocument } from './schemas/teachable-project.schema';
import { DatasetListing, DatasetListingDocument } from './schemas/dataset-marketplace.schema';
import { UsersService } from '../users/users.service';

// Directory for dataset sample files
const DATASETS_DIR = path.join(process.cwd(), 'uploads', 'datasets');

@Injectable()
export class TeachableService {
    // ── PCTT On-Chain Pricing Constants (Hedera Testnet) ──
    private static readonly PCTT_COST_ADVANCED_TRAINING = 50;
    private static readonly PCTT_COST_API_DEPLOYMENT = 100;
    private static readonly PLATFORM_COMMISSION_RATE = 0.10; // 10% platform fee

    // ── Model Cache for API Inference ──
    private modelCache: Map<string, tf.LayersModel> = new Map();

    constructor(
        @InjectModel(TeachableProject.name)
        private projectModel: Model<TeachableProjectDocument>,
        @InjectModel(DatasetListing.name)
        private datasetModel: Model<DatasetListingDocument>,
        private readonly usersService: UsersService,
        private readonly configService: ConfigService,
    ) {
        // Ensure uploads directory exists
        if (!fs.existsSync(DATASETS_DIR)) {
            fs.mkdirSync(DATASETS_DIR, { recursive: true });
        }
    }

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

    // ── Advanced Training PCTT On-Chain Deduction ──

    async deductForAdvancedTraining(userId: string): Promise<{ success: boolean; pcttBalance: number; error?: string }> {
        const result = await this.usersService.deductPcttBalanceById(userId, TeachableService.PCTT_COST_ADVANCED_TRAINING);
        if (!result.success) {
            return { success: false, pcttBalance: result.newBalance, error: result.error || `Insufficient PCTT balance: ${TeachableService.PCTT_COST_ADVANCED_TRAINING} PCTT required` };
        }
        return { success: true, pcttBalance: result.newBalance };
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
        // ── Backend PCTT on-chain deduction ──
        const deductResult = await this.usersService.deductPcttBalanceById(userId, TeachableService.PCTT_COST_API_DEPLOYMENT);
        if (!deductResult.success) {
            throw new BadRequestException(deductResult.error || `Insufficient PCTT balance: ${TeachableService.PCTT_COST_API_DEPLOYMENT} PCTT required for deployment`);
        }

        try {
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
                pcttBalance: deductResult.newBalance,
            };
        } catch (error: any) {
            // Refund PCTT on deployment failure
            try { await this.usersService.refundPcttBalanceById(userId, TeachableService.PCTT_COST_API_DEPLOYMENT); } catch (_) {}
            throw new InternalServerErrorException(`Deployment failed: ${error.message}`);
        }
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
                // ═══ Server-Side KNN Inference ═══
                const knnData = JSON.parse(project.deployedModelTopology);
                const { dataset, shape, k = 3 } = knnData;
                
                // Calculate Euclidean distances to all training samples
                const distances: Array<{ className: string; distance: number }> = [];
                
                for (const [className, samples] of Object.entries(dataset)) {
                    for (const sample of samples as number[][]) {
                        // Euclidean distance
                        let dist = 0;
                        for (let i = 0; i < inputData.length; i++) {
                            dist += Math.pow(inputData[i] - sample[i], 2);
                        }
                        distances.push({ className, distance: Math.sqrt(dist) });
                    }
                }
                
                // Sort by distance and get top k
                distances.sort((a, b) => a.distance - b.distance);
                const kNearest = distances.slice(0, k);
                
                // Count votes (weighted by inverse distance)
                const votes: Record<string, number> = {};
                kNearest.forEach(({ className, distance }) => {
                    const weight = 1 / (distance + 0.001); // Add small value to avoid division by zero
                    votes[className] = (votes[className] || 0) + weight;
                });
                
                // Normalize to probabilities
                const totalWeight = Object.values(votes).reduce((a, b) => a + b, 0);
                for (const className of Object.keys(votes)) {
                    predictions[className] = votes[className] / totalWeight;
                }
                
                // Add classes with 0 probability if missing
                const classesWithData = project.deployedClassLabels || [];
                classesWithData.forEach((lbl) => {
                    if (!(lbl.name in predictions)) {
                        predictions[lbl.name] = 0;
                    }
                });
            } else if (project.deployedModelTopology && project.deployedModelWeightData) {
                // Transfer Learning Sequential Model
                // Check cache first to avoid expensive model reloading
                let model = this.modelCache.get(project.id);
                
                if (!model) {
                    // Load model from memory (expensive - only do once per project)
                    const topology = JSON.parse(project.deployedModelTopology);
                    const weightSpecs = JSON.parse(project.deployedModelWeightSpecs);
                    const b = Buffer.from(project.deployedModelWeightData, 'base64');
                    const arrayBuffer = b.buffer.slice(b.byteOffset, b.byteOffset + b.byteLength);

                    const ioHandler = tf.io.fromMemory(topology, weightSpecs, arrayBuffer);
                    model = await tf.loadLayersModel(ioHandler);
                    
                    // Cache for future requests
                    this.modelCache.set(project.id, model);
                    console.log(`[TeachableService] Model cached for project ${project.id}`);
                }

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

                // Cleanup tensors only (model stays cached)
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
        const projects = await this.projectModel
            .find({ userId: new Types.ObjectId(userId), isDeployed: true })
            .sort({ updatedAt: -1 })
            .select('_id name modality apiKey deployedClassLabels apiCallCount isDeployed createdAt updatedAt')
            .lean() as any[];

        // Build endpoint URL from config
        const apiBaseUrl = this.configService.get<string>('API_BASE_URL') || 'http://localhost:3001';

        return projects.map(p => ({
            _id: p._id.toString(),
            projectId: p._id.toString(),
            projectName: p.name,
            modality: p.modality,
            apiKey: p.apiKey,
            endpointUrl: `${apiBaseUrl}/teachable/api/predict`,
            deployedClassLabels: p.deployedClassLabels,
            apiCallCount: p.apiCallCount || 0,
            isDeployed: p.isDeployed,
            createdAt: p.createdAt,
            updatedAt: p.updatedAt,
        }));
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

    // ════════════════════════════════════════════════════════════════════════
    // Dataset Marketplace
    // ════════════════════════════════════════════════════════════════════════

    private readonly PLATFORM_COMMISSION_RATE = 0.10; // 10%

    async publishDataset(userId: string, publisherName: string, data: {
        name: string;
        description: string;
        modality: string;
        category: string;
        tags?: string[];
        price: number;
        classes: Array<{
            name: string;
            sampleCount: number;
            samples: string[];
            previewThumbnails?: string[];
        }>;
    }) {
        // Build preview data (store in MongoDB) and full sample data (store on disk)
        const totalSamples = data.classes.reduce((sum, c) => sum + c.sampleCount, 0);
        if (totalSamples === 0) {
            throw new BadRequestException('Dataset must have at least one sample.');
        }

        // Generate file ID for disk storage
        const fileId = `${userId}_${Date.now()}_${randomBytes(8).toString('hex')}`;
        const sampleFilePath = path.join(DATASETS_DIR, `${fileId}.json`);

        // Prepare preview classes (small thumbnails stored in Mongo)
        const previewClasses = data.classes.map(c => ({
            name: c.name,
            sampleCount: c.sampleCount,
            // Take first 4 samples as preview thumbnails
            previewThumbnails: (c.previewThumbnails || c.samples).slice(0, 4),
        }));

        // Full sample data → write to disk as JSON
        const fullSampleData = data.classes.map(c => ({
            name: c.name,
            samples: c.samples,
        }));
        fs.writeFileSync(sampleFilePath, JSON.stringify(fullSampleData));

        // Get cover image from first class's first sample
        const coverImage = previewClasses[0]?.previewThumbnails?.[0] || null;

        const dataset = new this.datasetModel({
            publisherId: new Types.ObjectId(userId),
            publisherName,
            name: data.name,
            description: data.description,
            modality: data.modality,
            category: data.category.toLowerCase(),
            tags: (data.tags || []).map(t => t.toLowerCase().trim()),
            price: data.price,
            classes: previewClasses,
            totalSamples,
            sampleDataPath: sampleFilePath,
            coverImage,
            downloads: 0,
            rating: 0,
            ratingCount: 0,
            ratings: [],
            isCurated: false,
            isPublished: true,
            purchasedBy: [],
        });

        const saved = await dataset.save();
        return {
            _id: saved._id.toString(),
            name: saved.name,
            message: 'Dataset published to marketplace!',
        };
    }

    async browseDatasets(query: {
        search?: string;
        modality?: string;
        category?: string;
        sort?: string;
        page?: number;
        limit?: number;
    }) {
        const page = query.page || 1;
        const limit = Math.min(query.limit || 20, 50);
        const skip = (page - 1) * limit;

        // Build filter
        const filter: any = { isPublished: true };

        if (query.search) {
            filter.$text = { $search: query.search };
        }
        if (query.modality) {
            filter.modality = query.modality;
        }
        if (query.category) {
            filter.category = query.category.toLowerCase();
        }

        // Build sort
        let sortObj: any = { downloads: -1 }; // default: popular
        if (query.sort === 'newest') sortObj = { createdAt: -1 };
        else if (query.sort === 'price_asc') sortObj = { price: 1 };
        else if (query.sort === 'price_desc') sortObj = { price: -1 };
        else if (query.sort === 'rating') sortObj = { rating: -1 };

        const [datasets, total] = await Promise.all([
            this.datasetModel
                .find(filter)
                .sort(sortObj)
                .skip(skip)
                .limit(limit)
                .select('-sampleDataPath -ratings -purchasedBy')
                .lean(),
            this.datasetModel.countDocuments(filter),
        ]);

        return {
            datasets,
            total,
            page,
            pages: Math.ceil(total / limit),
        };
    }

    async getDatasetById(datasetId: string) {
        const dataset = await this.datasetModel
            .findById(datasetId)
            .select('-sampleDataPath -purchasedBy')
            .lean();
        if (!dataset) throw new NotFoundException('Dataset not found');
        return dataset;
    }

    async useDataset(userId: string, datasetId: string) {
        const dataset = await this.datasetModel.findById(datasetId);
        if (!dataset) throw new NotFoundException('Dataset not found');

        const userObjId = new Types.ObjectId(userId);

        // Check if user is the publisher (free access to own datasets)
        const isOwner = dataset.publisherId.toString() === userId;

        // For paid datasets, check if already purchased or handle payment
        if (dataset.price > 0 && !isOwner) {
            const alreadyPurchased = dataset.purchasedBy.some(
                id => id.toString() === userId,
            );
            if (!alreadyPurchased) {
                // Return payment required — frontend handles PCTT deduction
                return {
                    requiresPayment: true,
                    price: dataset.price,
                    datasetId: dataset._id.toString(),
                    name: dataset.name,
                };
            }
        }

        // Read full sample data from disk (async to prevent event loop blocking)
        if (!dataset.sampleDataPath) {
            throw new InternalServerErrorException('Dataset sample data path not set.');
        }

        let rawData: string;
        try {
            rawData = await fsPromises.readFile(dataset.sampleDataPath, 'utf-8');
        } catch (err: any) {
            throw new InternalServerErrorException('Dataset sample data not found on server.');
        }
        
        // Stream parse for large JSON files to avoid blocking
        const sampleData = JSON.parse(rawData);

        // Increment download count
        dataset.downloads = (dataset.downloads || 0) + 1;
        await dataset.save();

        return {
            requiresPayment: false,
            datasetId: dataset._id.toString(),
            name: dataset.name,
            modality: dataset.modality,
            classes: sampleData, // [{name, samples: string[]}]
        };
    }

    async confirmDatasetPurchase(userId: string, datasetId: string) {
        const dataset = await this.datasetModel.findById(datasetId);
        if (!dataset) throw new NotFoundException('Dataset not found');
        if (dataset.price === 0) throw new BadRequestException('This is a free dataset.');

        const userObjId = new Types.ObjectId(userId);
        const alreadyPurchased = dataset.purchasedBy.some(
            id => id.toString() === userId,
        );
        if (alreadyPurchased) {
            throw new BadRequestException('Already purchased.');
        }

        // ── Backend PCTT on-chain deduction ──
        const deductResult = await this.usersService.deductPcttBalanceById(userId, dataset.price);
        if (!deductResult.success) {
            throw new BadRequestException(deductResult.error || `Insufficient PCTT balance: ${dataset.price} PCTT required`);
        }

        // ── Credit the publisher (creator earnings via treasury send) ──
        const creatorEarnings = Math.round(dataset.price * (1 - this.PLATFORM_COMMISSION_RATE));
        try {
            await this.usersService.refundPcttBalanceById(dataset.publisherId.toString(), creatorEarnings);
        } catch (creditErr: any) {
            console.error(`[TeachableService] Failed to credit publisher ${dataset.publisherId}: ${creditErr.message}`);
            // Don't fail the purchase if crediting fails - log for manual reconciliation
        }

        // Record the purchase
        dataset.purchasedBy.push(userObjId);
        dataset.downloads = (dataset.downloads || 0) + 1;
        await dataset.save();

        // Read and return full sample data
        if (!dataset.sampleDataPath || !fs.existsSync(dataset.sampleDataPath)) {
            throw new InternalServerErrorException('Dataset sample data not found on server.');
        }
        const rawData = fs.readFileSync(dataset.sampleDataPath, 'utf-8');
        const sampleData = JSON.parse(rawData);

        return {
            requiresPayment: false,
            datasetId: dataset._id.toString(),
            name: dataset.name,
            modality: dataset.modality,
            classes: sampleData,
            commission: Math.round(dataset.price * this.PLATFORM_COMMISSION_RATE),
            creatorEarnings: Math.round(dataset.price * (1 - this.PLATFORM_COMMISSION_RATE)),
            pcttBalance: deductResult.newBalance,
        };
    }

    async rateDataset(userId: string, datasetId: string, score: number, comment?: string) {
        const dataset = await this.datasetModel.findById(datasetId);
        if (!dataset) throw new NotFoundException('Dataset not found');

        // Check if user already rated
        const existingIdx = dataset.ratings.findIndex(
            r => r.userId.toString() === userId,
        );

        if (existingIdx >= 0) {
            // Update existing rating
            dataset.ratings[existingIdx].score = score;
            dataset.ratings[existingIdx].comment = comment || '';
        } else {
            // Add new rating
            dataset.ratings.push({
                userId: new Types.ObjectId(userId),
                score,
                comment: comment || '',
                createdAt: new Date(),
            });
        }

        // Recalculate average
        dataset.ratingCount = dataset.ratings.length;
        dataset.rating = dataset.ratings.reduce((sum, r) => sum + r.score, 0) / dataset.ratingCount;
        await dataset.save();

        return {
            rating: dataset.rating,
            ratingCount: dataset.ratingCount,
        };
    }

    async getMyDatasets(userId: string) {
        return this.datasetModel
            .find({ publisherId: new Types.ObjectId(userId) })
            .sort({ createdAt: -1 })
            .select('-sampleDataPath -ratings -purchasedBy')
            .lean();
    }

    async updateDataset(userId: string, datasetId: string, data: {
        name?: string;
        description?: string;
        category?: string;
        tags?: string[];
        price?: number;
    }) {
        const dataset = await this.datasetModel.findById(datasetId);
        if (!dataset) throw new NotFoundException('Dataset not found');
        if (dataset.publisherId.toString() !== userId) throw new ForbiddenException('Not your dataset');

        if (data.name !== undefined) dataset.name = data.name;
        if (data.description !== undefined) dataset.description = data.description;
        if (data.category !== undefined) dataset.category = data.category.toLowerCase();
        if (data.tags !== undefined) dataset.tags = data.tags.map(t => t.toLowerCase().trim());
        if (data.price !== undefined) dataset.price = data.price;

        return dataset.save();
    }

    async deleteDataset(userId: string, datasetId: string) {
        const dataset = await this.datasetModel.findById(datasetId);
        if (!dataset) throw new NotFoundException('Dataset not found');
        if (dataset.publisherId.toString() !== userId) throw new ForbiddenException('Not your dataset');

        // Clean up sample file from disk
        if (dataset.sampleDataPath && fs.existsSync(dataset.sampleDataPath)) {
            fs.unlinkSync(dataset.sampleDataPath);
        }

        await dataset.deleteOne();
        return { message: 'Dataset deleted' };
    }
}
