import { Injectable } from '@nestjs/common';
import { JwtService } from '@nestjs/jwt';
import { UsersService } from '../users/users.service';
import { CreateUserDto, LoginDto } from '../users/dto/user.dto';
import { UserDocument, UserRole } from '../users/schemas/user.schema';
import * as bcrypt from 'bcrypt';

/**
 * Service d'authentification
 * Gère l'enregistrement, la connexion, la génération de tokens et la validation
 */
@Injectable()
export class AuthService {
  constructor(
    private usersService: UsersService,
    private jwtService: JwtService,
  ) {}

  /**
   * Enregistrer un nouvel utilisateur
   */
  async register(createUserDto: CreateUserDto) {
    // Vérifier que l'utilisateur n'existe pas déjà
    const existingUser = await this.usersService.findByEmail(
      createUserDto.email,
    );
    if (existingUser) {
      throw new Error('Cet email est déjà utilisé');
    }

    // Créer l'utilisateur
    const user = await this.usersService.create({
      email: createUserDto.email,
      password: createUserDto.password,
      firstName: createUserDto.firstName,
      lastName: createUserDto.lastName,
      bio: createUserDto.bio || '',
      walletAddress: createUserDto.walletAddress || null,
    });

    // Générer les tokens
    const { access_token, refresh_token } = await this.generateTokens(user);

    // Sauvegarder le refresh token
    await this.usersService.updateRefreshToken(user._id.toString(), refresh_token);

    return {
      access_token,
      refresh_token,
      user: this.formatUserResponse(user),
    };
  }

  /**
   * Connexion utilisateur
   */
  async login(loginDto: LoginDto) {
    const user = await this.usersService.findByEmail(loginDto.email);

    if (!user || !user.isActive) {
      throw new Error('Email ou mot de passe incorrect');
    }

    // Vérifier le mot de passe
    const isPasswordValid = await (user as any).comparePassword(loginDto.password);
    if (!isPasswordValid) {
      throw new Error('Email ou mot de passe incorrect');
    }

    // Mettre à jour la date du dernier login
    await this.usersService.updateLastLogin(user._id.toString());

    // Générer les tokens
    const { access_token, refresh_token } = await this.generateTokens(user);

    // Sauvegarder le refresh token
    await this.usersService.updateRefreshToken(user._id.toString(), refresh_token);

    return {
      access_token,
      refresh_token,
      user: this.formatUserResponse(user),
    };
  }

  /**
   * Rafraîchir le access token avec le refresh token
   */
  async refreshAccessToken(userId: string, refreshToken: string) {
    const user = await this.usersService.findById(userId);

    if (!user || user.refreshToken !== refreshToken || !user.isActive) {
      throw new Error('Refresh token invalide');
    }

    const { access_token } = await this.generateTokens(user);

    return {
      access_token,
      refresh_token: refreshToken,
    };
  }

  /**
   * Générer les tokens JWT (access + refresh)
   */
  async generateTokens(user: UserDocument) {
    const payload = {
      sub: user._id.toString(),
      email: user.email,
      role: user.role,
    };

    const access_token = this.jwtService.sign(payload, {
      expiresIn: (process.env.JWT_EXPIRATION || '15m') as string | number,
    });

    const refresh_token = this.jwtService.sign(payload, {
      expiresIn: (process.env.JWT_REFRESH_EXPIRATION || '7d') as string | number,
      secret: process.env.JWT_REFRESH_SECRET || process.env.JWT_SECRET,
    });

    return { access_token, refresh_token };
  }

  /**
   * Valider l'utilisateur (utilisé par la stratégie locale)
   */
  async validateUser(email: string, password: string): Promise<any> {
    const user = await this.usersService.findByEmail(email);

    if (user && (await (user as any).comparePassword(password))) {
      return user;
    }

    return null;
  }

  /**
   * Formater la réponse utilisateur (masquer les champs sensibles)
   */
  private formatUserResponse(user: UserDocument) {
    return {
      id: user._id.toString(),
      email: user.email,
      firstName: user.firstName,
      lastName: user.lastName,
      role: user.role,
      bio: user.bio,
      walletAddress: user.walletAddress,
    };
  }

  /**
   * Effectuer un logout (invalider le refresh token côté serveur)
   */
  async logout(userId: string) {
    await this.usersService.updateRefreshToken(userId, null);
    return { message: 'Déconnexion réussie' };
  }
}
