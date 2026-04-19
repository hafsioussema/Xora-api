import {
  Controller,
  Post,
  Get,
  Patch,
  Delete,
  Param,
  Query,
  Res,
  UseGuards,
  Request,
  Body,
  HttpCode,
  HttpStatus,
  UseInterceptors,
  UploadedFile,
  BadRequestException,
} from '@nestjs/common';
import { Response } from 'express';
import { ConfigService } from '@nestjs/config';
import { FileInterceptor } from '@nestjs/platform-express';
import { ApiTags, ApiOperation, ApiResponse, ApiBearerAuth, ApiConsumes } from '@nestjs/swagger';
import { JwtAuthGuard } from '../auth/guards/jwt-auth.guard';
import { OptionalJwtAuthGuard } from '../auth/guards/optional-jwt-auth.guard';
import { NFTService } from './nft.service';
import { GenerateNFTDto, NFTGenerationResponseDto } from './dto/nft.dto';
import { diskStorage } from 'multer';
import { extname } from 'path';

@ApiTags('NFT')
@Controller('nft')
export class NFTController {
  constructor(
    private readonly nftService: NFTService,
    private readonly configService: ConfigService,
  ) { }

  @Post('generate')
  @UseGuards(JwtAuthGuard)
  @ApiBearerAuth('JWT')
  @HttpCode(HttpStatus.OK)
  @ApiOperation({ summary: 'Generate NFTs using AI' })
  @ApiResponse({
    status: 200,
    description: 'NFTs generated successfully',
    type: NFTGenerationResponseDto,
  })
  @ApiResponse({
    status: 400,
    description: 'Bad request - insufficient credits or invalid parameters',
  })
  @ApiResponse({
    status: 401,
    description: 'Unauthorized',
  })
  async generateNFT(
    @Request() req: any,
    @Body() generateNFTDto: GenerateNFTDto,
  ): Promise<NFTGenerationResponseDto> {
    // Handle authenticated requests only
    const userId = req.user.userId;
    return this.nftService.generateNFT(userId, generateNFTDto);
  }

  @Post('upload')
  @UseGuards(JwtAuthGuard)
  @ApiBearerAuth('JWT')
  @UseInterceptors(
    FileInterceptor('file', {
      storage: diskStorage({
        destination: './uploads/nfts',
        filename: (req, file, cb) => {
          const randomName = Array(32)
            .fill(null)
            .map(() => Math.round(Math.random() * 16).toString(16))
            .join('');
          cb(null, `${randomName}${extname(file.originalname)}`);
        },
      }),
      fileFilter: (req, file, cb) => {
        const allowedTypes = ['image/jpeg', 'image/png', 'image/gif', 'image/webp'];
        if (!allowedTypes.includes(file.mimetype)) {
          return cb(new Error('Only image files are allowed'), false);
        }
        cb(null, true);
      },
      limits: {
        fileSize: 10 * 1024 * 1024, // 10MB
      },
    }),
  )
  @ApiConsumes('multipart/form-data')
  @ApiOperation({ summary: 'Upload an image for NFT' })
  @ApiResponse({
    status: 200,
    description: 'Image uploaded successfully',
  })
  async uploadImage(
    @Request() req: any,
    @UploadedFile() file: Express.Multer.File,
  ) {
    if (!file) {
      throw new BadRequestException('No file uploaded');
    }

    return {
      success: true,
      filename: file.filename,
      originalname: file.originalname,
      mimetype: file.mimetype,
      size: file.size,
      url: `/uploads/nfts/${file.filename}`,
    };
  }

  @Get('explore')
  @ApiOperation({ summary: 'Get all NFTs for the explore feed' })
  @ApiResponse({
    status: 200,
    description: 'List of all NFTs retrieved successfully',
    type: [NFTGenerationResponseDto],
  })
  async getExploreNFTs(): Promise<any[]> {
    return this.nftService.getAllNFTs();
  }

