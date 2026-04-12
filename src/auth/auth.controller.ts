import {
  Controller,
  Get,
  Post,
  Body,
  UseGuards,
  Req,
  Query,
  HttpException,
  HttpStatus,
} from '@nestjs/common';
import { ApiOperation, ApiBody, ApiResponse, ApiTags, ApiBearerAuth, ApiQuery } from '@nestjs/swagger';
import { AuthService } from './auth.service';
import { 
  CreateUserDto, 
  LoginDto, 
  RefreshTokenDto, 
  AuthResponseDto,
  Web3NonceRequestDto,
  Web3NonceResponseDto,
  Web3VerifyDto,
} from '../users/dto/user.dto';
import { LocalAuthGuard } from './guards/local-auth.guard';
import { JwtAuthGuard } from './guards/jwt-auth.guard';

/**
 * Contrôleur Auth
 * Endpoints pour la gestion de l'authentification
 */
@ApiTags('Authentication')
@Controller('auth')
export class AuthController {
  constructor(private authService: AuthService) {}

  /**
   * POST /auth/register
   * Enregistrer un nouvel utilisateur
   */
  @Post('register')
  @ApiOperation({
    summary: 'Enregistrer un nouvel utilisateur',
    description: 'Crée un nouveau compte utilisateur et retourne les tokens JWT',
  })
  @ApiBody({
    type: CreateUserDto,
    examples: {
      example1: {
        summary: 'Exemple d\'enregistrement',
        value: {
          email: 'user@example.com',
          password: 'SecurePassword123!',
          firstName: 'John',
          lastName: 'Doe',
          bio: 'Développeur passionné',
        },
      },
    },
  })
  @ApiResponse({
    status: 201,
    description: 'Utilisateur créé avec succès',
    type: AuthResponseDto,
  })
  @ApiResponse({
    status: 400,
    description: 'Erreur de validation ou email déjà utilisé',
  })
  async register(@Body() createUserDto: CreateUserDto) {
    try {
      return await this.authService.register(createUserDto);
    } catch (error) {
      throw new HttpException(
        error.message || 'Erreur lors de l\'enregistrement',
        HttpStatus.BAD_REQUEST,
      );
    }
  }

  /**
   * GET /auth/wallet/nonce
   * Récupérer un nonce pour la connexion wallet.
   */
  @Get('wallet/nonce')
  @ApiOperation({
    summary: 'Obtenir un nonce wallet',
    description: 'Crée si nécessaire l’utilisateur wallet-first, puis retourne un nonce à signer',
  })
  @ApiQuery({ name: 'walletAddress', required: true, type: String })
  @ApiResponse({
    status: 200,
    description: 'Nonce wallet généré',
    type: Web3NonceResponseDto,
  })
  async getWalletNonce(@Query() query: Web3NonceRequestDto) {
    try {
      return await this.authService.getWalletNonce(query.walletAddress);
    } catch (error) {
      throw new HttpException(
        error.message || 'Erreur lors de la génération du nonce wallet',
        HttpStatus.BAD_REQUEST,
      );
    }
  }

  /**
   * POST /auth/wallet/verify
   * Vérifier une signature SIWE et finaliser la connexion wallet.
   */
  @Post('wallet/verify')
  @ApiOperation({
    summary: 'Vérifier une signature wallet',
    description: 'Valide la signature SIWE, lie le wallet et retourne le user connecté',
  })
  @ApiBody({ type: Web3VerifyDto })
  @ApiResponse({
    status: 200,
    description: 'Wallet vérifié avec succès',
    schema: {
      properties: {
        success: { type: 'boolean' },
        message: { type: 'string' },
        user: { type: 'object' },
      },
    },
  })
  async verifyWallet(@Body() verifyDto: Web3VerifyDto) {
    try {
      return await this.authService.verifyWallet(verifyDto);
    } catch (error) {
      throw new HttpException(
        error.message || 'Erreur lors de la vérification wallet',
        HttpStatus.UNAUTHORIZED,
      );
    }
  }

