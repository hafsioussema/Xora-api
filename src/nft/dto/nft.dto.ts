import { IsString, IsNumber, IsArray, IsOptional, IsBoolean, Min, Max } from 'class-validator';

export class GenerateNFTDto {
  @IsString()
  prompt: string;

  @IsString()
  modelId: string;

  @IsNumber()
  @Min(1)
  @Max(10000)
  supply: number;

  @IsArray()
  @IsString({ each: true })
  styles: string[];

  @IsOptional()
  @IsNumber()
  @Min(1)
  @Max(50)
  steps?: number;

  @IsOptional()
  @IsBoolean()
  singleImage?: boolean;

  @IsOptional()
  @IsString()
  provider?: string;

  @IsOptional()
  @IsString()
  apiKey?: string;

  @IsOptional()
  @IsString()
  referenceImage?: string;
}

export class NFTResponseDto {
  id: string;
  prompt: string;
  modelId: string;
  supply: number;
  styles: string[];
  imageUrl: string;
  userId: string;
  isDeployed: boolean;
  transactionHash?: string;
  contractAddress?: string;
  tokenId?: string;
  ipfsImageUrl?: string;
  tokenURI?: string;
  hederaTokenId?: string;
  hederaSerialNumber?: number;
  metadata?: any;
  creditsUsed: number;
  createdAt: string;
  updatedAt: string;
}

export class NFTGenerationResponseDto {
  success: boolean;
  nfts: NFTResponseDto[];
  creditsUsed: number;
  remainingCredits: number;
}

export class UpdateNFTMetadataDto {
  @IsOptional()
  @IsString()
  name?: string;

  @IsOptional()
  @IsString()
  description?: string;

  @IsOptional()
  @IsArray()
  attributes?: Array<{ trait_type: string; value: string }>;
}

export class UpdateNFTSolanaMintDto {
  @IsString()
  txHash: string;
}
