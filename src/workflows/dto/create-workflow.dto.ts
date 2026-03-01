import { IsString, IsNotEmpty, IsEnum, IsBoolean, IsOptional, IsObject } from 'class-validator';
import { ApiProperty } from '@nestjs/swagger';

export class CreateWorkflowDto {
    @ApiProperty({ example: 'Bot Immobilier', description: 'Le nom du workflow' })
    @IsString()
    @IsNotEmpty()
    name: string;

    @ApiProperty({ example: 'Collecte de leads pour appartements', description: 'Description optionnelle', required: false })
    @IsString()
    @IsOptional()
    description?: string;

    @ApiProperty({ enum: ['telegram', 'whatsapp', 'discord', 'manual'], description: 'Type de trigger pour le bot' })
    @IsString()
    @IsEnum(['telegram', 'whatsapp', 'discord', 'manual'])
    triggerType: string;

    @ApiProperty({
        example: 'telegram/lead-collector',
        description: 'ID du template à utiliser',
        required: false,
        default: 'telegram/intelligent-assistant'
    })
    @IsString()
    @IsOptional()
    templateId?: string;

    @ApiProperty({ example: true, description: 'Statut du workflow', default: true, required: false })
    @IsBoolean()
    @IsOptional()
    isActive?: boolean;

    @ApiProperty({
        example: { bot_token: '123456:ABC...', prompt: 'You are a seller...' },
        description: 'Métadonnées spécifiques au template',
        required: false
    })
    @IsObject()
    @IsOptional()
    metadata?: Record<string, any>;
}
