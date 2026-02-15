import {
  Controller,
  Post,
  Get,
  Delete,
  Patch,
  Body,
  Param,
  UseGuards,
  Req,
  HttpException,
  HttpStatus,
  Query,
} from '@nestjs/common';
import {
  ApiTags,
  ApiOperation,
  ApiBearerAuth,
  ApiResponse,
  ApiParam,
  ApiQuery,
  ApiBody,
} from '@nestjs/swagger';
import { WalletsService } from './wallets.service';
import { JwtAuthGuard } from '../auth/guards/jwt-auth.guard';
import {
  ConnectWalletDto,
  VerifyWalletDto,
  SetPrimaryWalletDto,
  WalletResponseDto,
  WalletsListResponseDto,
} from './dto/wallet.dto';

/**
 * Wallets Controller
 * Manages multiple blockchain wallets per user
 */
@ApiTags('Wallets')
@Controller('wallets')
@UseGuards(JwtAuthGuard)
@ApiBearerAuth('JWT')
export class WalletsController {
  constructor(private walletsService: WalletsService) { }

  /**
   * GET /wallets
   * Get all wallets for the authenticated user
   */
  @Get()
  @ApiOperation({
    summary: 'Get all user wallets',
    description: 'Returns all blockchain wallets linked to the authenticated user account',
  })
  @ApiResponse({
    status: 200,
    description: 'Wallets retrieved successfully',
    type: WalletsListResponseDto,
  })
  async getUserWallets(@Req() req: any) {
    try {
      const wallets = await this.walletsService.findAllByUserId(req.user.sub);
      const primaryWallet = await this.walletsService.findPrimaryWallet(req.user.sub);

      return {
        wallets: wallets.map((w) => this.walletsService.formatWalletResponse(w)),
        primaryWallet: primaryWallet ? this.walletsService.formatWalletResponse(primaryWallet) : null,
      };
    } catch (error) {
      throw new HttpException(
        error.message || 'Failed to retrieve wallets',
        HttpStatus.INTERNAL_SERVER_ERROR,
      );
    }
  }

  /**
   * POST /wallets/connect
   * Initiate wallet connection (creates unverified wallet)
   */

  @Post()
  @ApiOperation({
    summary: 'Connect a new wallet',
    description: 'Creates a new wallet connection (unverified). User must verify ownership via signature.',
  })
  @ApiBody({ type: ConnectWalletDto })
  @ApiResponse({
    status: 201,
    description: 'Wallet connection initiated. Verification required.',
    type: WalletResponseDto,
  })
  @ApiResponse({
    status: 400,
    description: 'Wallet already linked or invalid',
  })
  async connectWallet(@Body() connectWalletDto: ConnectWalletDto, @Req() req: any) {
    try {
      const wallet = await this.walletsService.createWallet(
        req.user.sub,
        connectWalletDto.address,
        connectWalletDto.chainType,
        connectWalletDto.label,
      );

      return this.walletsService.formatWalletResponse(wallet);
    } catch (error) {
      throw new HttpException(
        error.message || 'Failed to connect wallet',
        HttpStatus.BAD_REQUEST,
      );
    }
  }

  /**
   * POST /wallets/:walletId/nonce
   * Generate nonce for wallet verification
   */
  @Post(':walletId/nonce')
  @ApiOperation({
    summary: 'Generate verification nonce',
    description: 'Generates a nonce for signing to verify wallet ownership',
  })
  @ApiParam({
    name: 'walletId',
    description: 'Wallet ID',
    example: '507f1f77bcf86cd799439011',
  })
  @ApiResponse({
    status: 200,
    description: 'Nonce generated successfully',
    schema: {
      properties: {
        nonce: { type: 'string' },
        address: { type: 'string' },
        chainType: { type: 'string' },
      },
    },
  })
  async generateVerificationNonce(@Param('walletId') walletId: string, @Req() req: any) {
    try {
      const { nonce, wallet } = await this.walletsService.generateNonceForWallet(walletId);

      // Verify wallet belongs to authenticated user
      if (wallet.userId.toString() !== req.user.sub) {
        throw new Error('Wallet does not belong to authenticated user');
      }

      return {
        nonce,
        address: wallet.address,
        chainType: wallet.chainType,
      };
    } catch (error) {
      throw new HttpException(
        error.message || 'Failed to generate nonce',
        HttpStatus.BAD_REQUEST,
      );
    }
  }

