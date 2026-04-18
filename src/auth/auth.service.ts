import { Injectable } from '@nestjs/common';
import { JwtService } from '@nestjs/jwt';
import { randomBytes } from 'crypto';
import { SiweMessage } from 'siwe';
import { UsersService } from '../users/users.service';
import { CreateUserDto, LoginDto, Web3VerifyDto } from '../users/dto/user.dto';
import { UserDocument } from '../users/schemas/user.schema';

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
    const createdUser = await this.usersService.create({
      email: createUserDto.email,
      password: createUserDto.password,
      firstName: createUserDto.firstName,
      lastName: createUserDto.lastName,
      bio: createUserDto.bio || '',
    });

    const baseUser = await this.usersService.incrementSessionCount(createdUser._id.toString()) || createdUser;
    const user = await this.usersService.grantDailyPctBonusIfDue(baseUser._id.toString()) || baseUser;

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

    // Incrémenter la session de connexion de manière atomique
    const sessionUserBase = await this.usersService.incrementSessionCount(user._id.toString()) || user;
    const sessionUser = await this.usersService.grantDailyPctBonusIfDue(sessionUserBase._id.toString()) || sessionUserBase;

    // Générer les tokens
    const { access_token, refresh_token } = await this.generateTokens(sessionUser);

    // Sauvegarder le refresh token
    await this.usersService.updateRefreshToken(sessionUser._id.toString(), refresh_token);

    return {
      access_token,
      refresh_token,
      user: await this.formatUserResponse(sessionUser),
    };
  }

  /**
   * Générer un nonce wallet après provisioning minimal de l’utilisateur.
   */
  async getWalletNonce(walletAddress: string) {
    const normalizedWallet = walletAddress.toLowerCase();
    const { user } = await this.usersService.findOrCreateByWallet(normalizedWallet);
    const nonce = randomBytes(16).toString('hex');
    const expiresAt = new Date(Date.now() + 10 * 60 * 1000);

    await this.usersService.updateNonce(normalizedWallet, nonce, expiresAt);

    return {
      nonce,
      walletAddress: user.walletAddress || normalizedWallet,
    };
  }

  /**
   * Vérifier la signature SIWE et finaliser le lien wallet.
   */
  async verifyWallet(verifyDto: Web3VerifyDto) {
    const siweMessage = new SiweMessage(verifyDto.message);
    const verification = await siweMessage.verify({
      signature: verifyDto.signature,
      domain: siweMessage.domain,
      nonce: siweMessage.nonce,
    });

    if (!verification.success) {
      throw new Error('Invalid wallet signature');
    }

    const walletAddress = siweMessage.address.toLowerCase();
    const nonce = siweMessage.nonce;
    if (!nonce) {
      throw new Error('Wallet nonce missing');
    }

    await this.usersService.validateAndInvalidateNonce(walletAddress, nonce);
    const { user: walletUser } = await this.usersService.findOrCreateByWallet(walletAddress);
    const sessionUserBase = await this.usersService.incrementSessionCount(walletUser._id.toString()) || walletUser;
    const user = await this.usersService.grantDailyPctBonusIfDue(sessionUserBase._id.toString()) || sessionUserBase;
    void this.usersService.scheduleWalletAnalysis(walletAddress);

    return {
      success: true,
      message: 'Wallet connected successfully',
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
  private formatUserResponse(user: UserDocument) {
    return {
      id: user._id.toString(),
      email: user.email,
      firstName: user.firstName,
      lastName: user.lastName,
      role: user.role,
      bio: user.bio,
      walletAddress: user.walletAddress || null,
      credits: user.credits,
      traderLevel: user.traderLevel,
      preferredMarkets: user.preferredMarkets,
      riskTolerance: user.riskTolerance,
      onboardingComplete: user.onboardingComplete,
      sessionCount: user.sessionCount,
      sandboxTradeCount: user.sandboxTradeCount,
      pctBalance: user.pctBalance,
      lastPctGrantAt: user.lastPctGrantAt,
    };
  }

  /**
   * Effectuer un logout (invalider le refresh token côté serveur)
   */
  async logout(userId: string) {
    await this.usersService.updateRefreshToken(userId, null);
    return { message: 'Déconnexion réussie' };
  }

  /**
   * Délier un wallet du compte utilisateur.
   */
  async disconnectWallet(userId: string) {
    await this.usersService.unlinkWallet(userId);
    return { success: true, message: 'Wallet disconnected successfully' };
  }

}