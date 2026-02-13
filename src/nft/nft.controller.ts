import {
  Controller,
  Post,
  Get,
  Param,
  UseGuards,
  Request,
  Body,
  HttpCode,
  HttpStatus,
  UseInterceptors,
  UploadedFile,
  BadRequestException,
} from '@nestjs/common';
import { FileInterceptor } from '@nestjs/platform-express';
import { ApiTags, ApiOperation, ApiResponse, ApiBearerAuth, ApiConsumes } from '@nestjs/swagger';
import { JwtAuthGuard } from '../auth/guards/jwt-auth.guard';
import { NFTService } from './nft.service';
import { GenerateNFTDto, NFTGenerationResponseDto } from './dto/nft.dto';
import { diskStorage } from 'multer';
import { extname } from 'path';

@ApiTags('NFT')
@Controller('nft')
export class NFTController {
  constructor(private readonly nftService: NFTService) {}

  @Post('generate')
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
    // Handle both authenticated and unauthenticated requests
    const userId = req.user?.userId || await this.nftService.getOrCreateDefaultUser();
    return this.nftService.generateNFT(userId, generateNFTDto);
  }

  @Post('upload')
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

  @Get('user')
  @ApiOperation({ summary: 'Get all NFTs for the authenticated user' })
  @ApiResponse({
    status: 200,
    description: 'List of user NFTs retrieved successfully',
    type: [NFTGenerationResponseDto],
  })
  async getUserNFTs(@Request() req: any): Promise<any[]> {
    // Handle both authenticated and unauthenticated requests
    const userId = req.user?.userId || await this.nftService.getOrCreateDefaultUser();
    return this.nftService.getUserNFTs(userId);
  }

  @Get(':id')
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
  async getNFTById(@Param('id') id: string): Promise<any> {
    return this.nftService.getNFTById(id);
  }
}