  @Get('user')
  @UseGuards(OptionalJwtAuthGuard)
  @ApiOperation({ summary: 'Get all NFTs for the authenticated user' })
  @ApiResponse({
    status: 200,
    description: 'List of user NFTs retrieved successfully',
    type: [NFTGenerationResponseDto],
  })
  async getUserNFTs(@Request() req: any): Promise<any[]> {
    const userId = req.user?.userId;
    const defaultUserId = await this.nftService.getOrCreateDefaultUser();

    // Fetch NFTs for both the authenticated user AND the demo user
    // (old NFTs were saved under demo user before auth guard was added)
    const userIds = userId ? [userId, defaultUserId] : [defaultUserId];
    console.log('[getUserNFTs] req.user:', req.user);
    console.log('[getUserNFTs] querying userIds:', userIds);

    const nfts = await this.nftService.getUserNFTsByMultipleIds(userIds);
    console.log('[getUserNFTs] found NFTs count:', nfts.length);
    return nfts;
  }

  @Get('image-proxy')
  @ApiOperation({ summary: 'Proxy external images (for mobile emulator DNS issues)' })
  async proxyImage(
    @Query('url') imageUrl: string,
    @Res() res: Response,
  ): Promise<void> {
    if (!imageUrl) {
      res.status(400).send('Missing url parameter');
      return;
    }
    try {
      const response = await fetch(imageUrl);
      if (!response.ok) {
        res.status(response.status).send('Failed to fetch image');
        return;
      }
      const contentType = response.headers.get('content-type') || 'image/png';
      res.setHeader('Content-Type', contentType);
      res.setHeader('Cache-Control', 'public, max-age=86400'); // cache 24h
      const buffer = Buffer.from(await response.arrayBuffer());
      res.send(buffer);
    } catch (error) {
      console.error('Image proxy error:', error);
      res.status(500).send('Image proxy failed');
    }
  }

  @Get('opensea-collections')
  @ApiOperation({ summary: 'Proxy OpenSea top collections listing (for mobile)' })
  @ApiResponse({ status: 200, description: 'Top collections proxied successfully' })
  async proxyOpenSeaCollections(
    @Query('limit') limit?: string,
  ): Promise<any> {
    const apiKey = this.configService.get<string>('OPENSEA_API_KEY') || '';
    const perPage = limit || '50';
    const url = `https://api.opensea.io/api/v2/collections?chain=ethereum&order_by=one_day_volume&limit=${perPage}`;

    try {
      const headers: Record<string, string> = { 'Accept': 'application/json' };
      if (apiKey) headers['x-api-key'] = apiKey;

      const response = await fetch(url, { headers });
      if (!response.ok) {
        console.error(`OpenSea collections proxy error: ${response.status}`);
        return { collections: [] };
      }
      const data = await response.json();
      const collections = (data.collections || []).map((col: any) => ({
        name: col.name || col.collection,
        slug: col.collection,
        image: col.image_url || '',
        contract: col.contracts?.[0]?.address || '',
      }));
      return { collections };
    } catch (error) {
      console.error('OpenSea collections proxy fetch error:', error);
      return { collections: [] };
    }
  }

  @Get('opensea/:collection')
  @ApiOperation({ summary: 'Proxy OpenSea collection NFTs (for mobile)' })
  @ApiResponse({ status: 200, description: 'OpenSea NFTs proxied successfully' })
  async proxyOpenSea(
    @Param('collection') collection: string,
    @Query('next') next?: string,
    @Query('limit') limit?: string,
  ): Promise<any> {
    const apiKey = this.configService.get<string>('OPENSEA_API_KEY') || '';
    const perPage = limit || '20';
    let url = `https://api.opensea.io/api/v2/collection/${collection}/nfts?limit=${perPage}`;
    if (next) {
      url += `&next=${next}`;
    }

    try {
      const headers: Record<string, string> = { 'Accept': 'application/json' };
      if (apiKey) headers['x-api-key'] = apiKey;

      const response = await fetch(url, { headers });
      if (!response.ok) {
        console.error(`OpenSea proxy error: ${response.status} ${response.statusText}`);
        return { nfts: [], next: null };
      }
      return await response.json();
    } catch (error) {
      console.error('OpenSea proxy fetch error:', error);
      return { nfts: [], next: null };
    }
  }

