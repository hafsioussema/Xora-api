import { Controller, Get, Query, Res } from '@nestjs/common';
import { ApiOperation, ApiQuery, ApiTags } from '@nestjs/swagger';
import { Response } from 'express';

const IPFS_GATEWAYS = [
    'https://nftstorage.link/ipfs/',
    'https://cloudflare-ipfs.com/ipfs/',
    'https://dweb.link/ipfs/',
    'https://ipfs.io/ipfs/',
];

// Domains whose images we proxy directly (non-IPFS)
const ALLOWED_DIRECT = [
    'seadn.io', 'i.seadn.io', 'lh3.googleusercontent.com',
    'opensea.io', 'magiceden.io', 'cdn.magiceden.io',
    'ui-avatars.com', 'mirrornode.hedera.com',
    'gateway.pinata.cloud', 'nftstorage.link',
    'cloudflare-ipfs.com', 'ipfs.io', 'dweb.link',
];

// Domains known to block or timeout from server — skip direct proxy and use placeholder
const BLOCKED_DOMAINS = [
    'metadata.degods.com', 'arweave.net', 'famousfoxes.com',
    'claynosaurz.com', 'metadata.y00ts.com',
    'smb-imgs.fra1.cdn.', 'bafybei',
];

function isBlocked(url: string): boolean {
    return BLOCKED_DOMAINS.some(d => url.includes(d));
}

function resolveUrls(rawUrl: string): string[] {
    const url = decodeURIComponent(rawUrl);
    if (!url) return [];

    // IPFS URL — try all gateways
    if (url.startsWith('ipfs://')) {
        const cid = url.slice(7);
        return IPFS_GATEWAYS.map(gw => gw + cid);
    }

    // URL containing /ipfs/ path
    const ipfsMatch = url.match(/\/ipfs\/(.+)/);
    if (ipfsMatch) {
        const cid = ipfsMatch[1];
        return IPFS_GATEWAYS.map(gw => gw + cid);
    }

    return [url];
}

function fallbackSvg(name: string): Buffer {
    // Two-letter abbreviation from name (strip token numbers)
    const clean = name.replace(/#\d+/g, '').replace(/\[.*?\]/g, '').trim();
    const letters = clean
        .split(/\s+/)
        .filter(Boolean)
        .slice(0, 2)
        .map(w => w[0]?.toUpperCase() || '')
        .join('');

    const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="400" height="400" viewBox="0 0 400 400">
  <rect width="400" height="400" fill="#1a1a2e"/>
  <text x="200" y="220" text-anchor="middle" dominant-baseline="middle"
    font-family="system-ui,sans-serif" font-size="120" font-weight="800"
    fill="#8b5cf6" opacity="0.85">${letters || 'NFT'}</text>
</svg>`;
    return Buffer.from(svg, 'utf-8');
}

@ApiTags('Marketplace')
@Controller('marketplace')
export class ImageProxyController {

    @Get('img')
    @ApiOperation({ summary: 'Proxy NFT images server-side to bypass CORS and IPFS issues' })
    @ApiQuery({ name: 'url', required: true })
    async proxyImage(
        @Query('url') rawUrl: string,
        @Res() res: Response,
    ) {
        if (!rawUrl) {
            return res.status(400).send('url is required');
        }

        const decoded = decodeURIComponent(rawUrl);

        // If domain is known to block server requests, return styled SVG immediately
        if (isBlocked(decoded)) {
            const name = decoded.split('/').pop()?.split('?')[0] || 'NFT';
            const svg = fallbackSvg(name);
            res.setHeader('Content-Type', 'image/svg+xml');
            res.setHeader('Cache-Control', 'public, max-age=86400');
            res.setHeader('Access-Control-Allow-Origin', '*');
            return res.send(svg);
        }

        // For regular HTTPS CDN/S3 URLs (non-IPFS), redirect the browser to load directly.
        // These load fine in <img> tags but block server-side fetches.
        const isIpfs = decoded.startsWith('ipfs://') || decoded.includes('/ipfs/');
        if (!isIpfs) {
            return res.redirect(302, decoded);
        }

        const candidates = resolveUrls(rawUrl);

        for (const candidate of candidates) {
            // Safety check — don't attempt fetching after response is sent
            if (res.headersSent) return;

            try {
                const fetchRes = await fetch(candidate, {
                    headers: {
                        'User-Agent': 'Mozilla/5.0 (compatible; PromptChain/1.0; +https://promptchain.io)',
                        Accept: 'image/*,*/*;q=0.8',
                    },
                    signal: AbortSignal.timeout(5000),
                });

                if (!fetchRes.ok) continue;

                const contentType = fetchRes.headers.get('content-type') || '';
                if (!contentType.startsWith('image/') && !contentType.startsWith('application/octet')) {
                    continue;
                }

                // Buffer the ENTIRE image before sending anything to the client
                const buffer = Buffer.from(await fetchRes.arrayBuffer());
                if (buffer.length < 100) continue; // Too small — likely an error response

                if (res.headersSent) return;
                res.setHeader('Content-Type', contentType || 'image/jpeg');
                res.setHeader('Content-Length', buffer.length);
                res.setHeader('Cache-Control', 'public, max-age=86400, stale-while-revalidate=604800');
                res.setHeader('Access-Control-Allow-Origin', '*');
                return res.send(buffer);

            } catch (e: any) {
                console.warn(`[ImageProxy] ${candidate.slice(0, 60)}: ${e.message?.slice(0, 50)}`);
                // try next candidate
            }
        }

        // All failed — return SVG placeholder
        if (!res.headersSent) {
            const name = decoded.split('/').pop()?.split('?')[0] || 'NFT';
            const svg = fallbackSvg(name);
            res.setHeader('Content-Type', 'image/svg+xml');
            res.setHeader('Cache-Control', 'public, max-age=3600');
            res.setHeader('Access-Control-Allow-Origin', '*');
            return res.send(svg);
        }
    }
}
