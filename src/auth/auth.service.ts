import { Injectable } from '@nestjs/common';
import { JwtService } from '@nestjs/jwt';
import { UsersService } from '../users/users.service';
import { CreateUserDto, LoginDto } from '../users/dto/user.dto';
import { UserDocument } from '../users/schemas/user.schema';
import { WalletsService } from '../wallets/wallets.service';

/**
 * Service d'authentification
 * Gère l'enregistrement, la connexion, la génération de tokens et la validation
 */
@Injectable()
export class AuthService {
  constructor(
    private usersService: UsersService,
    private jwtService: JwtService,
    private walletsService: WalletsService,
  ) { }

  /**
   * Enregistrer un nouvel utilisateur
   * ✅ Wallet linking MUST NOT happen during registration (security)
   * ✅ Wallet must be linked AFTER login via /auth/wallet/verify
   */
  async register(createUserDto: CreateUserDto) {
    // Vérifier que l'utilisateur n'existe pas déjà
    const existingUser = await this.usersService.findByEmail(
      createUserDto.email,
    );
    if (existingUser) {
      throw new Error('Email already in use');
    }

    // Créer l'utilisateur (wallet linking explicitly not allowed here)
    const user = await this.usersService.create({
      email: createUserDto.email,
      password: createUserDto.password,
      firstName: createUserDto.firstName,
      lastName: createUserDto.lastName,
      bio: createUserDto.bio || '',
      // ✅ walletAddress NOT set during registration - must link after email/password login
    });

    // Générer les tokens
    const { access_token, refresh_token } = await this.generateTokens(user);

    // Sauvegarder le refresh token
    await this.usersService.updateRefreshToken(user._id.toString(), refresh_token);

    return {
      access_token,
      refresh_token,
      user: await this.formatUserResponse(user),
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
      user: await this.formatUserResponse(user),
    };
  }

  /**
   * Rafraîchir le access token avec le refresh token
   * ✅ Validates refresh token signature cryptographically
   */
  async refreshAccessToken(userId: string, refreshToken: string) {
    const user = await this.usersService.findById(userId);

    if (!user || !user.isActive) {
      throw new Error('Invalid refresh token');
    }

    // ✅ SECURITY: Verify refresh token signature before accepting it
    try {
      const decoded = this.jwtService.verify(refreshToken);
      
      // Ensure token belongs to the requesting user
      if (decoded.sub !== userId) {
        throw new Error('Token does not belong to this user');
      }

      // Double-check refresh token in DB matches (defense-in-depth)
      if (user.refreshToken !== refreshToken) {
        throw new Error('Refresh token mismatch');
      }
    } catch (error) {
      throw new Error(`Invalid refresh token: ${error.message}`);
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
  private async formatUserResponse(user: UserDocument) {
    const primaryWallet = await this.walletsService.findPrimaryWallet(user._id.toString());
    return {
      id: user._id.toString(),
      email: user.email,
      firstName: user.firstName,
      lastName: user.lastName,
      role: user.role,
      bio: user.bio,
      walletAddress: primaryWallet?.address || null,
    };
  }

  /**
   * Générer un nonce pour l'authentification Web3
   * Le wallet doit déjà être lié à un compte existant
   */
  async generateNonce(walletAddress: string) {
    const { nonce, wallet } = await this.walletsService.generateLoginNonce(walletAddress);

    return {
      nonce,
      walletAddress: wallet.address,
    };
  }

  /**
   * Vérifier la signature Web3 (SIWE) et authentifier l'utilisateur
   * ✅ ATOMIC NONCE VALIDATION: Uses atomic operation to verify and invalidate nonce
   */
  async verifyWeb3Signature(message: string, signature: string) {
    try {
      const wallet = await this.walletsService.verifyLoginSignature(message, signature);
      const user = await this.usersService.findById(wallet.userId.toString());

      if (!user) {
        throw new Error('User not found for this wallet');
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
        user: await this.formatUserResponse(user),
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