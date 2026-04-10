import {
    Controller,
    Post,
    Get,
    Delete,
    Body,
    Param,
    UseGuards,
    UseInterceptors,
    UploadedFile,
    Req,
    BadRequestException
} from '@nestjs/common';
import { FileInterceptor } from '@nestjs/platform-express';
import { diskStorage } from 'multer';
import { JwtAuthGuard } from '../../auth/guards/jwt-auth.guard';
import { KnowledgeBaseService } from '../services/knowledge-base.service';
import * as path from 'path';
import * as crypto from 'crypto';
import * as fs from 'fs';
import { ApiBearerAuth } from '@nestjs/swagger';

// Assurez-vous que le répertoire existe
const uploadDir = './uploads/knowledge-bases';
if (!fs.existsSync(uploadDir)) {
    fs.mkdirSync(uploadDir, { recursive: true });
}

@Controller('rag')
@ApiBearerAuth('JWT')
@UseGuards(JwtAuthGuard)
export class RAGController {

    constructor(
        private kbService: KnowledgeBaseService
    ) { }

    /**
     * Create knowledge base
     */
    @Post('knowledge-bases')
    async createKnowledgeBase(
        @Body() body: {
            workflowId: string;
            name: string;
            description?: string;
        },
        @Req() req: any
    ) {
        const kb = await this.kbService.createKnowledgeBase(
            req.user.userId,
            body.workflowId,
            body.name,
            body.description
        );

        return {
            success: true,
            knowledgeBase: kb
        };
    }

    /**
     * Upload file to knowledge base
     */
    @Post('knowledge-bases/:kbId/files')
    @UseInterceptors(FileInterceptor('file', {
        storage: diskStorage({
            destination: uploadDir,
            filename: (req, file, cb) => {
                const uniqueName = `${crypto.randomUUID()}${path.extname(file.originalname)}`;
                cb(null, uniqueName);
            }
        }),
        limits: {
            fileSize: 10 * 1024 * 1024 // 10MB max
        },
        fileFilter: (req, file, cb) => {
            const allowedMimes = [
                'application/pdf',
                'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
                'application/msword',
                'text/plain',
                'text/markdown'
            ];

            if (allowedMimes.includes(file.mimetype)) {
                cb(null, true);
            } else {
                cb(new BadRequestException('File type not supported'), false);
            }
        }
    }))
    async uploadFile(
        @Param('kbId') kbId: string,
        @UploadedFile() file: Express.Multer.File
    ) {
        await this.kbService.uploadFile(kbId, file);

        return {
            success: true,
            message: 'File uploaded and processed successfully'
        };
    }

    /**
     * Get knowledge base by workflow ID
     */
    @Get('knowledge-bases/workflow/:workflowId')
    async getByWorkflow(
        @Param('workflowId') workflowId: string,
        @Req() req: any
    ) {
        const kb = await this.kbService.getByWorkflowId(workflowId);

        return {
            success: true,
            knowledgeBase: kb
        };
    }

    /**
     * Delete file
     */
    @Delete('knowledge-bases/:kbId/files/:fileId')
    async deleteFile(
        @Param('kbId') kbId: string,
        @Param('fileId') fileId: string
    ) {
        await this.kbService.deleteFile(kbId, fileId);

        return {
            success: true,
            message: 'File deleted successfully'
        };
    }

    /**
     * Delete knowledge base
     */
    @Delete('knowledge-bases/:kbId')
    async deleteKnowledgeBase(
        @Param('kbId') kbId: string
    ) {
        await this.kbService.deleteKnowledgeBase(kbId);

        return {
            success: true,
            message: 'Knowledge base deleted successfully'
        };
    }
}
