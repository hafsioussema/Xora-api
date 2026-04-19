import { IsEnum, IsNotEmpty, IsString, ValidateIf } from 'class-validator';
import { AiProvider } from './generate-workflow.dto';

export class ProviderModelsRequestDto {
    @IsEnum(AiProvider)
    provider: AiProvider;

    @ValidateIf((o) => o.provider !== AiProvider.GITHUB)
    @IsString()
    @IsNotEmpty()
    apiKey?: string;
}

export interface ProviderModelItemDto {
    id: string;
    displayName: string;
}

export interface ProviderModelsResponseDto {
    success: boolean;
    provider: AiProvider;
    models: ProviderModelItemDto[];
    defaultModel?: string;
}
