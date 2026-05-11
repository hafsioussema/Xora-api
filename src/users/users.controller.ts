import {
  Controller,
  Get,
  Put,
  Post,
  Body,
  Param,
  UseGuards,
  Req,
  Headers,
  HttpException,
  HttpStatus,
  Logger,
} from '@nestjs/common';
import * as crypto from 'crypto';
import { ApiOperation, ApiResponse, ApiTags, ApiBearerAuth, ApiBody } from '@nestjs/swagger';
import { UsersService } from './users.service';
import { InternalWalletProfileSyncDto, InternalBehaviorProfileSyncDto, UpdateUserDto, LinkHederaWalletDto } from './dto/user.dto';
import { JwtAuthGuard } from '../auth/guards/jwt-auth.guard';

/**
 * Contrôleur Users
 * Endpoints pour gérer les profils utilisateur
 */
@ApiTags('Users')
@Controller('users')
export class UsersController {
  private readonly logger = new Logger(UsersController.name);
  private readonly internalSyncSkewMs = 5 * 60 * 1000;

  constructor(private usersService: UsersService) { }

  private buildInternalSyncMessage(timestamp: string, payload: InternalWalletProfileSyncDto): string {
    const markets = [...(payload.preferredMarkets || [])].map((m) => m.toLowerCase()).sort().join(',');
    const protocols = [...(payload.walletAnalysis?.defiProtocols || [])].map((m) => m.toLowerCase()).sort().join(',');

    return [
      timestamp,
      payload.walletAddress.toLowerCase(),
      payload.traderLevel,
      markets,
      payload.riskTolerance,
      payload.walletAnalysis?.analyzedAt || '',
      String(payload.walletAnalysis?.txCount ?? 0),
      protocols,
      String(payload.walletAnalysis?.tokenDiversity ?? 0),
      String(payload.walletAnalysis?.totalVolumeUsd ?? 0),
      String(payload.walletAnalysis?.walletAgeMonths ?? 0),
      payload.walletAnalysis?.source || '',
    ].join('|');
  }

  private buildInternalBehaviorMessage(timestamp: string, payload: InternalBehaviorProfileSyncDto): string {
    const markets = [...(payload.preferredMarkets || [])].map((m) => m.toLowerCase()).sort().join(',');
    return [
      timestamp,
      payload.userId,
      String(payload.sandboxTradeCount ?? 0),
      payload.traderLevel,
      markets,
      payload.riskTolerance,
      payload.behaviorProfile?.analyzedAt || '',
      payload.behaviorProfile?.source || '',
      String(payload.behaviorProfile?.symbolDiversity ?? 0),
      String(payload.behaviorProfile?.winRate ?? 0),
      String(payload.behaviorProfile?.avgPositionPct ?? 0),
      String(payload.behaviorProfile?.sellTrades ?? 0),
    ].join('|');
  }

  private validateInternalSignature(
    payload: InternalWalletProfileSyncDto,
    timestamp: string,
    signature: string,
  ): void {
    const secret = (process.env.WALLET_ANALYSIS_INTERNAL_SECRET || '').trim();
    if (!secret) {
      throw new HttpException('Internal sync secret not configured', HttpStatus.SERVICE_UNAVAILABLE);
    }

    const tsNumber = Number(timestamp);
    if (!Number.isFinite(tsNumber)) {
      throw new HttpException('Invalid internal sync timestamp', HttpStatus.UNAUTHORIZED);
    }

    const skew = Math.abs(Date.now() - tsNumber);
    if (skew > this.internalSyncSkewMs) {
      throw new HttpException('Expired internal sync request', HttpStatus.UNAUTHORIZED);
    }

    const message = this.buildInternalSyncMessage(timestamp, payload);
    const expected = crypto.createHmac('sha256', secret).update(message).digest('hex');

    if (expected.length !== signature.length) {
      throw new HttpException('Invalid internal signature', HttpStatus.UNAUTHORIZED);
    }

    const valid = crypto.timingSafeEqual(Buffer.from(expected, 'utf8'), Buffer.from(signature, 'utf8'));
    if (!valid) {
      throw new HttpException('Invalid internal signature', HttpStatus.UNAUTHORIZED);
    }
  }

