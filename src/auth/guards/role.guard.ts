import {
  Injectable,
  CanActivate,
  ExecutionContext,
  ForbiddenException,
} from '@nestjs/common';
import { UserRole } from '../../users/schemas/user.schema';

/**
 * Guard pour les rôles
 * Permet de protéger les routes selon le rôle de l'utilisateur
 */
@Injectable()
export class RoleGuard implements CanActivate {
  constructor(private allowedRoles: UserRole[]) {}

  canActivate(context: ExecutionContext): boolean {
    const request = context.switchToHttp().getRequest();
    const user = request.user;

    if (!user || !this.allowedRoles.includes(user.role)) {
      throw new ForbiddenException(
        'Vous n\'avez pas les permissions pour accéder à cette ressource',
      );
    }

    return true;
  }
}

/**
 * Factory pour créer des guards de rôle
 */
export function Roles(...roles: UserRole[]) {
  return (target: any, key?: string, descriptor?: PropertyDescriptor) => {
    const guard = new RoleGuard(roles);
    // À implémenter avec décorateur personnalisé
  };
}
