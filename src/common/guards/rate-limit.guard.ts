import { Injectable, CanActivate, ExecutionContext, HttpException, HttpStatus } from '@nestjs/common';
import { RateLimiterMemory } from 'rate-limiter-flexible';

/**
 * Rate limiting guard for API endpoints
 * Prevents abuse of prediction APIs
 */
@Injectable()
export class RateLimitGuard implements CanActivate {
    // Rate limiter: 100 requests per minute per API key
    private limiter = new RateLimiterMemory({
        keyPrefix: 'teachable_api',
        points: 100, // 100 requests
        duration: 60, // per minute
    });

    // Burst limiter for WebSocket-like streaming: 30 requests per second
    private burstLimiter = new RateLimiterMemory({
        keyPrefix: 'teachable_burst',
        points: 30,
        duration: 1,
    });

    async canActivate(context: ExecutionContext): Promise<boolean> {
        const request = context.switchToHttp().getRequest();
        const apiKey = request.headers['x-api-key'];

        if (!apiKey) {
            throw new HttpException('API key required', HttpStatus.UNAUTHORIZED);
        }

        try {
            // Check both rate limits
            await Promise.all([
                this.limiter.consume(apiKey),
                this.burstLimiter.consume(apiKey),
            ]);
            
            return true;
        } catch (rejRes) {
            throw new HttpException(
                'Rate limit exceeded. Maximum 100 requests per minute, 30 per second.',
                HttpStatus.TOO_MANY_REQUESTS,
            );
        }
    }
}

/**
 * Batch rate limiter - allows larger batches but limits total requests
 */
@Injectable()
export class BatchRateLimitGuard implements CanActivate {
    private limiter = new RateLimiterMemory({
        keyPrefix: 'teachable_batch',
        points: 10, // 10 batch requests per minute
        duration: 60,
    });

    async canActivate(context: ExecutionContext): Promise<boolean> {
        const request = context.switchToHttp().getRequest();
        const apiKey = request.headers['x-api-key'];

        if (!apiKey) {
            throw new HttpException('API key required', HttpStatus.UNAUTHORIZED);
        }

        try {
            await this.limiter.consume(apiKey);
            return true;
        } catch (rejRes) {
            throw new HttpException(
                'Batch rate limit exceeded. Maximum 10 batch requests per minute.',
                HttpStatus.TOO_MANY_REQUESTS,
            );
        }
    }
}
