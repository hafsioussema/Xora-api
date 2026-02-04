import { Injectable } from '@nestjs/common';
import { AuthGuard } from '@nestjs/passport';

/**
 * Guard Local
 * Protège les routes de login avec validation Email/Mot de passe
 */
@Injectable()
export class LocalAuthGuard extends AuthGuard('local') {}