  private validateInternalBehaviorSignature(
    payload: InternalBehaviorProfileSyncDto,
    timestamp: string,
    signature: string,
  ): void {
    const secret = (process.env.WALLET_ANALYSIS_INTERNAL_SECRET || '').trim();
    if (!secret) {
      throw new HttpException('Internal sync secret not configured', HttpStatus.SERVICE_UNAVAILABLE);
    }

    const tsNumber = Number(timestamp);
    if (!Number.isFinite(tsNumber)) {
      throw new HttpException('Invalid internal sync timestamp', HttpStatus.UNAUTHORIZED);
    }

    const skew = Math.abs(Date.now() - tsNumber);
    if (skew > this.internalSyncSkewMs) {
      throw new HttpException('Expired internal sync request', HttpStatus.UNAUTHORIZED);
    }

    const message = this.buildInternalBehaviorMessage(timestamp, payload);
    const expected = crypto.createHmac('sha256', secret).update(message).digest('hex');

    if (expected.length !== signature.length) {
      throw new HttpException('Invalid internal signature', HttpStatus.UNAUTHORIZED);
    }

    const valid = crypto.timingSafeEqual(Buffer.from(expected, 'utf8'), Buffer.from(signature, 'utf8'));
    if (!valid) {
      throw new HttpException('Invalid internal signature', HttpStatus.UNAUTHORIZED);
    }
  }

  @Post('internal/profile-sync')
  @ApiOperation({
    summary: 'Internal profile sync (Python -> Nest)',
    description: 'Signed internal endpoint to persist wallet analysis profile updates',
  })
  @ApiBody({ type: InternalWalletProfileSyncDto })
  @ApiResponse({ status: 200, description: 'Profile sync applied' })
  async syncWalletProfile(
    @Body() payload: InternalWalletProfileSyncDto,
    @Headers('x-internal-timestamp') timestamp: string,
    @Headers('x-internal-signature') signature: string,
  ) {
    try {
      if (!timestamp || !signature) {
        throw new HttpException('Missing internal auth headers', HttpStatus.UNAUTHORIZED);
      }

      this.validateInternalSignature(payload, timestamp, signature);
      const result = await this.usersService.applyWalletProfileSync(payload);

      return {
        success: true,
        ...result,
      };
    } catch (error) {
      if (error instanceof HttpException) {
        throw error;
      }
      throw new HttpException(
        (error as any)?.message || 'Internal profile sync failed',
        HttpStatus.INTERNAL_SERVER_ERROR,
      );
    }
  }

  @Post('internal/profile-enrich')
  @ApiOperation({
    summary: 'Internal behavior profile enrich (Python -> Nest)',
    description: 'Signed internal endpoint to recalibrate profile from sandbox behavior',
  })
  @ApiBody({ type: InternalBehaviorProfileSyncDto })
  @ApiResponse({ status: 200, description: 'Behavior profile enrichment applied' })
  async enrichBehaviorProfile(
    @Body() payload: InternalBehaviorProfileSyncDto,
    @Headers('x-internal-timestamp') timestamp: string,
    @Headers('x-internal-signature') signature: string,
  ) {
    try {
      if (!timestamp || !signature) {
        throw new HttpException('Missing internal auth headers', HttpStatus.UNAUTHORIZED);
      }

      this.validateInternalBehaviorSignature(payload, timestamp, signature);
      const result = await this.usersService.applyBehaviorProfileSync(payload);

      return {
        success: true,
        ...result,
      };
    } catch (error) {
      if (error instanceof HttpException) {
        throw error;
      }
      throw new HttpException(
        (error as any)?.message || 'Internal behavior profile enrich failed',
        HttpStatus.INTERNAL_SERVER_ERROR,
      );
    }
  }

  /**
   * GET /users/me
   * Obtenir le profil de l'utilisateur connecté
   */
  @Get('me')
  @UseGuards(JwtAuthGuard)
  @ApiBearerAuth('JWT')
  @ApiOperation({
    summary: 'Récupérer le profil de l\'utilisateur',
    description: 'Retourne les informations complètes du profil de l\'utilisateur connecté',
  })
  @ApiResponse({
    status: 200,
    description: 'Profil utilisateur récupéré avec succès',
    schema: {
      properties: {
        id: { type: 'string' },
        email: { type: 'string' },
        firstName: { type: 'string' },
        lastName: { type: 'string' },
        bio: { type: 'string' },
        walletAddress: { type: 'string' },
        role: { type: 'string' },
        isActive: { type: 'boolean' },
        createdAt: { type: 'string', format: 'date-time' },
        updatedAt: { type: 'string', format: 'date-time' },
      },
    },
  })
  @ApiResponse({
    status: 401,
    description: 'Token invalide ou manquant',
  })
  @ApiResponse({
    status: 404,
    description: 'Utilisateur non trouvé',
  })
  async getProfile(@Req() req: any) {
    try {
      const user = await this.usersService.findById(req.user.userId);
      if (!user) {
        throw new HttpException('Utilisateur non trouvé', HttpStatus.NOT_FOUND);
      }
      const userJson = user.toJSON();
      return userJson;
    } catch (error) {
      throw new HttpException(
        (error as any)?.message || 'Erreur lors de la récupération du profil',
        HttpStatus.INTERNAL_SERVER_ERROR,
      );
    }
  }

