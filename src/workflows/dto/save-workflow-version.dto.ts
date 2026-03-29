import { IsString, IsOptional, IsObject } from 'class-validator';
import { ApiProperty } from '@nestjs/swagger';

export class SaveWorkflowVersionDto {
  @ApiProperty({
    example: 'Added email notification node',
    description: 'Commit message describing what changed',
    required: false
  })
  @IsString()
  @IsOptional()
  message?: string;

  @ApiProperty({
    example: 'major',
    description: 'Version type: major or minor',
    enum: ['major', 'minor'],
    required: false,
    default: 'minor'
  })
  @IsString()
  @IsOptional()
  type?: 'major' | 'minor';

  @ApiProperty({
    example: { nodes: [], connections: {} },
    description: 'Current workflow JSON snapshot'
  })
  @IsObject()
  workflowSnapshot: Record<string, any>;
}
