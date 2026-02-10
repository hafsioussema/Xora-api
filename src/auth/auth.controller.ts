import {
  Controller,
  Post,
  Body,
  UseGuards,
  Req,
  HttpException,
  HttpStatus,
  Get,
  Query,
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
          walletAddress: '0x1234567890abcdef1234567890abcdef12345678',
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

  /**
   * GET /auth/web3/nonce
   * Générer un nonce pour l'authentification Web3
   */
  @Get('web3/nonce')
  @ApiOperation({
    summary: 'Générer un nonce pour l\'authentification Web3',
    description: 'Flux login Web3 (sans mot de passe). Retourne un nonce unique à signer avec le wallet Ethereum (SIWE/EIP-4361). IMPORTANT: Le wallet doit déjà être lié à un compte existant.',
  })
  @ApiQuery({
    name: 'walletAddress',
    description: 'Adresse du wallet Ethereum',
    example: '0x742d35Cc6634C0532925a3b844Bc9e7595f0bEb',
    required: true,
  })
  @ApiResponse({
    status: 200,
    description: 'Nonce généré avec succès',
    type: Web3NonceResponseDto,
  })
  @ApiResponse({
    status: 400,
    description: 'Adresse wallet invalide ou wallet non lié à un compte',
  })
  async getWeb3Nonce(@Query('walletAddress') walletAddress: string) {
    try {
      if (!walletAddress || !walletAddress.match(/^0x[a-fA-F0-9]{40}$/)) {
        throw new Error('Invalid wallet address format');
      }
      return await this.authService.generateNonce(walletAddress);
    } catch (error) {
      throw new HttpException(
        error.message || 'Erreur lors de la génération du nonce',
        HttpStatus.BAD_REQUEST,
      );
    }
  }

  /**
   * POST /auth/web3/verify
   * Vérifier la signature Web3 et authentifier l'utilisateur
   */
  @Post('web3/verify')
  @ApiOperation({
    summary: 'Vérifier la signature Web3 (SIWE)',
    description: 'Flux login Web3. Vérifie la signature du message SIWE et retourne les tokens JWT si le wallet est lie a un compte.',
  })
  @ApiBody({
    type: Web3VerifyDto,
    examples: {
      example1: {
        summary: 'Exemple de vérification Web3',
        value: {
          message: 'localhost wants you to sign in with your Ethereum account:\n0x742d35Cc6634C0532925a3b844Bc9e7595f0bEb\n\nSign in with Ethereum to the app.\n\nURI: http://localhost:3000\nVersion: 1\nChain ID: 1\nNonce: a1b2c3d4e5f6g7h8i9j0\nIssued At: 2024-01-01T00:00:00.000Z',
          signature: '0x...',
        },
      },
    },
  })
  @ApiResponse({
    status: 201,
    description: 'Authentification Web3 réussie',
    type: AuthResponseDto,
  })
  @ApiResponse({
    status: 400,
    description: 'Signature invalide ou nonce expiré',
  })
  async verifyWeb3Signature(@Body() web3VerifyDto: Web3VerifyDto) {
    try {
      return await this.authService.verifyWeb3Signature(
        web3VerifyDto.message,
        web3VerifyDto.signature,
      );
    } catch (error) {
      throw new HttpException(
        error.message || 'Erreur lors de la vérification Web3',
        HttpStatus.BAD_REQUEST,
      );
    }
  }

  /**
   * GET /auth/wallet/nonce
   * Générer un nonce pour lier un wallet à un compte existant
   * Endpoint authentifié (requiert JWT)
   */
  @Get('wallet/nonce')
  @UseGuards(JwtAuthGuard)
  @ApiBearerAuth('JWT')
  @ApiOperation({
    summary: 'Générer un nonce pour lier un wallet',
    description: 'Flux liaison wallet (compte deja connecte). Retourne un nonce unique a signer pour lier un wallet Ethereum au compte existant.',
  })
  @ApiQuery({
    name: 'walletAddress',
    description: 'Adresse du wallet Ethereum à lier',
    example: '0x742d35Cc6634C0532925a3b844Bc9e7595f0bEb',
    required: true,
  })
  @ApiResponse({
    status: 200,
    description: 'Nonce généré avec succès',
    type: Web3NonceResponseDto,
  })
  @ApiResponse({
    status: 400,
    description: 'Adresse wallet invalide ou wallet déjà utilisé',
  })
  @ApiResponse({
    status: 401,
    description: 'Token invalide ou manquant',
  })
  async getWalletLinkNonce(
    @Query('walletAddress') walletAddress: string,
    @Req() req: any,
  ) {
    try {
      if (!walletAddress || !walletAddress.match(/^0x[a-fA-F0-9]{40}$/)) {
        throw new Error('Invalid wallet address format');
      }
      return await this.authService.generateWalletLinkNonce(
        walletAddress,
        req.user.sub,
      );
    } catch (error) {
      throw new HttpException(
        error.message || 'Erreur lors de la génération du nonce',
        HttpStatus.BAD_REQUEST,
      );
    }
  }

  /**
   * POST /auth/wallet/verify
   * Vérifier la signature Web3 et lier le wallet au compte existant
   * Endpoint authentifié (requiert JWT)
   */
  @Post('wallet/verify')
  @UseGuards(JwtAuthGuard)
  @ApiBearerAuth('JWT')
  @ApiOperation({
    summary: 'Vérifier et lier un wallet au compte',
    description: 'Flux liaison wallet. Verifie la signature du message SIWE et lie le wallet au compte utilisateur connecte.',
  })
  @ApiBody({
    type: Web3VerifyDto,
    examples: {
      example1: {
        summary: 'Exemple de liaison de wallet',
        value: {
          message: 'localhost wants you to sign in with your Ethereum account:\n0x742d35Cc6634C0532925a3b844Bc9e7595f0bEb\n\nLink your wallet to PromptChain\n\nURI: http://localhost:3000\nVersion: 1\nChain ID: 1\nNonce: a1b2c3d4e5f6g7h8i9j0\nIssued At: 2024-01-01T00:00:00.000Z',
          signature: '0x...',
        },
      },
    },
  })
  @ApiResponse({
    status: 201,
    description: 'Wallet lié avec succès',
    schema: {
      properties: {
        success: { type: 'boolean' },
        message: { type: 'string' },
        user: { type: 'object' },
      },
    },
  })
  @ApiResponse({
    status: 400,
    description: 'Signature invalide, nonce expiré, ou wallet déjà lié',
  })
  @ApiResponse({
    status: 401,
    description: 'Token invalide ou manquant',
  })
  async verifyWalletLink(
    @Body() web3VerifyDto: Web3VerifyDto,
    @Req() req: any,
  ) {
    try {
      return await this.authService.verifyWalletLinkSignature(
        req.user.sub,
        web3VerifyDto.message,
        web3VerifyDto.signature,
      );
    } catch (error) {
      throw new HttpException(
        error.message || 'Erreur lors de la liaison du wallet',
        HttpStatus.BAD_REQUEST,
      );
    }
  }

  /**
   * POST /auth/wallet/disconnect
   * Délier le wallet du compte utilisateur
   * Endpoint authentifié (requiert JWT)
   */
  @Post('wallet/disconnect')
  @UseGuards(JwtAuthGuard)
  @ApiBearerAuth('JWT')
  @ApiOperation({
    summary: 'Délier un wallet du compte',
    description: 'Supprime la liaison du wallet avec le compte utilisateur connecte.',
  })
  @ApiResponse({
    status: 200,
    description: 'Wallet delie avec succes',
    schema: {
      properties: {
        success: { type: 'boolean' },
        message: { type: 'string' },
      },
    },
  })
  @ApiResponse({
    status: 401,
    description: 'Token invalide ou manquant',
  })
  async disconnectWallet(@Req() req: any) {
    try {
      return await this.authService.unlinkWallet(req.user.sub);
    } catch (error) {
      throw new HttpException(
        error.message || 'Erreur lors de la déconnexion du wallet',
        HttpStatus.INTERNAL_SERVER_ERROR,
      );
    }
  }
}
