import { IsString, IsNotEmpty, IsEnum, IsBoolean, IsOptional, IsObject } from 'class-validator';

export class CreateWorkflowDto {
    @IsString()
    @IsNotEmpty()
    name: string;

    @IsString()
    @IsOptional()
    description?: string;

    @IsString()
    @IsEnum(['telegram', 'whatsapp', 'manual'])
    triggerType: string;

    /** Optional template ID (e.g. 'telegram/intelligent-assistant'). Defaults to intelligent-assistant if omitted. */
    @IsString()
    @IsOptional()
    templateId?: string;

    @IsBoolean()
    @IsOptional()
    isActive?: boolean;

    @IsObject()
    @IsOptional()
    metadata?: Record<string, any>;
}
