import { Injectable } from '@nestjs/common';
import { PassportStrategy } from '@nestjs/passport';
import { Strategy, ExtractJwt } from 'passport-jwt';
import { ConfigService } from '@nestjs/config';

/**
 * Stratégie JWT Passport
 * Valide les tokens JWT dans les requêtes
 */
@Injectable()
export class JwtStrategy extends PassportStrategy(Strategy) {
  constructor(private configService: ConfigService) {
    const jwtSecret = configService.get<string>('JWT_SECRET') || process.env.JWT_SECRET || 'your-secret-key';
    console.log(`[JWT Strategy] Secret configuré: ${jwtSecret ? '✓ Défini' : '✗ Non défini'}`);
    
    super({
      jwtFromRequest: ExtractJwt.fromAuthHeaderAsBearerToken(),
      ignoreExpiration: false,
      secretOrKey: jwtSecret,
    });
  }

  /**
   * Valider le payload du JWT
   */
  async validate(payload: any) {
    return { 
      userId: payload.sub || payload.userId, 
      email: payload.email, 
      role: payload.role 
    };
  }
}
