import { ApiProperty, ApiPropertyOptional } from '@nestjs/swagger';
import {
    IsString,
    IsNumber,
    IsOptional,
    IsEnum,
    Min,
    IsDateString,
} from 'class-validator';
import { Type } from 'class-transformer';

export type SupportedCurrency = 'ETH' | 'WETH' | 'HBAR' | 'MATIC' | 'SOL' | 'BNB';
export type SupportedChain = 'ethereum' | 'hedera' | 'polygon' | 'solana' | 'binance';

const CURRENCIES: SupportedCurrency[] = ['ETH', 'WETH', 'HBAR', 'MATIC', 'SOL', 'BNB'];
const CHAINS: SupportedChain[] = ['ethereum', 'hedera', 'polygon', 'solana', 'binance'];

// ─── Create Listing ───────────────────────────────────────────────────────────

export class CreateListingDto {
    @ApiPropertyOptional({ description: 'In-platform NFT document ID (if generated with PromptChain)' })
    @IsOptional()
    @IsString()
    nftId?: string;

    @ApiProperty({ description: 'Image URL for display' })
    @IsString()
    imageUrl: string;

    @ApiProperty({ description: 'NFT name / title' })
    @IsString()
    name: string;

    @ApiPropertyOptional()
    @IsOptional()
    @IsString()
    description?: string;

    @ApiProperty({ description: 'Listing price' })
    @IsNumber()
    @Min(0)
    price: number;

    @ApiProperty({ enum: CURRENCIES })
    @IsEnum(CURRENCIES)
    currency: SupportedCurrency;

    @ApiProperty({ enum: CHAINS })
    @IsEnum(CHAINS)
    blockchain: SupportedChain;

    @ApiPropertyOptional()
    @IsOptional()
    @IsString()
    contractAddress?: string;

    @ApiPropertyOptional()
    @IsOptional()
    @IsString()
    tokenId?: string;

    @ApiPropertyOptional()
    @IsOptional()
    @IsString()
    tokenURI?: string;

    @ApiPropertyOptional()
    @IsOptional()
    @IsString()
    sellerAddress?: string;
}

// ─── Create Offer ─────────────────────────────────────────────────────────────

export class CreateOfferDto {
    @ApiProperty()
    @IsString()
    listingId: string;

    @ApiProperty()
    @IsNumber()
    @Min(0)
    amount: number;

    @ApiProperty({ enum: CURRENCIES })
    @IsEnum(CURRENCIES)
    currency: SupportedCurrency;

    @ApiPropertyOptional({ description: 'ISO date string when the offer expires' })
    @IsOptional()
    @IsDateString()
    expiresAt?: string;

    @ApiPropertyOptional()
    @IsOptional()
    @IsString()
    buyerAddress?: string;
}

// ─── Filter Listings ──────────────────────────────────────────────────────────

export class FilterListingsDto {
    @ApiPropertyOptional({ enum: CHAINS })
    @IsOptional()
    @IsEnum(CHAINS)
    blockchain?: SupportedChain;

    @ApiPropertyOptional({ enum: CURRENCIES })
    @IsOptional()
    @IsEnum(CURRENCIES)
    currency?: SupportedCurrency;

    @ApiPropertyOptional({ description: 'Minimum price filter' })
    @IsOptional()
    @Type(() => Number)
    @IsNumber()
    @Min(0)
    minPrice?: number;

    @ApiPropertyOptional({ description: 'Maximum price filter' })
    @IsOptional()
    @Type(() => Number)
    @IsNumber()
    @Min(0)
    maxPrice?: number;

    @ApiPropertyOptional({ enum: ['price_asc', 'price_desc', 'newest', 'oldest'], default: 'newest' })
    @IsOptional()
    @IsString()
    sort?: 'price_asc' | 'price_desc' | 'newest' | 'oldest';

    @ApiPropertyOptional({ default: 1 })
    @IsOptional()
    @Type(() => Number)
    @IsNumber()
    @Min(1)
    page?: number;

    @ApiPropertyOptional({ default: 20 })
    @IsOptional()
    @Type(() => Number)
    @IsNumber()
    @Min(1)
    limit?: number;
}
