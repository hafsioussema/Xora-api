import {
    Controller,
    Get, Post, Patch,
    Param, Query, Body,
    UseGuards, Request,
    HttpCode, HttpStatus,
    HttpException
} from '@nestjs/common';
import { ApiTags, ApiOperation, ApiResponse, ApiBearerAuth, ApiQuery, ApiBody } from '@nestjs/swagger';
import { JwtAuthGuard } from '../auth/guards/jwt-auth.guard';
import { MarketplaceService } from './marketplace.service';
import { CreateListingDto, CreateOfferDto, FilterListingsDto } from './dto/marketplace.dto';

// --- Note: Using viem/ethers on frontend for big math, but safe text manipulation on backend
// to convert 0.001 ETH -> "1000000000000000" WEI (18 decimals)
function toWeiString(amount: number): string {
    const str = amount.toFixed(18);
    const [whole, fraction = ''] = str.split('.');
    const paddedFrac = fraction.padEnd(18, '0').slice(0, 18);
    return (BigInt(whole + paddedFrac)).toString();
}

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

    // ══════════════════════════ REAL OPENSEA OFFERS ════════════════════════

    @Post('opensea/build-offer')
    @UseGuards(JwtAuthGuard)
    @ApiBearerAuth('JWT')
    @ApiOperation({ summary: 'Build an OpenSea Seaport offer payload for signing' })
    async buildOpenSeaOffer(
        @Request() req: any,
        @Body() body: {
            contractAddress: string;
            tokenId: string;
            offerer: string; // The user's wallet address
            priceEth: number; // e.g. 0.01
        }
    ) {
        const { contractAddress, tokenId, offerer, priceEth } = body;
        if (!offerer || !priceEth) throw new HttpException('Missing offerer or price', 400);

        const weiAmount = toWeiString(priceEth);
        const apiKey = this.marketplaceService['configService'].get<string>('OPENSEA_API_KEY');
        if (!apiKey) throw new HttpException('OpenSea API Key not configured', 500);

        try {
            // Build the payload per OpenSea docs
            const res = await fetch('https://api.opensea.io/api/v2/offers/build', {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    'x-api-key': apiKey,
                },
                body: JSON.stringify({
                    offerer: offerer.toLowerCase(),
                    quantity: 1,
                    criteria: {
                        collection: {
                            token: contractAddress.toLowerCase(),
                            identifiers: [tokenId]
                        }
                    },
                    // Using WETH on Ethereum Mainnet
                    protocol_address: "0x0000000000000000000000000000000000000000" // Leave blank or 0x0... OpenSea fills the specific Seaport version conduit automatically on /build
                })
            });

            const data = await res.json();
            if (!res.ok) {
                throw new HttpException(data.errors?.[0] || 'OpenSea Error', res.status);
            }
            return data;
        } catch (e: any) {
            throw new HttpException(e.message, 500);
        }
    }

    @Post('opensea/post-offer')
    @UseGuards(JwtAuthGuard)
    @ApiBearerAuth('JWT')
    @ApiOperation({ summary: 'Submit a signed EIP-712 OpenSea offer' })
    async postOpenSeaOffer(
        @Request() req: any,
        @Body() body: {
            parameters: any;
            signature: string;
        }
    ) {
        const { parameters, signature } = body;
        if (!parameters || !signature) throw new HttpException('Missing parameters or signature', 400);

        const apiKey = this.marketplaceService['configService'].get<string>('OPENSEA_API_KEY');
        if (!apiKey) throw new HttpException('OpenSea API Key not configured', 500);

        try {
            const res = await fetch('https://api.opensea.io/api/v2/offers', {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    'x-api-key': apiKey,
                },
                body: JSON.stringify({
                    parameters,
                    signature,
                    protocol_address: parameters.zone // ensure protocol matches the build payload
                })
            });

            const data = await res.json();
            if (!res.ok) {
                console.error('OpenSea post error:', data);
                throw new HttpException(data.errors?.[0] || 'OpenSea Error', res.status);
            }

            // Also save a record to our database for the 'My Offers' tab history
            // Even though it's an external offer, users like to see it locally
            await this.marketplaceService.createOffer(req.user.userId, {
                listingId: `opensea-${parameters.offer[0].token}-${parameters.offer[0].identifierOrCriteria}`,
                amount: parseFloat(parameters.consideration[0].startAmount) / 1e18,
                currency: 'WETH'
            });

            return data;
        } catch (e: any) {
            throw new HttpException(e.message, 500);
        }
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