  @Get('opensea-collection/:slug')
  @ApiOperation({ summary: 'Proxy OpenSea collection info and stats' })
  @ApiResponse({ status: 200, description: 'Collection info proxied successfully' })
  async proxyOpenSeaCollection(
    @Param('slug') slug: string,
  ): Promise<any> {
    const apiKey = this.configService.get<string>('OPENSEA_API_KEY') || '';
    const detailsUrl = `https://api.opensea.io/api/v2/collections/${slug}`;
    const statsUrl = `https://api.opensea.io/api/v2/collections/${slug}/stats`;
    const headers: Record<string, string> = { 'Accept': 'application/json' };
    if (apiKey) headers['x-api-key'] = apiKey;

    try {
      const [detailsRes, statsRes] = await Promise.all([
        fetch(detailsUrl, { headers }),
        fetch(statsUrl, { headers })
      ]);

      const details = detailsRes.ok ? await detailsRes.json() : {};
      const stats = statsRes.ok ? await statsRes.json() : {};

      return {
        name: details.name || slug,
        slug: details.collection || slug,
        image_url: details.image_url || '',
        banner_image_url: details.banner_image_url || '',
        description: details.description || '',
        owner: details.owner || '',
        contract: details.contracts?.[0]?.address || '',
        // Stats
        floor_price: stats.total?.floor_price ?? details.floor_price ?? 0,
        total_volume: stats.total?.volume ?? details.total_volume ?? 0,
        num_owners: stats.total?.num_owners ?? details.num_owners ?? 0,
        total_supply: stats.total?.total_supply ?? details.total_supply ?? 0,
      };
    } catch (error) {
      console.error('OpenSea collection proxy fetch error:', error);
      return { name: slug, image_url: '' };
    }
  }

  @Post(':id/mint')
  @UseGuards(JwtAuthGuard)
  @ApiBearerAuth('JWT')
  @HttpCode(HttpStatus.OK)
  @ApiOperation({ summary: 'Mint an NFT on Hedera' })
  @ApiResponse({ status: 200, description: 'NFT minted successfully on Hedera' })
  @ApiResponse({ status: 400, description: 'Bad request — NFT not found, already minted, or missing IPFS metadata' })
  async mintNFT(
    @Request() req: any,
    @Param('id') id: string,
    @Body() body: { accountId?: string },
  ): Promise<any> {
    const userId = req.user.userId;
    return this.nftService.mintOnHedera(id, userId, body?.accountId);
  }

  @Post(':id/evm-mint')
  @UseGuards(JwtAuthGuard)
  @ApiBearerAuth('JWT')
  @HttpCode(HttpStatus.OK)
  @ApiOperation({ summary: 'Mint an NFT on EVM (Ethereum/Polygon/Base)' })
  @ApiResponse({ status: 200, description: 'NFT minted successfully on EVM' })
  @ApiResponse({ status: 400, description: 'Bad request — NFT not found, already minted, or EVM not configured' })
  async mintOnEvm(
    @Request() req: any,
    @Param('id') id: string,
  ): Promise<any> {
    const userId = req.user.userId;
    return this.nftService.mintOnEVM(id, userId);
  }

  @Post(':id/solana-server-mint')
  @UseGuards(JwtAuthGuard)
  @ApiBearerAuth('JWT')
  @HttpCode(HttpStatus.OK)
  @ApiOperation({ summary: 'Mint an NFT on Solana (server-side)' })
  @ApiResponse({ status: 200, description: 'NFT minted successfully on Solana' })
  @ApiResponse({ status: 400, description: 'Bad request — NFT not found, already minted, or Solana not configured' })
  async mintOnSolanaServer(
    @Request() req: any,
    @Param('id') id: string,
  ): Promise<any> {
    const userId = req.user.userId;
    return this.nftService.mintOnSolanaServer(id, userId);
  }

