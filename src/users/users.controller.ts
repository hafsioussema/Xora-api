import {
  Controller,
  Get,
  Put,
  Post,
  Body,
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
import { InternalWalletProfileSyncDto, InternalBehaviorProfileSyncDto, UpdateUserDto } from './dto/user.dto';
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
      const userBase = await this.usersService.findById(req.user.userId);
      const user = userBase ? await this.usersService.grantDailyPctBonusIfDue(userBase._id.toString()) || userBase : null;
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
   * POST /users/deduct-coins
   * Déduire des PCT tokens du solde de l'utilisateur connecté
   * ⚠️ REQUIRES JWT — uses authenticated user ID
   */
  @Post('deduct-coins')
  @UseGuards(JwtAuthGuard)
  @ApiBearerAuth('JWT')
  @ApiOperation({
    summary: 'Déduire des PCT tokens',
    description: 'Déduit des PCT tokens du solde de l\'utilisateur connecté (après génération de contrat)',
  })
  async deductCoins(
    @Req() req: any,
    @Body() body: { amount: number; reason?: string },
  ) {
    try {
      const userId = req.user.userId;
      this.logger.log(`💸 Deduct request: ${body.amount} PCT from user ${userId} (${body.reason || 'contract-generation'})`);

      const result = await this.usersService.deductPctBalanceById(userId, body.amount);
      return {
        ...result,
        amountDeducted: result.success ? body.amount : 0,
        pctBalance: result.newBalance,
      };
    } catch (error) {
      throw new HttpException(
        (error as any)?.message || 'Erreur lors de la déduction',
        HttpStatus.INTERNAL_SERVER_ERROR,
      );
    }
  }

  /**
   * POST /users/credit-coins
   * Créditer des PCT tokens au solde de l'utilisateur connecté
   * ⚠️ REQUIRES JWT — uses authenticated user ID
   */
  @Post('credit-coins')
  @UseGuards(JwtAuthGuard)
  @ApiBearerAuth('JWT')
  @ApiOperation({
    summary: 'Créditer des PCT tokens',
    description: 'Crédite des PCT tokens au solde de l\'utilisateur connecté (après achat HBAR)',
  })
  async creditCoins(
    @Req() req: any,
    @Body() body: { amount: number },
  ) {
    try {
      const userId = req.user.userId;
      this.logger.log(`💰 Credit request: ${body.amount} PCT to user ${userId}`);

      const result = await this.usersService.creditPctBalanceById(userId, body.amount);
      return {
        success: true,
        pctBalance: result.newBalance,
      };
    } catch (error) {
      throw new HttpException(
        (error as any)?.message || 'Erreur lors du crédit',
        HttpStatus.INTERNAL_SERVER_ERROR,
      );
    }
  }

  /**
   * GET /users/my-balance
   * Obtenir le solde PCT de l'utilisateur connecté
   * ⚠️ REQUIRES JWT
   */
  @Get('my-balance')
  @UseGuards(JwtAuthGuard)
  @ApiBearerAuth('JWT')
  @ApiOperation({
    summary: 'Obtenir le solde PCT',
    description: 'Retourne le solde PCT de l\'utilisateur connecté',
  })
  async getMyBalance(@Req() req: any) {
    try {
      const userId = req.user.userId;
      const balance = await this.usersService.getPctBalanceById(userId);
      return { pctBalance: balance };
    } catch (error) {
      throw new HttpException(
        (error as any)?.message || 'Erreur lors de la récupération du solde',
        HttpStatus.INTERNAL_SERVER_ERROR,
      );
    }
  }
}
