import {
    Controller,
    Get, Post, Patch,
    Param, Query, Body,
    UseGuards, Request,
    HttpCode, HttpStatus,
} from '@nestjs/common';
import { ApiTags, ApiOperation, ApiResponse, ApiBearerAuth, ApiQuery } from '@nestjs/swagger';
import { JwtAuthGuard } from '../auth/guards/jwt-auth.guard';
import { MarketplaceService } from './marketplace.service';
import { CreateListingDto, CreateOfferDto, FilterListingsDto } from './dto/marketplace.dto';

@ApiTags('Marketplace')
@Controller('marketplace')
export class MarketplaceController {
    constructor(private readonly marketplaceService: MarketplaceService) { }

    // ══════════════════════════ LIVE EXTERNAL LISTINGS ══════════════════════════

    @Get('live-listings')
    @ApiOperation({ summary: 'Get real NFT listings from OpenSea, Magic Eden, and Hedera' })
    @ApiQuery({ name: 'chain', required: false, description: 'Filter by chain: ethereum, polygon, solana, hedera' })
    @ApiQuery({ name: 'limit', required: false })
    @ApiQuery({ name: 'page', required: false })
    @ApiResponse({ status: 200, description: 'Live NFT listings from external marketplaces' })
    async getLiveListings(
        @Query('chain') chain?: string,
        @Query('limit') limit?: string,
        @Query('page') page?: string,
    ) {
        return this.marketplaceService.getLiveListings(
            chain,
            limit ? parseInt(limit, 10) : 20,
            page ? parseInt(page, 10) : 1,
        );
    }

    @Get('live-detail')
    @ApiOperation({ summary: 'Get full NFT details from OpenSea or Magic Eden for in-app view' })
    @ApiQuery({ name: 'source', required: true, description: 'opensea | magiceden | hedera' })
    @ApiQuery({ name: 'contract', required: false })
    @ApiQuery({ name: 'tokenId', required: false })
    @ApiQuery({ name: 'chain', required: false })
    @ApiResponse({ status: 200, description: 'Full NFT detail from source marketplace' })
    async getLiveDetail(
        @Query('source') source: string,
        @Query('contract') contract?: string,
        @Query('tokenId') tokenId?: string,
        @Query('chain') chain?: string,
    ) {
        return this.marketplaceService.getLiveDetail(source, contract, tokenId, chain);
    }

    @Get('proxy-image')
    @ApiOperation({ summary: 'Proxy external NFT image to avoid CORS issues' })
    @ApiQuery({ name: 'url', required: true })
    async proxyImage(@Query('url') url: string, @Request() req: any, @Query() _q: any) {
        // We'll handle this inline - return redirect info
        return this.marketplaceService.getProxiedImageUrl(url);
    }

    // ══════════════════════════ LISTINGS ══════════════════════════

    @Post('listings')
    @UseGuards(JwtAuthGuard)
    @ApiBearerAuth('JWT')
    @HttpCode(HttpStatus.CREATED)
    @ApiOperation({ summary: 'Create a new NFT listing for sale' })
    @ApiResponse({ status: 201, description: 'Listing created' })
    async createListing(@Request() req: any, @Body() dto: CreateListingDto) {
        return this.marketplaceService.createListing(req.user.userId, dto);
    }

    @Get('listings')
    @ApiOperation({ summary: 'Browse all active NFT listings (paginated, filterable)' })
    @ApiResponse({ status: 200, description: 'Listings retrieved' })
    async getAllListings(@Query() filter: FilterListingsDto) {
        return this.marketplaceService.getAllListings(filter);
    }

    @Get('my-listings')
    @UseGuards(JwtAuthGuard)
    @ApiBearerAuth('JWT')
    @ApiOperation({ summary: 'Get all listings created by the authenticated user' })
    @ApiResponse({ status: 200, description: 'User listings retrieved' })
    async getMyListings(@Request() req: any) {
        return this.marketplaceService.getMyListings(req.user.userId);
    }

    @Get('my-offers')
    @UseGuards(JwtAuthGuard)
    @ApiBearerAuth('JWT')
    @ApiOperation({ summary: 'Get all offers made by the authenticated user' })
    @ApiResponse({ status: 200, description: 'User offers retrieved' })
    async getMyOffers(@Request() req: any) {
        return this.marketplaceService.getMyOffers(req.user.userId);
    }

    @Get('listings/:id')
    @ApiOperation({ summary: 'Get a specific listing with its open offers' })
    @ApiResponse({ status: 200, description: 'Listing retrieved' })
    @ApiResponse({ status: 404, description: 'Listing not found' })
    async getListingById(@Param('id') id: string) {
        return this.marketplaceService.getListingById(id);
    }

    @Patch('listings/:id/cancel')
    @UseGuards(JwtAuthGuard)
    @ApiBearerAuth('JWT')
    @HttpCode(HttpStatus.OK)
    @ApiOperation({ summary: 'Cancel an active listing (seller only)' })
    @ApiResponse({ status: 200, description: 'Listing cancelled' })
    async cancelListing(@Request() req: any, @Param('id') id: string) {
        return this.marketplaceService.cancelListing(req.user.userId, id);
    }

    // ══════════════════════════ OFFERS ══════════════════════════

    @Post('offers')
    @UseGuards(JwtAuthGuard)
    @ApiBearerAuth('JWT')
    @HttpCode(HttpStatus.CREATED)
    @ApiOperation({ summary: 'Make an offer on an active listing' })
    @ApiResponse({ status: 201, description: 'Offer created' })
    async createOffer(@Request() req: any, @Body() dto: CreateOfferDto) {
        return this.marketplaceService.createOffer(req.user.userId, dto);
    }

    @Patch('offers/:id/accept')
    @UseGuards(JwtAuthGuard)
    @ApiBearerAuth('JWT')
    @HttpCode(HttpStatus.OK)
    @ApiOperation({ summary: 'Accept a pending offer (seller only)' })
    @ApiResponse({ status: 200, description: 'Offer accepted, listing marked as sold' })
    async acceptOffer(@Request() req: any, @Param('id') id: string) {
        return this.marketplaceService.acceptOffer(req.user.userId, id);
    }

    @Patch('offers/:id/reject')
    @UseGuards(JwtAuthGuard)
    @ApiBearerAuth('JWT')
    @HttpCode(HttpStatus.OK)
    @ApiOperation({ summary: 'Reject a pending offer (seller only)' })
    @ApiResponse({ status: 200, description: 'Offer rejected' })
    async rejectOffer(@Request() req: any, @Param('id') id: string) {
        return this.marketplaceService.rejectOffer(req.user.userId, id);
    }
}
