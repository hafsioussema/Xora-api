import { Injectable } from '@nestjs/common';
import { JwtService } from '@nestjs/jwt';
import { UsersService } from '../users/users.service';
import { CreateUserDto, LoginDto } from '../users/dto/user.dto';
import { UserDocument, UserRole } from '../users/schemas/user.schema';
import * as bcrypt from 'bcrypt';
import { SiweMessage } from 'siwe';
import { randomBytes } from 'crypto';

/**
 * Service d'authentification
 * Gère l'enregistrement, la connexion, la génération de tokens et la validation
 */
@Injectable()
export class AuthService {
  constructor(
    private usersService: UsersService,
    private jwtService: JwtService,
  ) { }

  /**
   * Enregistrer un nouvel utilisateur
   */
  async register(createUserDto: CreateUserDto) {
    // Vérifier que l'utilisateur n'existe pas déjà
    const existingUser = await this.usersService.findByEmail(
      createUserDto.email,
    );
    if (existingUser) {
      throw new Error('Email already in use');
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
      throw new Error('Invalid email or password');
    }

    // Vérifier le mot de passe
    const isPasswordValid = await (user as any).comparePassword(loginDto.password);
    if (!isPasswordValid) {
      throw new Error('Invalid email or password');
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
      throw new Error('Invalid refresh token');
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
      expiresIn: (process.env.JWT_EXPIRATION || '15m') as any,
    });

    const refresh_token = this.jwtService.sign(payload, {
      expiresIn: (process.env.JWT_REFRESH_EXPIRATION || '7d') as any,
      // Utiliser la même clé que pour l'access_token pour la cohérence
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
   * Générer un nonce pour l'authentification Web3
   */
  async generateNonce(walletAddress: string) {
    // Générer un nonce aléatoire
    const nonce = randomBytes(16).toString('hex');
    
    // Définir l'expiration du nonce (10 minutes)
    const expiresAt = new Date(Date.now() + 10 * 60 * 1000);

    // Mettre à jour ou créer l'utilisateur avec le nonce
    await this.usersService.updateNonce(walletAddress, nonce, expiresAt);

    return {
      nonce,
      walletAddress: walletAddress.toLowerCase(),
    };
  }

  /**
   * Vérifier la signature Web3 (SIWE) et authentifier l'utilisateur
   */
  async verifyWeb3Signature(message: string, signature: string) {
    try {
      // Parser le message SIWE
      const siweMessage = new SiweMessage(message);
      
      // Vérifier la signature
      const fields = await siweMessage.verify({ signature });

      if (!fields.success) {
        throw new Error('Invalid signature');
      }

      const walletAddress = siweMessage.address.toLowerCase();

      // Vérifier le nonce
      const user = await this.usersService.findByWalletAddress(walletAddress);
      
      if (!user) {
        throw new Error('User not found. Please request a nonce first.');
      }

      if (user.nonce !== siweMessage.nonce) {
        throw new Error('Invalid nonce');
      }

      // Vérifier l'expiration du nonce
      if (user.nonceExpiresAt && new Date() > user.nonceExpiresAt) {
        throw new Error('Nonce expired. Please request a new one.');
      }

      // Invalider le nonce après utilisation (sécurité)
      await this.usersService.updateNonce(walletAddress, null, null);

      // Si c'est un nouvel utilisateur (pas de firstName défini), créer son profil
      if (!user.firstName || user.firstName === 'Web3') {
        // L'utilisateur existe déjà (créé lors de la génération du nonce)
        // Mais on peut le mettre à jour ici si nécessaire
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
    } catch (error) {
      throw new Error(`Web3 verification failed: ${error.message}`);
    }
  }

  /**
   * Effectuer un logout (invalider le refresh token côté serveur)
   */
  async logout(userId: string) {
    await this.usersService.updateRefreshToken(userId, null);
    return { message: 'Déconnexion réussie' };
  }
}