  /**
   * POST /auth/wallet/disconnect
   * Délier le wallet du compte utilisateur connecté.
   */
  @Post('wallet/disconnect')
  @UseGuards(JwtAuthGuard)
  @ApiBearerAuth('JWT')
  @ApiOperation({
    summary: 'Déconnecter un wallet',
    description: 'Délie le wallet du compte utilisateur connecté',
  })
  @ApiResponse({
    status: 200,
    description: 'Wallet déconnecté',
    schema: {
      properties: {
        success: { type: 'boolean' },
        message: { type: 'string' },
      },
    },
  })
  async disconnectWallet(@Req() req: any) {
    try {
      return await this.authService.disconnectWallet(req.user.sub);
    } catch (error) {
      throw new HttpException(
        error.message || 'Erreur lors de la déconnexion du wallet',
        HttpStatus.INTERNAL_SERVER_ERROR,
      );
    }
  }

  /**
   * POST /auth/login
   * Connexion utilisateur
   */
  @Post('login')
  @ApiOperation({
    summary: 'Connecter un utilisateur',
    description: 'Authentifie l\'utilisateur et retourne les tokens JWT',
  })
  @ApiBody({
    type: LoginDto,
    examples: {
      example1: {
        summary: 'Exemple de connexion',
        value: {
          email: 'user@example.com',
          password: 'SecurePassword123!',
        },
      },
    },
  })
  @ApiResponse({
    status: 200,
    description: 'Connexion réussie',
    type: AuthResponseDto,
  })
  @ApiResponse({
    status: 401,
    description: 'Email ou mot de passe incorrect',
  })
  async login(@Body() loginDto: LoginDto) {
    try {
      return await this.authService.login(loginDto);
    } catch (error) {
      throw new HttpException(
        error.message || 'Erreur lors de la connexion',
        HttpStatus.UNAUTHORIZED,
      );
    }
  }

  /**
   * POST /auth/refresh
   * Rafraîchir le access token avec le refresh token
   */
  @Post('refresh')
  @ApiOperation({
    summary: 'Rafraîchir le token d\'accès',
    description: 'Utilise le refresh token pour obtenir un nouvel access token',
  })
  @ApiBody({
    type: RefreshTokenDto,
    examples: {
      example1: {
        summary: 'Exemple de rafraîchissement',
        value: {
          refresh_token: 'eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9...',
        },
      },
    },
  })
  @ApiResponse({
    status: 200,
    description: 'Token rafraîchi avec succès',
    schema: {
      properties: {
        access_token: { type: 'string' },
        refresh_token: { type: 'string' },
      },
    },
  })
  @ApiResponse({
    status: 401,
    description: 'Refresh token invalide ou expiré',
  })
  async refresh(@Body() refreshTokenDto: RefreshTokenDto) {
    try {
      // Décoder le refresh token pour obtenir l'user ID
      const decoded = require('jsonwebtoken').decode(
        refreshTokenDto.refresh_token,
      );
      if (!decoded || !decoded.sub) {
        throw new Error('Refresh token invalide');
      }
      return await this.authService.refreshAccessToken(
        decoded.sub,
        refreshTokenDto.refresh_token,
      );
    } catch (error) {
      throw new HttpException(
        error.message || 'Erreur lors du rafraîchissement du token',
        HttpStatus.UNAUTHORIZED,
      );
    }
  }

  /**
   * POST /auth/logout
   * Déconnexion utilisateur
   */
  @Post('logout')
  @UseGuards(JwtAuthGuard)
  @ApiBearerAuth('JWT')
  @ApiOperation({
    summary: 'Déconnecter l\'utilisateur',
    description: 'Invalide les tokens de l\'utilisateur connecté',
  })
  @ApiResponse({
    status: 201,
    description: 'Déconnexion réussie',
    schema: {
      properties: {
        message: { type: 'string' },
      },
    },
  })
  @ApiResponse({
    status: 401,
    description: 'Token invalide ou manquant',
  })
  async logout(@Req() req: any) {
    try {
      return await this.authService.logout(req.user.sub);
    } catch (error) {
      throw new HttpException(
        error.message || 'Erreur lors de la déconnexion',
        HttpStatus.INTERNAL_SERVER_ERROR,
      );
    }
  }
}