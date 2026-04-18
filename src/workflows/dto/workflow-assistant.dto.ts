import { ApiProperty, ApiPropertyOptional } from '@nestjs/swagger';
import { IsNotEmpty, IsOptional, IsString, MaxLength } from 'class-validator';

export class WorkflowAssistantMessageDto {
  @ApiProperty({
    description: 'User message for workflow assistant',
    example: 'Add retry logic and a Slack alert when HTTP request fails.',
  })
  @IsString()
  @IsNotEmpty()
  @MaxLength(3000)
  message: string;
}

export class WorkflowAssistantApplyDto {
  @ApiPropertyOptional({
    description: 'Optional explicit instruction to apply directly',
    example: 'Apply the latest proposed retry and alert changes.',
  })
  @IsOptional()
  @IsString()
  @MaxLength(3000)
  instruction?: string;
}
