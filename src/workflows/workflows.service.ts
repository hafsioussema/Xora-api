import { Injectable, Logger, HttpException, HttpStatus } from '@nestjs/common';
import { InjectModel } from '@nestjs/mongoose';
import { Model } from 'mongoose';
import { Workflow, WorkflowDocument } from './schemas/workflow.schema';
import { User, UserDocument } from '../users/schemas/user.schema';
import { CreateWorkflowDto } from './dto/create-workflow.dto';
import { TelegramAdapter } from './adapters/platforms/telegram.adapter';
import { N8nService } from './services/n8n.service';

@Injectable()
export class WorkflowsService {
    private readonly logger = new Logger(WorkflowsService.name);

    constructor(
        @InjectModel(Workflow.name) private workflowModel: Model<WorkflowDocument>,
        @InjectModel(User.name) private userModel: Model<UserDocument>,
        private telegramAdapter: TelegramAdapter,
        private n8nService: N8nService,
    ) { }

    async create(createWorkflowDto: CreateWorkflowDto, userId: string): Promise<Workflow> {
        this.logger.log('Creating new workflow', { userId });

        // Fetch user to check for Google credentials
        const user = await this.userModel.findById(userId);
        const googleSheetsCredId = user?.googleTokens?.n8nCredentialId;

        if (googleSheetsCredId) {
            this.logger.log(`Using Google Sheets credential ${googleSheetsCredId} for user ${userId}`);
        }

        // Validate Telegram Token if trigger type is telegram
        if (createWorkflowDto.triggerType === 'telegram') {
            const token = createWorkflowDto.metadata?.telegramBotToken;
            if (!token) {
                throw new Error('Telegram Bot Token is required for Telegram workflows');
            }
            // Validate token with Telegram API
            await this.telegramAdapter.getMe(token);
        }

        // Generate and deploy n8n workflow
        let n8nWorkflowId = '';
        let n8nActive = false;

        try {
            const prompt = createWorkflowDto.metadata?.prompt || 'A helpful assistant';
            const telegramToken = createWorkflowDto.metadata?.telegramBotToken || '';

            const result = await this.n8nService.createAndDeploy(
                createWorkflowDto.name,
                prompt,
                telegramToken,
                createWorkflowDto.templateId,
                {
                    ...createWorkflowDto.metadata,
                    googleSheetsCredId, // Pass the saved credential ID
                },
            );

            n8nWorkflowId = result.n8nWorkflowId;
            n8nActive = result.n8nActive;
        } catch (error: any) {
            this.logger.error('Failed to deploy n8n workflow', error?.message);
            throw new HttpException(
                error.response?.data || error.message || 'Unknown n8n error',
                HttpStatus.INTERNAL_SERVER_ERROR,
            );
        }

        const createdWorkflow = new this.workflowModel({
            ...createWorkflowDto,
            userId,
            n8nWorkflowId,
            n8nActive,
        });
        return createdWorkflow.save();
    }

    async findAll(userId: string): Promise<Workflow[]> {
        return this.workflowModel.find({ userId }).exec();
    }

    async findOne(id: string, userId: string): Promise<Workflow> {
        return this.workflowModel.findOne({ _id: id, userId }).exec();
    }
}
