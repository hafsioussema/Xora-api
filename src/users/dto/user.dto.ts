import { ApiProperty, ApiPropertyOptional } from '@nestjs/swagger';

/**
 * DTO pour la création d'utilisateur
 */
export class CreateUserDto {
  @ApiProperty({
    description: 'Adresse email unique de l\'utilisateur',
    example: 'user@example.com',
  })
  email: string;

  @ApiProperty({
    description: 'Mot de passe sécurisé (minimum 8 caractères)',
    example: 'SecurePassword123!',
  })
  password: string;

  @ApiProperty({
    description: 'Prénom de l\'utilisateur',
    example: 'John',
  })
  firstName: string;

  @ApiProperty({
    description: 'Nom de famille de l\'utilisateur',
    example: 'Doe',
  })
  lastName: string;

  @ApiPropertyOptional({
    description: 'Biographie ou description personnelle',
    example: 'Développeur passionné',
  })
  bio?: string;

  @ApiPropertyOptional({
    description: 'Adresse portefeuille Ethereum (Web3)',
    example: '0x1234567890abcdef1234567890abcdef12345678',
  })
  walletAddress?: string;
}

/**
 * DTO pour la mise à jour du profil utilisateur
 */
export class UpdateUserDto {
  @ApiPropertyOptional({
    description: 'Prénom à mettre à jour',
    example: 'Jane',
  })
  firstName?: string;

  @ApiPropertyOptional({
    description: 'Nom de famille à mettre à jour',
    example: 'Smith',
  })
  lastName?: string;

  @ApiPropertyOptional({
    description: 'Biographie à mettre à jour',
    example: 'Développeuse full-stack',
  })
  bio?: string;

  @ApiPropertyOptional({
    description: 'Adresse portefeuille à mettre à jour',
    example: '0xabcdefabcdefabcdefabcdefabcdefabcdefabcd',
  })
  walletAddress?: string;

  @ApiPropertyOptional({
    description: 'URL de la photo de profil',
    example: 'https://example.com/profile.jpg',
  })
  profilePicture?: string;
}

/**
 * DTO pour le login
 */
export class LoginDto {
  @ApiProperty({
    description: 'Adresse email de l\'utilisateur',
    example: 'user@example.com',
  })
  email: string;

  @ApiProperty({
    description: 'Mot de passe de l\'utilisateur',
    example: 'SecurePassword123!',
  })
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