  @Get(':id/image')
  @ApiOperation({ summary: 'Serve NFT image directly from database' })
  @ApiResponse({ status: 200, description: 'Image served successfully' })
  @ApiResponse({ status: 404, description: 'NFT not found' })
  async serveNFTImage(
    @Param('id') id: string,
    @Res() res: Response,
  ): Promise<void> {
    try {
      const imageData = await this.nftService.getNFTImageData(id);
      if (!imageData) {
        res.status(404).send('NFT image not found');
        return;
      }

      // Set cache headers (images don't change once generated)
      res.setHeader('Cache-Control', 'public, max-age=31536000, immutable');
      res.setHeader('Access-Control-Allow-Origin', '*');

      if (imageData.startsWith('data:')) {
        // Parse base64 data URI
        const match = imageData.match(/^data:(image\/\w+);base64,(.+)$/);
        if (match) {
          res.setHeader('Content-Type', match[1]);
          res.send(Buffer.from(match[2], 'base64'));
          return;
        }
      }
      
      // If it's a URL, redirect to it
      res.redirect(imageData);
    } catch (error) {
      console.error('Serve NFT image error:', error);
      res.status(500).send('Failed to serve image');
    }
  }

  @Get(':id')
  @UseGuards(JwtAuthGuard)
  @ApiBearerAuth('JWT')
  @ApiOperation({ summary: 'Get a specific NFT by ID' })
  @ApiResponse({
    status: 200,
    description: 'NFT retrieved successfully',
    type: NFTGenerationResponseDto,
  })
  @ApiResponse({
    status: 404,
    description: 'NFT not found',
  })
  @ApiResponse({
    status: 401,
    description: 'Unauthorized',
  })
  async getNFTById(@Param('id') id: string): Promise<any> {
    return this.nftService.getNFTById(id);
  }

  @Get('jobs/:jobId')
  @UseGuards(JwtAuthGuard)
  @ApiBearerAuth('JWT')
  @ApiOperation({ summary: 'Get NFT generation job status by job ID' })
  @ApiResponse({ status: 200, description: 'Job status retrieved successfully' })
  @ApiResponse({ status: 404, description: 'Job not found' })
  async getJobStatus(@Param('jobId') jobId: string): Promise<any> {
    return this.nftService.getJobStatus(jobId);
  }

  @Delete(':id')
  @UseGuards(JwtAuthGuard)
  @ApiBearerAuth('JWT')
  @ApiOperation({ summary: 'Delete an NFT' })
  @ApiResponse({ status: 200, description: 'NFT deleted successfully' })
  @ApiResponse({ status: 404, description: 'NFT not found' })
  async deleteNFT(@Param('id') id: string): Promise<{ success: boolean }> {
    return this.nftService.deleteNFT(id);
  }

  @Post(':id/transfer')
  @UseGuards(JwtAuthGuard)
  @ApiBearerAuth('JWT')
  @ApiOperation({ summary: 'Transfer NFT from generator draft to collection' })
  @ApiResponse({ status: 200, description: 'NFT transferred successfully' })
  @ApiResponse({ status: 404, description: 'NFT not found' })
  async transferToCollection(@Param('id') id: string): Promise<{ success: boolean }> {
    return this.nftService.transferToCollection(id);
  }

  @Patch(':id/metadata')
  @UseGuards(JwtAuthGuard)
  @ApiBearerAuth('JWT')
  @HttpCode(HttpStatus.OK)
  @ApiOperation({ summary: 'Update NFT metadata (name, description, attributes)' })
  @ApiResponse({ status: 200, description: 'NFT metadata updated successfully' })
  @ApiResponse({ status: 404, description: 'NFT not found' })
  async updateNFTMetadata(
    @Param('id') id: string,
    @Body() metadata: {
      name?: string;
      description?: string;
      attributes?: Array<{ trait_type: string; value: string }>;
    },
  ): Promise<any> {
    return this.nftService.updateMetadata(id, metadata);
  }
}
