import { ApiProperty, ApiPropertyOptional } from '@nestjs/swagger';
import { IsString, IsEmail, IsNotEmpty, IsOptional, MinLength, IsArray, IsBoolean, IsNumber, IsObject, IsIn } from 'class-validator';

const ALLOWED_NOTIFICATION_CHANNELS = ['in_app', 'email', 'sms', 'push', 'telegram', 'webhook'] as const;

/**
 * DTO pour la création d'utilisateur
 */
export class CreateUserDto {
  @ApiProperty({
    description: 'Adresse email unique de l\'utilisateur',
    example: 'user@example.com',
  })
  @IsEmail()
  @IsNotEmpty()
  email: string;

  @ApiProperty({
    description: 'Mot de passe sécurisé (minimum 8 caractères)',
    example: 'SecurePassword123!',
  })
  @IsString()
  @IsNotEmpty()
  @MinLength(8)
  password: string;

  @ApiProperty({
    description: 'Prénom de l\'utilisateur',
    example: 'John',
  })
  @IsString()
  @IsNotEmpty()
  firstName: string;

  @ApiProperty({
    description: 'Nom de famille de l\'utilisateur',
    example: 'Doe',
  })
  @IsString()
  @IsNotEmpty()
  lastName: string;

  @ApiPropertyOptional({
    description: 'Biographie ou description personnelle',
    example: 'Développeur passionné',
  })
  @IsString()
  @IsOptional()
  bio?: string;

  // ⚠️ Wallet linking MUST go through /auth/wallet/verify flow
  // ⚠️ walletAddress removed from registration (security: no unverified wallet hijacking)
}

/**
 * DTO pour la mise à jour du profil utilisateur
 */
export class UpdateUserDto {
  @ApiPropertyOptional({
    description: 'Prénom à mettre à jour',
    example: 'Jane',
  })
  @IsString()
  @IsOptional()
  firstName?: string;

  @ApiPropertyOptional({
    description: 'Email de l\'utilisateur',
    example: 'user@example.com',
  })
  @IsString()
  @IsOptional()
  email?: string;

  @ApiPropertyOptional({
    description: 'Mot de passe (sera hashé)',
    example: 'newpassword123',
  })
  @IsString()
  @IsOptional()
  password?: string;

  @ApiPropertyOptional({
    description: 'Nom de famille à mettre à jour',
    example: 'Smith',
  })
  @IsString()
  @IsOptional()
  lastName?: string;

  @ApiPropertyOptional({
    description: 'Biographie à mettre à jour',
    example: 'Développeuse full-stack',
  })
  @IsString()
  @IsOptional()
  bio?: string;

  @ApiPropertyOptional({
    description: 'URL de la photo de profil',
    example: 'https://example.com/profile.jpg',
  })
  @IsString()
  @IsOptional()
  profilePicture?: string;

  // ── Trader Profile (BF-02) ────────────────────────────────

  @ApiPropertyOptional({
    description: 'Trader experience level',
    enum: ['beginner', 'intermediate', 'expert'],
    example: 'intermediate',
  })
  @IsString()
  @IsOptional()
  traderLevel?: string;

  @ApiPropertyOptional({
    description: 'Preferred markets to trade',
    example: ['crypto', 'forex'],
    type: [String],
  })
  @IsArray()
  @IsOptional()
  preferredMarkets?: string[];

  @ApiPropertyOptional({
    description: 'Risk tolerance preference',
    enum: ['conservative', 'medium', 'aggressive'],
    example: 'medium',
  })
  @IsString()
  @IsOptional()
  riskTolerance?: string;

  @ApiPropertyOptional({
    description: 'Whether the user has completed onboarding',
    example: true,
  })
  @IsBoolean()
  @IsOptional()
  onboardingComplete?: boolean;

  @ApiPropertyOptional({
    description: 'Preferred fiat display currency',
    enum: ['USD', 'EUR', 'GBP', 'JPY', 'CAD', 'CHF'],
    example: 'USD',
  })
  @IsString()
  @IsIn(['USD', 'EUR', 'GBP', 'JPY', 'CAD', 'CHF'])
  @IsOptional()
  currency?: string;

