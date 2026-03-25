import { IsString, IsNotEmpty } from 'class-validator';
import { ApiProperty } from '@nestjs/swagger';

/**
 * DTO for creating an n8n editor session.
 * The workflowId is validated against the user's owned workflows.
 */
export class CreateEditorSessionDto {
  @ApiProperty({
    example: '65c123abc...',
    description: 'MongoDB ID of the workflow to open in the editor',
  })
  @IsString()
  @IsNotEmpty()
  workflowId: string;
}
