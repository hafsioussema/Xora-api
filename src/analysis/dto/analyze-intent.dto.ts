import { IsNotEmpty, IsString } from 'class-validator';
import { ApiProperty } from '@nestjs/swagger';

export class AnalyzeIntentDto {
    @ApiProperty({
        description: 'Natural language description of the desired smart contract',
        example: 'Create a voting token for my DAO with a supply of 1 million',
    })
    @IsString()
    @IsNotEmpty()
    prompt: string;
}