  /**
   * PUT /users/profile
   * Mettre à jour le profil de l'utilisateur
   */
  @Put('profile')
  @UseGuards(JwtAuthGuard)
  @ApiBearerAuth('JWT')
  @ApiOperation({
    summary: 'Mettre à jour le profil de l\'utilisateur',
    description: 'Modifie les informations du profil de l\'utilisateur connecté',
  })
  @ApiBody({
    type: UpdateUserDto,
    examples: {
      example1: {
        summary: 'Exemple de mise à jour',
        value: {
          firstName: 'Jean',
          lastName: 'Dupont',
          bio: 'Développeur passionné par l\'IA',
          walletAddress: '0xabcdefabcdefabcdefabcdefabcdefabcdefabcd',
        },
      },
    },
  })
  @ApiResponse({
    status: 200,
    description: 'Profil mis à jour avec succès',
    schema: {
      properties: {
        id: { type: 'string' },
        email: { type: 'string' },
        firstName: { type: 'string' },
        lastName: { type: 'string' },
        bio: { type: 'string' },
        walletAddress: { type: 'string' },
        role: { type: 'string' },
        updatedAt: { type: 'string', format: 'date-time' },
      },
    },
  })
  @ApiResponse({
    status: 401,
    description: 'Token invalide ou manquant',
  })
  async updateProfile(@Req() req: any, @Body() updateUserDto: UpdateUserDto) {
    try {
      const userId = req.user?.sub || req.user?.userId;
      if (!userId) {
        throw new Error('Authenticated user id not found in JWT payload');
      }

      const updatedUser = await this.usersService.updateProfile(
        userId,
        updateUserDto,
      );

      if (!updatedUser) {
        throw new Error('User not found for profile update');
      }

      return updatedUser.toJSON();
    } catch (error) {
      throw new HttpException(
        (error as any)?.message || 'Erreur lors de la mise à jour du profil',
        HttpStatus.INTERNAL_SERVER_ERROR,
      );
    }
  }

  /**
   * GET /users
   * Lister tous les utilisateurs actifs
   * ⚠️ REQUIRES AUTHENTICATION
   */
  @Get()
  @UseGuards(JwtAuthGuard)
  @ApiBearerAuth('JWT')
  @ApiOperation({
    summary: 'Lister tous les utilisateurs',
    description: 'Retourne la liste de tous les utilisateurs actifs du système (requires JWT)',
  })
  @ApiResponse({
    status: 200,
    description: 'Liste des utilisateurs',
    schema: {
      type: 'array',
      items: {
        properties: {
          id: { type: 'string' },
          email: { type: 'string' },
          firstName: { type: 'string' },
          lastName: { type: 'string' },
          role: { type: 'string' },
          isActive: { type: 'boolean' },
        },
      },
    },
  })
  @ApiResponse({
    status: 401,
    description: 'Token invalide ou manquant',
  })
  async getAllUsers() {
    try {
      const users = await this.usersService.findAll();
      return users.map((user) => user.toJSON());
    } catch (error) {
      throw new HttpException(
        (error as any)?.message || 'Erreur lors de la récupération des utilisateurs',
        HttpStatus.INTERNAL_SERVER_ERROR,
      );
    }
  }

