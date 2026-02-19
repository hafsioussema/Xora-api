import { Injectable, ExecutionContext } from '@nestjs/common';
import { AuthGuard } from '@nestjs/passport';

/**
 * Optional JWT Auth Guard
 * Attempts to validate the JWT token if present.
 * - If valid → populates req.user with the decoded payload
 * - If invalid/missing → allows the request through with req.user = undefined
 * Never throws 401 — used for endpoints that work for both guests and authenticated users.
 */
@Injectable()
export class OptionalJwtAuthGuard extends AuthGuard('jwt') {
    canActivate(context: ExecutionContext) {
        // Call the parent canActivate which triggers Passport JWT validation
        return super.canActivate(context);
    }

    // Override handleRequest to never throw on auth failure
    handleRequest(err: any, user: any) {
        // If there's an error or no user, just return undefined instead of throwing
        return user || undefined;
    }
}
