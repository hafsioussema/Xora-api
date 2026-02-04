import { Injectable } from '@nestjs/common';
import { AuthGuard } from '@nestjs/passport';

/**
 * Guard JWT
 * Protège les routes qui nécessitent un token JWT valide
 */
@Injectable()
export class JwtAuthGuard extends AuthGuard('jwt') {}