  /**
   * POST /users/link-hedera-wallet
   * Link a Hedera (HashPack) accountId to the authenticated user.
   *
   * This is required for PCTT billing, since allowance pulls need a Hedera account id.
   */
  @Post('link-hedera-wallet')
  @UseGuards(JwtAuthGuard)
  @ApiBearerAuth('JWT')
  @ApiOperation({
    summary: 'Link Hedera accountId (HashPack) to user',
    description: 'Stores the provided Hedera account id on the user record for PCTT billing.',
  })
  @ApiBody({ type: LinkHederaWalletDto })
  async linkHederaWallet(@Req() req: any, @Body() body: LinkHederaWalletDto) {
    try {
      const userId = req.user.userId;
      const accountId = String(body.accountId || '').trim();
      if (!/^\d+\.\d+\.\d+$/.test(accountId)) {
        throw new HttpException('Invalid Hedera account id format', HttpStatus.BAD_REQUEST);
      }
      const updated = await this.usersService.linkHederaAccountToUser(
        userId,
        accountId,
        body.network,
      );

      this.logger.log(
        `[PCTT][link-hedera-wallet] user=${userId} linkedAccount=${accountId} network=${updated?.hederaNetwork || body.network || 'unknown'}`,
      );

      return {
        success: true,
        hederaAccountId: updated?.hederaAccountId || accountId,
        walletAddress: updated?.walletAddress || null,
        hederaNetwork: updated?.hederaNetwork || body.network || null,
      };
    } catch (error) {
      this.logger.warn(
        `[PCTT][link-hedera-wallet] link failed for user=${req?.user?.userId || 'unknown'}: ${(error as any)?.message || 'unknown error'}`,
      );
      if (error instanceof HttpException) throw error;
      throw new HttpException(
        (error as any)?.message || 'Failed to link Hedera wallet',
        HttpStatus.BAD_REQUEST,
      );
    }
  }

  @Get('pctt-billing-diagnostics')
  @UseGuards(JwtAuthGuard)
  @ApiBearerAuth('JWT')
  @ApiOperation({
    summary: 'Get current user PCTT billing diagnostics',
    description: 'Returns wallet identity mapping and resolved Hedera source used for PCTT billing.',
  })
  async getPcttBillingDiagnostics(@Req() req: any) {
    const userId = req.user.userId;
    const diagnostics = await this.usersService.getPcttBillingDiagnosticsByUserId(userId);
    this.logger.debug(
      `[PCTT][diagnostics] user=${userId} source=${diagnostics.resolutionSource} resolved=${diagnostics.resolvedHederaAccountId || 'none'} walletKind=${diagnostics.walletAddressKind}`,
    );
    return {
      success: true,
      ...diagnostics,
    };
  }

  @Get('pctt-billing-diagnostics/:walletAddress')
  @UseGuards(JwtAuthGuard)
  @ApiBearerAuth('JWT')
  @ApiOperation({
    summary: 'Get PCTT billing diagnostics by wallet address',
    description: 'Returns wallet identity mapping and resolved Hedera source for a given wallet/account reference.',
  })
  async getPcttBillingDiagnosticsByWallet(
    @Param('walletAddress') walletAddress: string,
  ) {
    const diagnostics = await this.usersService.getPcttBillingDiagnosticsByWalletAddress(walletAddress);
    this.logger.debug(
      `[PCTT][diagnostics-by-wallet] wallet=${walletAddress} source=${diagnostics.resolutionSource} resolved=${diagnostics.resolvedHederaAccountId || 'none'} walletKind=${diagnostics.walletAddressKind}`,
    );
    return {
      success: true,
      ...diagnostics,
    };
  }

  /**
   * POST /users/deduct-coins
   * Déduire des PCTT tokens du solde de l'utilisateur connecté
   * ⚠️ REQUIRES JWT — uses authenticated user ID
   */
  @Post('deduct-coins')
  @UseGuards(JwtAuthGuard)
  @ApiBearerAuth('JWT')
  @ApiOperation({
    summary: 'Déduire des PCTT tokens (on-chain via Hedera allowance)',
    description: 'Déduit des PCTT tokens du solde on-chain de l\'utilisateur connecté (après génération de contrat)',
  })
  async deductCoins(
    @Req() req: any,
    @Body() body: { amount: number; reason?: string },
  ) {
    try {
      const userId = req.user.userId;
      this.logger.log(`💸 Deduct request: ${body.amount} PCTT from user ${userId} (${body.reason || 'contract-generation'})`);

      const result = await this.usersService.deductPcttBalanceById(userId, body.amount);
      return {
        ...result,
        amountDeducted: result.success ? body.amount : 0,
        pcttBalance: result.newBalance,
      };
    } catch (error) {
      throw new HttpException(
        (error as any)?.message || 'Erreur lors de la déduction',
        HttpStatus.INTERNAL_SERVER_ERROR,
      );
    }
  }

}
