import {
  IsString,
  IsEnum,
  IsArray,
  IsNumber,
  IsObject,
  IsBoolean,
  IsOptional,
  ValidateNested,
  Min,
  Max,
  Length,
} from 'class-validator';
import { Type } from 'class-transformer';

/**
 * Class Label DTO
 * Represents a single class label in the model
 */
export class ClassLabelDto {
  @IsNumber()
  index: number;

  @IsString()
  @Length(1, 50)
  id: string;

  @IsString()
  @Length(1, 50)
  name: string;
}

/**
 * Hyperparameters DTO
 * Training configuration parameters
 */
export class HyperparametersDto {
  @IsNumber()
  @Min(1)
  @Max(500)
  epochs: number;

  @IsNumber()
  @Min(0.00001)
  @Max(1)
  learningRate: number;

  @IsNumber()
  @Min(1)
  @Max(256)
  batchSize: number;
}

/**
 * Create Project DTO
 * For saving a new teachable project
 */
export class CreateProjectDto {
  @IsString()
  @Length(1, 100)
  name: string;

  @IsEnum(['image', 'audio', 'pose'])
  modality: string;

  @IsArray()
  @ValidateNested({ each: true })
  @Type(() => ClassInfoDto)
  classes: ClassInfoDto[];

  @IsString()
  @IsOptional()
  modelWeights?: string;

  @IsObject()
  @ValidateNested()
  @Type(() => HyperparametersDto)
  hyperparameters: HyperparametersDto;
}

/**
 * Class Info DTO
 * Information about a single class
 */
export class ClassInfoDto {
  @IsString()
  @Length(1, 50)
  id: string;

  @IsString()
  @Length(1, 50)
  name: string;

  @IsNumber()
  @Min(0)
  sampleCount: number;
}

/**
 * Update Project DTO
 * For updating an existing project
 */
export class UpdateProjectDto {
  @IsString()
  @Length(1, 100)
  @IsOptional()
  name?: string;

  @IsArray()
  @ValidateNested({ each: true })
  @Type(() => ClassInfoDto)
  @IsOptional()
  classes?: ClassInfoDto[];

  @IsString()
  @IsOptional()
  modelWeights?: string;

  @IsObject()
  @ValidateNested()
  @Type(() => HyperparametersDto)
  @IsOptional()
  hyperparameters?: HyperparametersDto;
}

/**
 * Deploy API DTO
 * For deploying a model as an API
 */
export class DeployApiDto {
  @IsString()
  @Length(1, 100)
  name: string;

  @IsEnum(['image', 'audio', 'pose'])
  modality: string;

  @IsString()
  modelTopology: string;

  @IsString()
  modelWeightSpecs: string;

  @IsString()
  @IsOptional()
  modelWeightData?: string;

  @IsArray()
  @ValidateNested({ each: true })
  @Type(() => ClassLabelDto)
  classLabels: ClassLabelDto[];

  @IsArray()
  @ValidateNested({ each: true })
  @Type(() => ClassInfoDto)
  classes: ClassInfoDto[];

  @IsObject()
  @ValidateNested()
  @Type(() => HyperparametersDto)
  hyperparameters: HyperparametersDto;
}

/**
 * API Prediction Input DTO
 * For making predictions via API
 */
export class PredictInputDto {
  @IsArray()
  @IsNumber({}, { each: true })
  input: number[];
}

/**
 * API Key Response DTO
 */
export class ApiKeyResponseDto {
  @IsString()
  apiKey: string;

  @IsString()
  projectId: string;

  @IsString()
  endpoint: string;

  @IsArray()
  @ValidateNested({ each: true })
  @Type(() => ClassLabelDto)
  classLabels: ClassLabelDto[];
}

/**
 * Project Response DTO
 */
export class ProjectResponseDto {
  @IsString()
  _id: string;

  @IsString()
  name: string;

  @IsEnum(['image', 'audio', 'pose'])
  modality: string;

  @IsArray()
  classes: ClassInfoDto[];

  @IsString()
  @IsOptional()
  shareToken?: string;

  @IsBoolean()
  isPublic: boolean;

  @IsString()
  createdAt: string;

  @IsString()
  updatedAt: string;
}

/**
 * Share Link Response DTO
 */
export class ShareLinkResponseDto {
  @IsString()
  shareToken: string;
}

/**
 * API Info Response DTO
 */
export class ApiInfoResponseDto {
  @IsString()
  name: string;

  @IsEnum(['image', 'audio', 'pose'])
  modality: string;

  @IsArray()
  @ValidateNested({ each: true })
  @Type(() => ClassLabelDto)
  deployedClassLabels: ClassLabelDto[];

  @IsNumber()
  apiCallCount: number;

  @IsString()
  createdAt: string;
}

/**
 * Prediction Response DTO
 */
export class PredictionResponseDto {
  @IsString()
  modelName: string;

  @IsEnum(['image', 'audio', 'pose'])
  modality: string;

  @IsObject()
  predictions: Record<string, number>;
}
