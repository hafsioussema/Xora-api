import {
  Controller,
  Get,
  Put,
  Post,
  Body,
  UseGuards,
  Req,
  HttpException,
  HttpStatus,
  Logger,
} from '@nestjs/common';
import { ApiOperation, ApiResponse, ApiTags, ApiBearerAuth, ApiBody } from '@nestjs/swagger';
import { UsersService } from './users.service';
import { UpdateUserDto } from './dto/user.dto';
import { JwtAuthGuard } from '../auth/guards/jwt-auth.guard';

/**
 * Contrôleur Users
 * Endpoints pour gérer les profils utilisateur
 */
@ApiTags('Users')
@Controller('users')
export class UsersController {
  private readonly logger = new Logger(UsersController.name);

  constructor(private usersService: UsersService) { }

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
        error.message || 'Erreur lors de la récupération du profil',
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
      const updatedUser = await this.usersService.updateProfile(
        req.user.sub,
        updateUserDto,
      );
      return updatedUser.toJSON();
    } catch (error) {
      throw new HttpException(
        error.message || 'Erreur lors de la mise à jour du profil',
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
        error.message || 'Erreur lors de la récupération des utilisateurs',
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
        error.message || 'Erreur lors de la déduction',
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
        error.message || 'Erreur lors du crédit',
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
        error.message || 'Erreur lors de la récupération du solde',
        HttpStatus.INTERNAL_SERVER_ERROR,
      );
    }
  }
}
