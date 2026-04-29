import {
  Controller,
  Get,
  Post,
  Body,
  UseGuards,
  Req,
  Res,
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
import type { Request, Response } from 'express';

/**
 * Contrôleur Auth
 * Endpoints pour la gestion de l'authentification
 */
@ApiTags('Authentication')
@Controller('auth')
export class AuthController {
  constructor(private authService: AuthService) {}

  private getCookieOptions() {
    const isProduction = process.env.NODE_ENV === 'production';
    return {
      httpOnly: true,
      secure: isProduction,
      sameSite: (isProduction ? 'none' : 'lax') as 'none' | 'lax',
      path: '/',
    };
  }

  private setAuthCookies(res: Response, accessToken: string, refreshToken: string) {
    const baseOptions = this.getCookieOptions();
    res.cookie('access_token', accessToken, {
      ...baseOptions,
      maxAge: 15 * 60 * 1000, // 15 minutes
    });
    res.cookie('refresh_token', refreshToken, {
      ...baseOptions,
      maxAge: 7 * 24 * 60 * 60 * 1000, // 7 days
    });
  }

  private clearAuthCookies(res: Response) {
    const baseOptions = this.getCookieOptions();
    res.clearCookie('access_token', baseOptions);
    res.clearCookie('refresh_token', baseOptions);
  }

  private getCookieValue(req: Request, name: string): string | undefined {
    const rawCookie = req.headers?.cookie;
    if (!rawCookie) return undefined;
    const parts = rawCookie.split(';');
    for (const part of parts) {
      const [k, ...rest] = part.trim().split('=');
      if (k === name) {
        return decodeURIComponent(rest.join('='));
      }
    }
    return undefined;
  }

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
  async login(@Body() loginDto: LoginDto, @Res({ passthrough: true }) res: Response) {
    try {
      const result = await this.authService.login(loginDto);
      if (result?.access_token && result?.refresh_token) {
        this.setAuthCookies(res, result.access_token, result.refresh_token);
      }
      return result;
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
  async refresh(
    @Body() refreshTokenDto: { refresh_token?: string },
    @Req() req: Request,
    @Res({ passthrough: true }) res: Response,
  ) {
    try {
      const refreshToken =
        refreshTokenDto?.refresh_token ||
        this.getCookieValue(req, 'refresh_token');
      if (!refreshToken) {
        throw new Error('Refresh token invalide');
      }

      // Décoder le refresh token pour obtenir l'user ID
      const decoded = require('jsonwebtoken').decode(
        refreshToken,
      );
      if (!decoded || !decoded.sub) {
        throw new Error('Refresh token invalide');
      }
      const result = await this.authService.refreshAccessToken(
        decoded.sub,
        refreshToken,
      );
      if (result?.access_token && result?.refresh_token) {
        this.setAuthCookies(res, result.access_token, result.refresh_token);
      }
      return result;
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
  async logout(@Req() req: any, @Res({ passthrough: true }) res: Response) {
    try {
      const result = await this.authService.logout(req.user.sub);
      this.clearAuthCookies(res);
      return result;
    } catch (error) {
      this.clearAuthCookies(res);
      throw new HttpException(
        error.message || 'Erreur lors de la déconnexion',
        HttpStatus.INTERNAL_SERVER_ERROR,
      );
    }
  }
}