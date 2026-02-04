import {
  Controller,
  Post,
  Body,
  UseGuards,
  Req,
  HttpException,
  HttpStatus,
} from '@nestjs/common';
import { AuthService } from './auth.service';
import { CreateUserDto, LoginDto, RefreshTokenDto } from '../users/dto/user.dto';
import { LocalAuthGuard } from './guards/local-auth.guard';
import { JwtAuthGuard } from './guards/jwt-auth.guard';

/**
 * Contrôleur Auth
 * Endpoints pour la gestion de l'authentification
 */
@Controller('auth')
export class AuthController {
  constructor(private authService: AuthService) {}

  /**
   * POST /auth/register
   * Enregistrer un nouvel utilisateur
   */
  @Post('register')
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
