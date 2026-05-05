import {
    IsString,
    IsNotEmpty,
    IsOptional,
    IsArray,
    IsNumber,
    Min,
    Max,
    IsEnum,
    ValidateIf,
} from 'class-validator';
import { Transform } from 'class-transformer';

export enum AiBillingMode {
    PCTT = 'pctt',
    BYOK = 'byok',
}

export enum AiProvider {
    GEMINI = 'gemini',
    OPENAI = 'openai',
    ANTHROPIC = 'anthropic',
    GITHUB = 'github',
}

/**
 * DTO for AI workflow generation request
 */
export class GenerateWorkflowDto {
    /** Natural language description of the desired workflow */
    @IsString()
    @IsNotEmpty()
    prompt: string;

    /** Target platform (telegram, whatsapp, discord, etc.) */
    @IsString()
    @IsOptional()
    platform?: string;

    /** Desired integrations to include */
    @IsArray()
    @IsOptional()
    integrations?: string[];

    /** Category filter for RAG search */
    @IsString()
    @IsOptional()
    category?: string;

    /** Number of similar workflows to use as context (1-10) */
    @IsNumber()
    @IsOptional()
    @Min(1)
    @Max(10)
    topK?: number;

    /** Billing mode: pct (default) or byok */
    @Transform(({ value }) => {
        if (value === undefined || value === null || value === '') return undefined;
        const normalized = String(value).trim().toLowerCase();
        if (normalized === 'pct') return AiBillingMode.PCTT;
        if (normalized === 'pctt') return AiBillingMode.PCTT;
        if (normalized === 'byok') return AiBillingMode.BYOK;
        return value;
    })
    @IsEnum(AiBillingMode)
    @IsOptional()
    billingMode?: AiBillingMode;

    /** BYOK provider (required when billingMode=byok) */
    @ValidateIf((o) => (o.billingMode || AiBillingMode.PCTT) === AiBillingMode.BYOK)
    @IsEnum(AiProvider)
    provider?: AiProvider;

    /** BYOK model id (required when billingMode=byok) */
    @ValidateIf((o) => (o.billingMode || AiBillingMode.PCTT) === AiBillingMode.BYOK)
    @IsString()
    @IsNotEmpty()
    model?: string;

    /** BYOK API key (required when billingMode=byok) */
    @ValidateIf((o) => (o.billingMode || AiBillingMode.PCTT) === AiBillingMode.BYOK && o.provider !== AiProvider.GITHUB)
    @IsString()
    @IsNotEmpty()
    apiKey?: string;
}

/**
 * DTO for the AI generation response
 */
export class GenerateWorkflowResponseDto {
    /** Whether the generation was successful */
    success: boolean;

    /** Generated n8n workflow JSON */
    workflow?: Record<string, any>;

    /** Similar workflows used as context */
    references?: Array<{
        title: string;
        score: number;
        url: string;
        category: string;
    }>;

    /** Explanation of what was generated */
    explanation?: string;

    /** Suggested name for the workflow */
    suggestedName?: string;

    /** Error message if failed */
    error?: string;
}