  @ApiPropertyOptional({
    description: 'User timezone (IANA format)',
    example: 'Europe/Paris',
  })
  @IsString()
  @IsOptional()
  timezone?: string;

  @ApiPropertyOptional({
    description: 'User locale (BCP 47 format)',
    example: 'fr-FR',
  })
  @IsString()
  @IsOptional()
  locale?: string;

  @ApiPropertyOptional({
    description: 'Enabled notification channels',
    type: [String],
    example: ['in_app', 'email', 'webhook'],
  })
  @IsArray()
  @IsIn(ALLOWED_NOTIFICATION_CHANNELS, { each: true })
  @IsOptional()
  notificationChannels?: string[];

  @ApiPropertyOptional({
    description: 'Per-channel notification preferences',
    type: Object,
    example: {
      in_app: { enabled: true, granularity: 'important' },
      email: { enabled: true, digestFrequency: 'daily' },
      telegram: { enabled: false, handle: '@my_trader_bot' },
      webhook: { enabled: true, url: 'https://example.com/hooks/trading', secret: 'optional-shared-secret' },
    },
  })
  @IsObject()
  @IsOptional()
  notificationSettings?: Record<string, any>;

  // ⚠️ Wallet linking MUST go through /auth/wallet/verify flow
  // ⚠️ walletAddress removed from profile update (security: prevent unauthorized wallet takeover)
}

export class LinkHederaWalletDto {
  @ApiProperty({
    description: 'Hedera account id (HashPack) to link to the authenticated user',
    example: '0.0.123456',
  })
  @IsString()
  @IsNotEmpty()
  accountId: string;

  @ApiPropertyOptional({
    description: 'Hedera network for the account id',
    example: 'testnet',
  })
  @IsString()
  @IsIn(['mainnet', 'testnet', 'previewnet'])
  @IsOptional()
  network?: 'mainnet' | 'testnet' | 'previewnet';
}

/**
 * DTO pour le login
 */
export class LoginDto {
  @ApiProperty({
    description: 'Adresse email de l\'utilisateur',
    example: 'user@example.com',
  })
  @IsEmail()
  @IsNotEmpty()
  email: string;

  @ApiProperty({
    description: 'Mot de passe de l\'utilisateur',
    example: 'SecurePassword123!',
  })
  @IsString()
  @IsNotEmpty()
  password: string;
}

/**
 * DTO pour la réponse d'authentification
 */
export class AuthResponseDto {
  @ApiProperty({
    description: 'Token JWT pour accéder aux endpoints protégés',
    example: 'eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9...',
  })
  access_token: string;

  @ApiProperty({
    description: 'Token de rafraîchissement pour obtenir un nouvel access_token',
    example: 'eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9...',
  })
  refresh_token: string;

  @ApiProperty({
    description: 'Informations utilisateur',
    type: Object,
  })
  user: {
    id: string;
    email: string;
    firstName: string;
    lastName: string;
    role: string;
  };
}

/**
 * DTO pour le refresh token
 */
export class RefreshTokenDto {
  @ApiProperty({
    description: 'Token de rafraîchissement pour obtenir un nouvel access_token',
    example: 'eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9...',
  })
  refresh_token: string;
}

/**
 * DTO pour la requête de nonce Web3
 */
export class Web3NonceRequestDto {
  @ApiProperty({
    description: 'Adresse du wallet Hedera',
    example: '0x742d35Cc6634C0532925a3b844Bc9e7595f0bEb',
  })
  walletAddress: string;
}

/**
 * DTO pour la réponse de nonce Web3
 */
export class Web3NonceResponseDto {
  @ApiProperty({
    description: 'Nonce unique à signer avec le wallet',
    example: 'a1b2c3d4e5f6g7h8i9j0',
  })
  nonce: string;

  @ApiProperty({
    description: 'Adresse du wallet',
    example: '0x742d35Cc6634C0532925a3b844Bc9e7595f0bEb',
  })
  walletAddress: string;
}

