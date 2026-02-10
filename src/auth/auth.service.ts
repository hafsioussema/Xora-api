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
   * Le wallet doit déjà être lié à un compte existant
   */
  async generateNonce(walletAddress: string) {
    const normalizedWallet = walletAddress.toLowerCase();

    // Vérifier que ce wallet existe et est lié à un utilisateur
    const existingUser = await this.usersService.findByWalletAddress(normalizedWallet);
    if (!existingUser) {
      throw new Error('Wallet not linked to any account. Please create an account first and link your wallet.');
    }

    // Générer un nonce aléatoire
    const nonce = randomBytes(16).toString('hex');
    
    // Définir l'expiration du nonce (10 minutes)
    const expiresAt = new Date(Date.now() + 10 * 60 * 1000);

    // Mettre à jour le nonce pour cet utilisateur
    await this.usersService.updateNonce(normalizedWallet, nonce, expiresAt);

    return {
      nonce,
      walletAddress: normalizedWallet,
    };
  }

  /**
   * Vérifier la signature Web3 (SIWE) et authentifier l'utilisateur
   * ✅ ATOMIC NONCE VALIDATION: Uses atomic operation to verify and invalidate nonce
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

      // ✅ ATOMIC: Verify nonce and invalidate in single DB operation (prevents replay)
      const user = await this.usersService.validateAndInvalidateNonce(
        walletAddress,
        siweMessage.nonce
      );
      
      if (!user) {
        throw new Error('Wallet not linked to any account. Please create an account first and link your wallet.');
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

  /**
   * Générer un nonce pour la liaison de wallet (endpoint authentifié)
   * L'utilisateur doit être connecté pour lier son wallet
   */
  async generateWalletLinkNonce(walletAddress: string, userId?: string) {
    const normalizedWallet = walletAddress.toLowerCase();

    if (userId) {
      // Vérifier si ce wallet est déjà lié à un autre utilisateur
      const existingUser = await this.usersService.findByWalletAddress(normalizedWallet);
      if (existingUser && existingUser._id.toString() !== userId) {
        throw new Error('Wallet already linked to another account');
      }
    }

    // Générer un nonce aléatoire
    const nonce = randomBytes(16).toString('hex');
    
    // Définir l'expiration du nonce (10 minutes)
    const expiresAt = new Date(Date.now() + 10 * 60 * 1000);

    // Pour la liaison, on utilise une recherche directe pour mettre à jour sans upsert
    const user = await this.usersService.findById(userId);
    if (!user) {
      throw new Error('User not found');
    }

    // Mettre à jour le nonce pour cet utilisateur spécifique
    const updated = await this.usersService.updateProfile(
      userId,
      {
        nonce,
        nonceExpiresAt: expiresAt,
      } as any,
    );

    return {
      nonce,
      walletAddress: normalizedWallet,
    };
  }

  /**
   * Vérifier la signature Web3 pour lier le wallet à un compte existant
   * Requiert une authentification JWT
   * ✅ ATOMIC NONCE VALIDATION: Uses atomic operation to verify and invalidate nonce
   */
  async verifyWalletLinkSignature(
    userId: string,
    message: string,
    signature: string,
  ) {
    try {
      // Parser le message SIWE
      const siweMessage = new SiweMessage(message);
      
      // Vérifier la signature
      const fields = await siweMessage.verify({ signature });

      if (!fields.success) {
        throw new Error('Invalid signature');
      }

      const walletAddress = siweMessage.address.toLowerCase();

      // Récupérer l'utilisateur authentifié
      const user = await this.usersService.findById(userId);
      if (!user) {
        throw new Error('User not found');
      }

      // ✅ ATOMIC: Verify nonce matches AND is not expired AND invalidate in single DB operation
      await this.usersService.validateAndInvalidateNonceByUserId(
        userId,
        siweMessage.nonce
      );

      // Vérifier que le wallet n'est pas déjà utilisé
      const existingUser = await this.usersService.findByWalletAddress(walletAddress);
      if (existingUser && existingUser._id.toString() !== userId) {
        throw new Error('Wallet already linked to another account');
      }

      // Lier le wallet à l'utilisateur
      const updatedUser = await this.usersService.linkWalletToUser(userId, walletAddress);

      return {
        success: true,
        user: this.formatUserResponse(updatedUser),
        message: 'Wallet successfully linked to account',
      };
    } catch (error) {
      throw new Error(`Wallet link verification failed: ${error.message}`);
    }
  }

  /**
   * Délier un wallet d'un compte utilisateur
   * Requiert une authentification JWT
   */
  async unlinkWallet(userId: string) {
    try {
      const user = await this.usersService.findById(userId);
      if (!user) {
        throw new Error('User not found');
      }

      if (!user.walletAddress) {
        throw new Error('No wallet linked to this account');
      }

      // Délier le wallet
      const updatedUser = await this.usersService.unlinkWallet(userId);

      return {
        success: true,
        user: this.formatUserResponse(updatedUser),
        message: 'Wallet successfully unlinked from account',
      };
    } catch (error) {
      throw new Error(`Wallet unlink failed: ${error.message}`);
    }
  }
}