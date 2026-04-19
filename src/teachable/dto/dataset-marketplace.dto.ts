import {
  IsString,
  IsEnum,
  IsArray,
  IsNumber,
  IsOptional,
  ValidateNested,
  Min,
  Max,
  Length,
  ArrayMinSize,
} from 'class-validator';
import { Type, Transform } from 'class-transformer';

// ── Valid Categories ──
export const DATASET_CATEGORIES = [
  'animals', 'objects', 'faces', 'gestures', 'speech',
  'music', 'nature', 'text', 'medical', 'other',
] as const;

export type DatasetCategory = (typeof DATASET_CATEGORIES)[number];

// ── Publish Dataset ──

export class PublishDatasetClassDto {
  @IsString()
  @Length(1, 50)
  name: string;

  @IsNumber()
  @Min(1)
  sampleCount: number;

  @IsArray()
  @IsString({ each: true })
  samples: string[]; // Full data URLs / base64 strings for storage

  @IsArray()
  @IsString({ each: true })
  @IsOptional()
  previewThumbnails?: string[]; // Small thumbnails for preview cards
}

export class PublishDatasetDto {
  @IsString()
  @Length(1, 100)
  name: string;

  @IsString()
  @Length(1, 1000)
  description: string;

  @IsEnum(['image', 'audio', 'pose'])
  modality: string;

  @IsString()
  @Length(1, 50)
  category: string;

  @IsArray()
  @IsString({ each: true })
  @IsOptional()
  tags?: string[];

  @IsNumber()
  @Min(0)
  price: number; // 0 = free

  @IsArray()
  @ValidateNested({ each: true })
  @Type(() => PublishDatasetClassDto)
  @ArrayMinSize(1)
  classes: PublishDatasetClassDto[];
}

// ── Browse / Search ──

export class BrowseDatasetsQueryDto {
  @IsString()
  @IsOptional()
  search?: string;

  @IsEnum(['image', 'audio', 'pose'])
  @IsOptional()
  modality?: string;

  @IsString()
  @IsOptional()
  category?: string;

  @IsEnum(['popular', 'newest', 'price_asc', 'price_desc', 'rating'])
  @IsOptional()
  sort?: string;

  @IsNumber()
  @IsOptional()
  @Min(1)
  @Type(() => Number)
  page?: number;

  @IsNumber()
  @IsOptional()
  @Min(1)
  @Max(50)
  @Type(() => Number)
  limit?: number;
}

// ── Rate Dataset ──

export class RateDatasetDto {
  @IsNumber()
  @Min(1)
  @Max(5)
  score: number;

  @IsString()
  @IsOptional()
  @Length(0, 500)
  comment?: string;
}

// ── Update Dataset ──

export class UpdateDatasetDto {
  @IsString()
  @Length(1, 100)
  @IsOptional()
  name?: string;

  @IsString()
  @Length(1, 1000)
  @IsOptional()
  description?: string;

  @IsString()
  @IsOptional()
  category?: string;

  @IsArray()
  @IsString({ each: true })
  @IsOptional()
  tags?: string[];

  @IsNumber()
  @Min(0)
  @IsOptional()
  price?: number;
}