/**
 * DTO pour la vérification de la signature Web3
 */
export class Web3VerifyDto {
  @ApiProperty({
    description: 'Message SIWE signé complet',
    example: 'localhost wants you to sign in with your Hedera account...',
  })
  @IsString()
  @IsNotEmpty()
  message: string;

  @ApiProperty({
    description: 'Signature du message par le wallet',
    example: '0x...',
  })
  @IsString()
  @IsNotEmpty()
  signature: string;

  @ApiPropertyOptional({
    description: 'Clé publique secp256k1 pour HashPack via WalletConnect (optionnelle)',
    example: 'A3x...',
  })
  @IsString()
  @IsOptional()
  publicKey?: string;
}

/**
 * DTO interne: détails d'analyse wallet pushés par le service Python.
 */
export class WalletAnalysisDetailsDto {
  @ApiProperty({ example: '2026-04-10T10:15:30.000Z' })
  @IsString()
  analyzedAt: string;

  @ApiProperty({ example: 245 })
  @IsNumber()
  txCount: number;

  @ApiProperty({ type: [String], example: ['defi', 'stablecoins'] })
  @IsArray()
  defiProtocols: string[];

  @ApiProperty({ example: 12 })
  @IsNumber()
  tokenDiversity: number;

  @ApiProperty({ example: 23540.35 })
  @IsNumber()
  totalVolumeUsd: number;

  @ApiProperty({ example: 34 })
  @IsNumber()
  walletAgeMonths: number;

  @ApiProperty({ example: 'hedera_mirror_node' })
  @IsString()
  source: string;

  @ApiPropertyOptional({
    description: 'Confidence score from analyzer (0 to 1)',
    example: 0.82,
  })
  @IsNumber()
  @IsOptional()
  confidence?: number;
}

/**
 * DTO interne: synchronisation profil trader depuis l'analyse wallet Python.
 */
export class InternalWalletProfileSyncDto {
  @ApiProperty({ example: '0x742d35cc6634c0532925a3b844bc9e7595f0beb' })
  @IsString()
  @IsNotEmpty()
  walletAddress: string;

  @ApiProperty({ enum: ['beginner', 'intermediate', 'expert'], example: 'intermediate' })
  @IsString()
  traderLevel: string;

  @ApiProperty({ type: [String], example: ['crypto', 'defi'] })
  @IsArray()
  preferredMarkets: string[];

  @ApiProperty({ enum: ['conservative', 'medium', 'aggressive'], example: 'medium' })
  @IsString()
  riskTolerance: string;

  @ApiProperty({ type: WalletAnalysisDetailsDto })
  @IsObject()
  walletAnalysis: WalletAnalysisDetailsDto;
}

/**
 * DTO interne: recalibrage profil trader depuis comportement sandbox.
 */
export class InternalBehaviorProfileSyncDto {
  @ApiProperty({ example: '67f6a6c4f3c2d7a7f5f86d9a' })
  @IsString()
  @IsNotEmpty()
  userId: string;

  @ApiProperty({ example: 10 })
  @IsNumber()
  sandboxTradeCount: number;

  @ApiProperty({ enum: ['beginner', 'intermediate', 'expert'], example: 'intermediate' })
  @IsString()
  traderLevel: string;

  @ApiProperty({ type: [String], example: ['crypto', 'defi'] })
  @IsArray()
  preferredMarkets: string[];

  @ApiProperty({ enum: ['conservative', 'medium', 'aggressive'], example: 'medium' })
  @IsString()
  riskTolerance: string;

  @ApiProperty({
    example: {
      analyzedAt: '2026-04-10T12:30:00.000Z',
      source: 'sandbox_behavior_enricher',
      symbolDiversity: 3,
      winRate: 0.56,
      avgPositionPct: 9.4,
      sellTrades: 6,
    },
  })
  @IsObject()
  behaviorProfile: {
    analyzedAt: string;
    source: string;
    symbolDiversity: number;
    winRate: number;
    avgPositionPct: number;
    sellTrades: number;
  };
}