  /**
   * POST /wallets/:walletId/verify
   * Verify wallet ownership via signature
   */
  @Post(':walletId/verify')
  @ApiOperation({
    summary: 'Verify wallet ownership',
    description: 'Verifies wallet ownership by validating the signed message',
  })
  @ApiParam({
    name: 'walletId',
    description: 'Wallet ID',
  })
  @ApiBody({ type: VerifyWalletDto })
  @ApiResponse({
    status: 200,
    description: 'Wallet verified successfully',
    type: WalletResponseDto,
  })
  async verifyWallet(
    @Param('walletId') walletId: string,
    @Body() verifyWalletDto: VerifyWalletDto,
    @Req() req: any,
  ) {
    try {
      const wallet = await this.walletsService.verifyWalletSignature(
        walletId,
        verifyWalletDto.message,
        verifyWalletDto.signature,
      );

      // Verify wallet belongs to authenticated user
      if (wallet.userId.toString() !== req.user.sub) {
        throw new Error('Wallet does not belong to authenticated user');
      }

      return this.walletsService.formatWalletResponse(wallet);
    } catch (error) {
      throw new HttpException(
        error.message || 'Wallet verification failed',
        HttpStatus.BAD_REQUEST,
      );
    }
  }

  /**
   * PATCH /wallets/:walletId/set-primary
   * Set a wallet as primary
   */
  @Patch(':walletId/set-primary')
  @ApiOperation({
    summary: 'Set primary wallet',
    description: 'Sets the specified wallet as the primary wallet for trading and transactions',
  })
  @ApiParam({
    name: 'walletId',
    description: 'Wallet ID to set as primary',
  })
  @ApiResponse({
    status: 200,
    description: 'Primary wallet updated successfully',
    type: WalletResponseDto,
  })
  async setPrimaryWallet(@Param('walletId') walletId: string, @Req() req: any) {
    try {
      const wallet = await this.walletsService.setPrimaryWallet(req.user.sub, walletId);
      return this.walletsService.formatWalletResponse(wallet);
    } catch (error) {
      throw new HttpException(
        error.message || 'Failed to set primary wallet',
        HttpStatus.BAD_REQUEST,
      );
    }
  }

  /**
   * PATCH /wallets/:walletId/label
   * Update wallet label
   */
  @Patch(':walletId/label')
  @ApiOperation({
    summary: 'Update wallet label',
    description: 'Updates the user-defined label for a wallet',
  })
  @ApiParam({
    name: 'walletId',
    description: 'Wallet ID',
  })
  @ApiBody({
    schema: {
      properties: {
        label: { type: 'string', example: 'My Trading Wallet' },
      },
    },
  })
  @ApiResponse({
    status: 200,
    description: 'Wallet label updated successfully',
    type: WalletResponseDto,
  })
  async updateWalletLabel(
    @Param('walletId') walletId: string,
    @Body('label') label: string,
    @Req() req: any,
  ) {
    try {
      const wallet = await this.walletsService.updateWalletLabel(req.user.sub, walletId, label);
      return this.walletsService.formatWalletResponse(wallet);
    } catch (error) {
      throw new HttpException(
        error.message || 'Failed to update wallet label',
        HttpStatus.BAD_REQUEST,
      );
    }
  }

  /**
   * DELETE /wallets/:walletId
   * Remove a wallet
   */
  @Delete(':walletId')
  @ApiOperation({
    summary: 'Disconnect wallet',
    description: 'Removes a wallet from the user account. Cannot remove primary wallet unless it is the only one.',
  })
  @ApiParam({
    name: 'walletId',
    description: 'Wallet ID to remove',
  })
  @ApiResponse({
    status: 200,
    description: 'Wallet disconnected successfully',
    schema: {
      properties: {
        success: { type: 'boolean' },
        message: { type: 'string' },
      },
    },
  })
  async disconnectWallet(@Param('walletId') walletId: string, @Req() req: any) {
    try {
      await this.walletsService.removeWallet(req.user.sub, walletId);
      return {
        success: true,
        message: 'Wallet disconnected successfully',
      };
    } catch (error) {
      throw new HttpException(
        error.message || 'Failed to disconnect wallet',
        HttpStatus.BAD_REQUEST,
      );
    }
  }
}
