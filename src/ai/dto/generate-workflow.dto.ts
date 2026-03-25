import { IsString, IsNotEmpty, IsOptional, IsArray, IsNumber, Min, Max } from 'class-validator';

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
