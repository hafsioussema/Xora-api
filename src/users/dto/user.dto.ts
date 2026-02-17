import { ApiProperty, ApiPropertyOptional } from '@nestjs/swagger';
import { IsString, IsEmail, IsNotEmpty, IsOptional, MinLength } from 'class-validator';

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

  // ⚠️ Wallet linking MUST go through /auth/wallet/verify flow
  // ⚠️ walletAddress removed from profile update (security: prevent unauthorized wallet takeover)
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
