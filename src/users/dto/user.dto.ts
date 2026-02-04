/**
 * DTO pour la création d'utilisateur
 */
export class CreateUserDto {
  email: string;
  password: string;
  firstName: string;
  lastName: string;
  bio?: string;
  walletAddress?: string;
}

/**
 * DTO pour la mise à jour du profil utilisateur
 */
export class UpdateUserDto {
  firstName?: string;
  lastName?: string;
  bio?: string;
  walletAddress?: string;
  profilePicture?: string;
}

/**
 * DTO pour le login
 */
export class LoginDto {
  email: string;
  password: string;
}

/**
 * DTO pour la réponse d'authentification
 */
export class AuthResponseDto {
  access_token: string;
  refresh_token: string;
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
  refresh_token: string;
}
