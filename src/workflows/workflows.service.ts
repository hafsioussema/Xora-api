import { Injectable, Logger, HttpException, HttpStatus } from '@nestjs/common';
import { InjectModel } from '@nestjs/mongoose';
import { Model } from 'mongoose';
import { Workflow, WorkflowDocument } from './schemas/workflow.schema';
import { User, UserDocument } from '../users/schemas/user.schema';
import { CreateWorkflowDto } from './dto/create-workflow.dto';
import { TelegramAdapter } from './adapters/platforms/telegram.adapter';
import { N8nService } from './services/n8n.service';
import { GoogleOAuthService } from './services/google-oauth.service';

@Injectable()
export class WorkflowsService {
    private readonly logger = new Logger(WorkflowsService.name);

    constructor(
        @InjectModel(Workflow.name) private workflowModel: Model<WorkflowDocument>,
        @InjectModel(User.name) private userModel: Model<UserDocument>,
        private telegramAdapter: TelegramAdapter,
        private n8nService: N8nService,
        private googleOAuthService: GoogleOAuthService,
    ) { }

    async create(createWorkflowDto: CreateWorkflowDto, userId: string): Promise<Workflow> {
        this.logger.log('Creating new workflow', { userId });

        // Fetch user to check for Google credentials
        const user = await this.userModel.findById(userId);
        const googleSheetsCredId = user?.googleTokens?.n8nCredentialId;

        if (googleSheetsCredId) {
            this.logger.log(`Using Google Sheets credential ${googleSheetsCredId} for user ${userId}`);
        }

        // Automatic Google Sheet Creation if needed
        let metadata = { ...createWorkflowDto.metadata };
        let googleSheetId = metadata.googleSheetId || metadata.GOOGLE_SHEET_ID;
        let sheetName = metadata.SHEET_NAME || metadata.sheetName || 'Sheet1'; // Default to Sheet1 if not provided or created

        if (googleSheetsCredId && !googleSheetId) {
            const templateId = createWorkflowDto.templateId;
            let headers: string[] = [];
            let sheetTitle = `${createWorkflowDto.name} Data`;

            this.logger.log(`Checking automated sheet creation for template: ${templateId}`);

            if (templateId === 'telegram-faq') {
                headers = ['Question', 'Answer', 'Timestamp', 'User'];
            } else if (templateId === 'telegram-lead-collector') {
                headers = ['Timestamp', 'Name', 'Email', 'Phone', 'Answer1', 'Answer2', 'Status'];
            } else if (templateId === 'telegram-appointment') {
                // For appointments, ensure calendar ID is set
                metadata.GOOGLE_CALENDAR_ID = metadata.GOOGLE_CALENDAR_ID || metadata.googleCalendarId || 'primary';
                metadata.GOOGLE_CALENDAR_CREDENTIAL_ID = googleSheetsCredId; // n8n uses same cred for calendar
            }

            if (headers.length > 0) {
                try {
                    this.logger.log(`Creating automated Google Sheet for template ${templateId}`);
                    const sheetResult = await this.googleOAuthService.createSpreadsheet(userId, sheetTitle, headers);

                    googleSheetId = sheetResult.spreadsheetId;
                    sheetName = sheetResult.sheetName; // Use the actual sheet name from Google

                    metadata.googleSheetId = googleSheetId;
                    metadata.GOOGLE_SHEET_ID = googleSheetId;
                    metadata.SHEET_NAME = sheetName;
                } catch (error) {
                    this.logger.error(`Automated sheet creation failed: ${error.message}`);
                }
            }
        }

        // Ensure variables are available even if manually provided
        if (metadata.googleSheetId && !metadata.GOOGLE_SHEET_ID) metadata.GOOGLE_SHEET_ID = metadata.googleSheetId;
        // Ensure SHEET_NAME is set in metadata
        if (!metadata.SHEET_NAME) metadata.SHEET_NAME = sheetName;

        // Validate Telegram Token if trigger type is telegram
        if (createWorkflowDto.triggerType === 'telegram') {
            const token = metadata?.telegramBotToken;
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
            const prompt = metadata?.prompt || 'A helpful assistant';
            const telegramToken = metadata?.telegramBotToken || '';

            const result = await this.n8nService.createAndDeploy(
                createWorkflowDto.name,
                prompt,
                telegramToken,
                createWorkflowDto.templateId,
                {
                    ...metadata,
                    googleSheetsCredId,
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
