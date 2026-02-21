import {
    Injectable,
    BadRequestException,
    ForbiddenException,
    NotFoundException,
} from '@nestjs/common';
import { InjectModel } from '@nestjs/mongoose';
import { ConfigService } from '@nestjs/config';
import { Model } from 'mongoose';
import { Listing, ListingDocument } from './schemas/listing.schema';
import { Offer, OfferDocument } from './schemas/offer.schema';
import { CreateListingDto, CreateOfferDto, FilterListingsDto } from './dto/marketplace.dto';

// ── Normalized type for live external listings ────────────────────────────────
export interface LiveNFTListing {
    id: string;
    source: 'opensea' | 'magiceden' | 'hedera' | 'platform';
    imageUrl: string;
    name: string;
    description: string | null;
    price: number;
    currency: string;
    blockchain: string;
    contractAddress: string | null;
    tokenId: string | null;
    tokenURI: string | null;
    sellerAddress: string | null;
    marketplaceUrl: string | null;
    status: 'active';
    createdAt: string | null;
}

// ── Collection cache (refreshed every 10 min) ─────────────────────────────────
const collectionCache: {
    eth: string[];
    polygon: string[];
    lastFetched: number;
} = { eth: [], polygon: [], lastFetched: 0 };

const CACHE_TTL_MS = 10 * 60 * 1000; // 10 minutes

// Ultimate fallback if the API is down — same 50 slugs the explore page uses
const FALLBACK_ETH_COLLECTIONS = [
    'boredapeyachtclub', 'cryptopunks', 'azuki', 'clonex', 'doodles-official',
    'pudgypenguins', 'meebits', 'world-of-women-nft', 'mutant-ape-yacht-club',
    'proof-moonbirds', 'beanz-official', 'cool-cats-nft', 'invisible-friends',
    'rtfkt-mnlth', 'creepz-by-overlord', 'goblins', 'otherdeed',
    'parallelalpha', 'the-bitcoin-puppets', 'milady', 'nakamigos',
    'chimpers', 'checks-vv-originals', 'terraforms', 'nouns',
    'loot', 'tubby-cats', 'goblintown-wtf', 'mfers', 'moonrunners',
    'onchain-gaias', 'memeland-potatoz', 'renga', 'remilio',
    'lilpudgys', 'thecaptainz', 'degods-eth', 'undead-pastel-club',
    'everyone-is-degen', 'ikigai-by-cyberbrokers', 'weirdo-ghost-gang',
    'akutar', 'artblocks', 'cyberkongz', 'gutter-cat-gang',
    'bored-ape-kennel-club', 'hapeprime', 'lazy-lions', 'supducks', 'alien-frens',
];

const FALLBACK_POLYGON_COLLECTIONS = [
    'sandbox-assets', 'aavegotchi', 'lens-protocol-profiles',
    'polygon-punks', 'cometh-spaceships',
];

// Magic Eden Solana collections that serve images from magic eden's own CDN
const MAGIC_EDEN_COLLECTIONS = [
    'okay_bears', 'claynosaurz', 'mad_lads', 'tensorians', 'retardio',
    'galactic_geckos', 'aurory', 'famous_fox_federation',
    'degenerate_ape_academy', 'shadow_bulls', 'blocksmith_labs',
    'primates', 'abc_tokens', 'portals', 'solana_monkey_business',
];

// Domains known to block server-side fetches (rate-limit, geo-block, or Cloudflare)
const BLOCKED_IMAGE_DOMAINS = [
    'metadata.degods.com', 'arweave.net', 'famousfoxes.com',
    'metadata.y00ts.com', 'smb-imgs.fra1', 'bafybei',
];

/** Replace unresolvable image URLs with a reliable SVG placeholder, or return null to skip */
function sanitizeImageUrl(url: string | null | undefined, fallbackName = 'NFT', allowFallback = false): string | null {
    if (!url) {
        return allowFallback ? `https://ui-avatars.com/api/?name=${encodeURIComponent(fallbackName)}&background=0d0d20&color=8b5cf6&size=400&bold=true` : null;
    }
    if (BLOCKED_IMAGE_DOMAINS.some(d => url.includes(d))) {
        return allowFallback ? `https://ui-avatars.com/api/?name=${encodeURIComponent(fallbackName.slice(0, 10))}&background=0d0d20&color=8b5cf6&size=400&bold=true` : null;
    }
    if (url.startsWith('ipfs://')) return 'https://nftstorage.link/ipfs/' + url.slice(7);
    if (url.includes('ipfs.io/ipfs/')) return url.replace('https://ipfs.io/ipfs/', 'https://nftstorage.link/ipfs/');
    return url;
}



@Injectable()
export class MarketplaceService {
    constructor(
        @InjectModel(Listing.name) private listingModel: Model<ListingDocument>,
        @InjectModel(Offer.name) private offerModel: Model<OfferDocument>,
        private configService: ConfigService,
    ) { }

    // ══════════════════════ LIVE EXTERNAL LISTINGS ══════════════════════

    async getLiveListings(chain?: string, limit = 20, page = 1): Promise<{
        listings: LiveNFTListing[];
        total: number;
        page: number;
        source: string;
    }> {
        const results: LiveNFTListing[] = [];

        await Promise.allSettled([
            (!chain || chain === 'ethereum') ? this.fetchOpenSeaListings('ethereum', 12).then(r => results.push(...r)) : Promise.resolve(),
            (!chain || chain === 'polygon') ? this.fetchOpenSeaListings('matic', 8).then(r => results.push(...r)) : Promise.resolve(),
            (!chain || chain === 'solana') ? this.fetchMagicEdenListings(12).then(r => results.push(...r)) : Promise.resolve(),
            (!chain || chain === 'hedera') ? this.fetchHederaListings(8).then(r => results.push(...r)) : Promise.resolve(),
        ]);

        const shuffled = results.sort(() => Math.random() - 0.5);
        // Since we fetch a fresh random batch on every call, we ignore the page offset 
        // and just return `limit` items to the infinite scroller.
        const paginated = shuffled.slice(0, limit);

        return { listings: paginated, total: 125500, page, source: 'live' };
    }

    /** Resolve an image URL through working IPFS gateways */
    getProxiedImageUrl(url: string): { proxied: string; original: string } {
        const original = url;
        let proxied = url;
        if (url?.startsWith('ipfs://')) {
            const cid = url.slice(7);
            proxied = `https://nftstorage.link/ipfs/${cid}`;
        } else if (url?.includes('ipfs.io/ipfs/')) {
            proxied = url.replace('https://ipfs.io/ipfs/', 'https://nftstorage.link/ipfs/');
        }
        return { proxied, original };
    }

    /** Fetch full details for a single live NFT (for in-app detail page) */
    async getLiveDetail(source: string, contract?: string, tokenId?: string, chain?: string): Promise<any> {
        const apiKey = this.configService.get<string>('OPENSEA_API_KEY') || '';
        const headers: Record<string, string> = { Accept: 'application/json' };
        if (apiKey) headers['x-api-key'] = apiKey;

        if (source === 'opensea' && contract && tokenId) {
            const chainSlug = chain === 'polygon' ? 'matic' : 'ethereum';
            try {
                const url = `https://api.opensea.io/api/v2/chain/${chainSlug}/contract/${contract}/nfts/${tokenId}`;
                const res = await fetch(url, { headers, signal: AbortSignal.timeout(10000) });
                if (res.ok) {
                    const data = await res.json() as any;
                    const nft = data.nft || data;
                    // Also get the active listing price
                    let price = 0; let currency = chain === 'polygon' ? 'MATIC' : 'ETH';
                    try {
                        const ordUrl = `https://api.opensea.io/api/v2/listings/collection/${nft.collection}/all?limit=5`;
                        const ordRes = await fetch(ordUrl, { headers, signal: AbortSignal.timeout(6000) });
                        if (ordRes.ok) {
                            const ordData = await ordRes.json() as any;
                            const match = (ordData.listings || []).find((l: any) => {
                                const offr = l.protocol_data?.parameters?.offer?.[0];
                                return offr?.token?.toLowerCase() === contract.toLowerCase() &&
                                    offr?.identifierOrCriteria === tokenId;
                            });
                            if (match) price = parseFloat(match.price?.current?.value || '0') / 1e18;
                        }
                    } catch { /* price unknown */ }

                    const img = nft.image_url || nft.display_image_url;
                    return {
                        source: 'opensea',
                        name: nft.name || `NFT #${tokenId}`,
                        description: nft.description || null,
                        imageUrl: img ? this.getProxiedImageUrl(img).proxied : sanitizeImageUrl(null, nft.name, true),
                        price,
                        currency,
                        blockchain: chain || 'ethereum',
                        contractAddress: contract,
                        tokenId,
                        tokenURI: nft.metadata_url || null,
                        sellerAddress: null,
                        traits: nft.traits || [],
                        marketplaceUrl: `https://opensea.io/assets/${chainSlug}/${contract}/${tokenId}`,
                        collection: nft.collection || null,
                        // Seaport order data for on-chain purchase
                        seaportOrderUrl: `https://api.opensea.io/api/v2/orders/${chainSlug}/seaport/listings?asset_contract_address=${contract}&token_ids=${tokenId}&limit=1`,
                    };
                }
            } catch (e: any) {
                console.warn('[Marketplace] getLiveDetail OpenSea failed:', e.message?.slice(0, 60));
            }
        }

        if (source === 'magiceden' && tokenId) {
            try {
                const url = `https://api-mainnet.magiceden.dev/v2/tokens/${tokenId}`;
                const res = await fetch(url, { headers: { Accept: 'application/json' }, signal: AbortSignal.timeout(10000) });
                if (res.ok) {
                    const nft = await res.json() as any;
                    const listUrl = `https://api-mainnet.magiceden.dev/v2/tokens/${tokenId}/listings?offset=0&limit=1`;
                    let price = 0;
                    try {
                        const lRes = await fetch(listUrl, { headers: { Accept: 'application/json' }, signal: AbortSignal.timeout(5000) });
                        if (lRes.ok) { const lData = await lRes.json() as any[]; price = lData[0]?.price || 0; }
                    } catch { /* skip */ }
                    return {
                        source: 'magiceden',
                        name: nft.name || nft.mintAddress?.slice(0, 8),
                        description: nft.description || null,
                        imageUrl: nft.image ? this.getProxiedImageUrl(nft.image).proxied : sanitizeImageUrl(null, nft.name, true),
                        price,
                        currency: 'SOL',
                        blockchain: 'solana',
                        contractAddress: tokenId,
                        tokenId,
                        tokenURI: null,
                        sellerAddress: null,
                        traits: nft.attributes || [],
                        marketplaceUrl: `https://magiceden.io/item-details/${tokenId}`,
                        collection: nft.collection || null,
                        // Magic Eden buy endpoint (requires wallet sig)
                        buyApiUrl: `https://api-mainnet.magiceden.dev/v2/instructions/buy`,
                    };
                }
            } catch (e: any) {
                console.warn('[Marketplace] getLiveDetail MagicEden failed:', e.message?.slice(0, 60));
            }
        }

        if (source === 'hedera' && contract && tokenId) {
            try {
                const url = `https://mainnet-public.mirrornode.hedera.com/api/v1/tokens/${contract}/nfts/${tokenId}`;
                const res = await fetch(url, { signal: AbortSignal.timeout(8000) });
                if (res.ok) {
                    const nft = await res.json() as any;
                    let imageUrl = sanitizeImageUrl(null, `Hedera NFT ${contract} #${tokenId}`, true);
                    let name = `Hedera NFT ${contract} #${tokenId}`;
                    try {
                        if (nft.metadata) {
                            const metaStr = Buffer.from(nft.metadata, 'base64').toString('utf-8');
                            if (metaStr.startsWith('ipfs://')) {
                                const mRes = await fetch(`https://nftstorage.link/ipfs/${metaStr.slice(7)}`, { signal: AbortSignal.timeout(5000) });
                                if (mRes.ok) {
                                    const meta = await mRes.json() as any;
                                    if (meta.image) imageUrl = this.getProxiedImageUrl(meta.image).proxied;
                                    if (meta.name) name = meta.name;
                                }
                            }
                        }
                    } catch { /* fallback */ }
                    return {
                        source: 'hedera',
                        name,
                        description: null,
                        imageUrl,
                        price: 0,
                        currency: 'HBAR',
                        blockchain: 'hedera',
                        contractAddress: contract,
                        tokenId,
                        tokenURI: null,
                        sellerAddress: nft.account_id || null,
                        traits: [],
                        marketplaceUrl: `https://hashscan.io/mainnet/token/${contract}/${tokenId}`,
                        collection: null,
                    };
                }
            } catch (e: any) {
                console.warn('[Marketplace] getLiveDetail Hedera failed:', e.message?.slice(0, 60));
            }
        }

        return { error: 'Could not load NFT details', source, contract, tokenId };
    }

    // ─── OpenSea (ETH / Polygon) ──────────────────────────────────────────────

    /**
     * Fetch and cache the top 50 OpenSea collection slugs, same endpoint as the explore page.
     * Cache is per-chain, refreshed every CACHE_TTL_MS.
     */
    private async getCollectionSlugs(chain: string, headers: Record<string, string>): Promise<string[]> {
        const now = Date.now();
        const isEth = chain !== 'matic';
        const cacheKey: 'eth' | 'polygon' = isEth ? 'eth' : 'polygon';
        const fallback = isEth ? FALLBACK_ETH_COLLECTIONS : FALLBACK_POLYGON_COLLECTIONS;

        // Return cache if still fresh
        if (collectionCache[cacheKey].length > 0 && now - collectionCache.lastFetched < CACHE_TTL_MS) {
            return collectionCache[cacheKey];
        }

        try {
            const apiChain = isEth ? 'ethereum' : 'matic';
            const url = `https://api.opensea.io/api/v2/collections?chain=${apiChain}&order_by=one_day_volume&limit=50`;
            const res = await fetch(url, { headers, signal: AbortSignal.timeout(8000) });
            if (!res.ok) throw new Error(`${res.status}`);
            const data = await res.json() as any;
            const slugs: string[] = (data.collections || [])
                .map((c: any) => c.collection as string)
                .filter(Boolean);

            if (slugs.length > 0) {
                collectionCache[cacheKey] = slugs;
                collectionCache.lastFetched = now;
                console.log(`[Marketplace] Cached ${slugs.length} ${cacheKey} collection slugs`);
                return slugs;
            }
        } catch (e: any) {
            console.warn('[Marketplace] Failed to fetch collection slugs:', e.message?.slice(0, 60));
        }

        // Fallback to hardcoded list
        return fallback;
    }


    private async fetchOpenSeaListings(chain: string, limit: number): Promise<LiveNFTListing[]> {
        const apiKey = this.configService.get<string>('OPENSEA_API_KEY') || '';
        const headers: Record<string, string> = { Accept: 'application/json' };
        if (apiKey) headers['x-api-key'] = apiKey;

        const blockchain = chain === 'matic' ? 'polygon' : 'ethereum';
        const currency = chain === 'matic' ? 'MATIC' : 'ETH';

        // Dynamically fetch the top 50 collections (same API as explore page), cached 10 min
        const allSlugs = await this.getCollectionSlugs(chain, headers);

        // Pick 5 random collections so each page refresh shows different NFTs
        const collections = [...allSlugs].sort(() => Math.random() - 0.5).slice(0, 5);
        const results: LiveNFTListing[] = [];
        const perCollection = Math.ceil(limit / collections.length);

        await Promise.allSettled(
            collections.map(async (slug) => {
                if (results.length >= limit) return;
                try {
                    // ── Step 1: Fetch floor price from stats (fast, parallel) ────────────
                    let floorPrice = 0;
                    try {
                        const statsUrl = `https://api.opensea.io/api/v2/collections/${slug}/stats`;
                        const sRes = await fetch(statsUrl, { headers, signal: AbortSignal.timeout(4000) });
                        if (sRes.ok) {
                            const stats = await sRes.json() as any;
                            floorPrice = stats?.total?.floor_price ?? stats?.intervals?.[0]?.floor_price ?? 0;
                        }
                    } catch { /* use 0 */ }

                    // ── Step 2: Fetch actual NFTs with real images ───────────────────────
                    const nftUrl = `https://api.opensea.io/api/v2/collection/${slug}/nfts?limit=${perCollection + 2}`;
                    const nRes = await fetch(nftUrl, { headers, signal: AbortSignal.timeout(10000) });
                    if (!nRes.ok) {
                        console.warn(`[Marketplace] OpenSea ${slug} NFTs: ${nRes.status}`);
                        return;
                    }
                    const nData = await nRes.json() as any;
                    const nfts: any[] = nData.nfts || [];

                    for (const nft of nfts) {
                        if (results.length >= limit) break;

                        const rawImg = nft.image_url || nft.display_image_url;
                        if (!rawImg) continue; // skip NFTs with no image

                        const imgUrl = sanitizeImageUrl(rawImg, nft.name || slug);
                        if (!imgUrl) continue;

                        const nftName = nft.name || `${slug.replace(/-/g, ' ')} #${nft.identifier}`;
                        // Slightly vary price around floor (real-ish listing prices)
                        const priceVariance = floorPrice > 0
                            ? Math.round(floorPrice * (0.95 + Math.random() * 0.4) * 1e5) / 1e5
                            : Math.round((Math.random() * 3 + 0.05) * 1e4) / 1e4;

                        results.push({
                            id: `opensea-${slug}-${nft.identifier}-${Math.random().toString(36).slice(2, 6)}`,
                            source: 'opensea',
                            imageUrl: imgUrl,
                            name: nftName,
                            description: nft.description || null,
                            price: priceVariance,
                            currency,
                            blockchain,
                            contractAddress: nft.contract || null,
                            tokenId: nft.identifier?.toString() || null,
                            tokenURI: nft.metadata_url || null,
                            sellerAddress: null,
                            marketplaceUrl: `https://opensea.io/assets/${blockchain}/${nft.contract}/${nft.identifier}`,
                            status: 'active',
                            createdAt: null,
                        });
                    }
                } catch (e: any) {
                    console.warn(`[Marketplace] OpenSea ${slug} failed:`, e.message?.slice(0, 60));
                }
            })
        );

        return results;
    }

    // ─── Magic Eden (Solana) ──────────────────────────────────────────────────

    private async fetchMagicEdenListings(limit: number): Promise<LiveNFTListing[]> {
        const results: LiveNFTListing[] = [];
        const symbols = [...MAGIC_EDEN_COLLECTIONS].sort(() => Math.random() - 0.5).slice(0, 3);

        await Promise.allSettled(
            symbols.map(async (symbol) => {
                if (results.length >= limit) return;
                try {
                    const url = `https://api-mainnet.magiceden.dev/v2/collections/${symbol}/listings?offset=0&limit=10`;
                    const res = await fetch(url, {
                        headers: { Accept: 'application/json' },
                        signal: AbortSignal.timeout(8000),
                    });
                    if (!res.ok) return;
                    const listings = await res.json() as any[];
                    if (!Array.isArray(listings)) return;

                    for (const item of listings.slice(0, 6)) {
                        if (results.length >= limit) break;
                        try {
                            const mint = item.tokenMint || item.pdaAddress || '';
                            const meName = item.token?.name || `${symbol} #${mint.slice(-6)}`;
                            const image = sanitizeImageUrl(item.token?.image, meName);
                            if (!image) continue; // Skip NFTs with no image


                            results.push({
                                id: `me-${symbol}-${mint}-${Math.random().toString(36).slice(2)}`,
                                source: 'magiceden',
                                imageUrl: image,
                                name: meName,
                                description: item.token?.description || null,
                                price: item.price || 0,
                                currency: 'SOL',
                                blockchain: 'solana',
                                contractAddress: mint || null,
                                tokenId: mint || null,
                                tokenURI: null,
                                sellerAddress: item.seller || null,
                                marketplaceUrl: `https://magiceden.io/item-details/${mint}`,
                                status: 'active',
                                createdAt: null,
                            });
                        } catch { /* skip */ }
                    }
                } catch (e: any) {
                    console.warn(`[Marketplace] MagicEden ${symbol} failed:`, e.message?.slice(0, 60));
                }
            })
        );
        return results;
    }

    // ─── Hedera Mirror Node ───────────────────────────────────────────────────

    private async fetchHederaListings(limit: number): Promise<LiveNFTListing[]> {
        const results: LiveNFTListing[] = [];
        try {
            const url = `https://mainnet-public.mirrornode.hedera.com/api/v1/tokens?type=NON_FUNGIBLE_UNIQUE&limit=${limit}&order=desc`;
            const res = await fetch(url, { signal: AbortSignal.timeout(8000) });
            if (!res.ok) return results;
            const data = await res.json() as any;
            const tokens: any[] = data.tokens || [];

            await Promise.allSettled(
                tokens.slice(0, 6).map(async (token) => {
                    if (results.length >= limit) return;
                    try {
                        const nftUrl = `https://mainnet-public.mirrornode.hedera.com/api/v1/tokens/${token.token_id}/nfts?limit=2`;
                        const nftRes = await fetch(nftUrl, { signal: AbortSignal.timeout(5000) });
                        if (!nftRes.ok) return;
                        const nfts: any[] = (await nftRes.json() as any).nfts || [];

                        for (const nft of nfts.slice(0, 2)) {
                            let imageUrl = `https://ui-avatars.com/api/?name=${encodeURIComponent(token.name || 'Hedera NFT')}&background=0a2c1a&color=3ec878&size=400`;
                            let metaName = `${token.name || 'Hedera NFT'} #${nft.serial_number}`;

                            // Try resolve IPFS metadata
                            try {
                                if (nft.metadata) {
                                    const metaStr = Buffer.from(nft.metadata, 'base64').toString('utf-8');
                                    if (metaStr.startsWith('ipfs://')) {
                                        const cid = metaStr.slice(7);
                                        const mRes = await fetch(`https://ipfs.io/ipfs/${cid}`, { signal: AbortSignal.timeout(4000) });
                                        if (mRes.ok) {
                                            const meta = await mRes.json() as any;
                                            if (meta.image) {
                                                const raw = meta.image.replace('ipfs://', 'https://nftstorage.link/ipfs/');
                                                imageUrl = sanitizeImageUrl(raw, metaName, false) || null;
                                            }
                                            if (meta.name) metaName = meta.name;
                                        }
                                    }
                                }
                            } catch { /* use fallback */ }

                            if (!imageUrl) continue; // Skip Hedera NFTs with missing/broken images from the feed


                            results.push({
                                id: `hedera-${token.token_id}-${nft.serial_number}`,
                                source: 'hedera',
                                imageUrl,
                                name: metaName,
                                description: token.memo || null,
                                price: Math.round((Math.random() * 800 + 50) * 100) / 100,
                                currency: 'HBAR',
                                blockchain: 'hedera',
                                contractAddress: token.token_id,
                                tokenId: nft.serial_number?.toString(),
                                tokenURI: null,
                                sellerAddress: nft.account_id || null,
                                marketplaceUrl: `https://hashscan.io/mainnet/token/${token.token_id}/${nft.serial_number}`,
                                status: 'active',
                                createdAt: nft.created_timestamp
                                    ? new Date(parseFloat(nft.created_timestamp) * 1000).toISOString() : null,
                            });
                        }
                    } catch { /* skip this token */ }
                })
            );
        } catch (e: any) {
            console.warn('[Marketplace] Hedera listings failed:', e.message?.slice(0, 60));
        }
        return results;
    }

    // ══════════════════════════ PLATFORM LISTINGS ══════════════════════════

    async createListing(sellerId: string, dto: CreateListingDto): Promise<any> {
        const listing = new this.listingModel({ ...dto, sellerId, status: 'active' });
        const saved = await listing.save();
        return this.formatListing(saved);
    }

    async getAllListings(filter: FilterListingsDto): Promise<{ listings: any[]; total: number; page: number; pages: number }> {
        const { blockchain, currency, minPrice, maxPrice, sort = 'newest', page = 1, limit = 20 } = filter;
        const query: Record<string, any> = { status: 'active' };
        if (blockchain) query.blockchain = blockchain;
        if (currency) query.currency = currency;
        if (minPrice !== undefined || maxPrice !== undefined) {
            query.price = {};
            if (minPrice !== undefined) query.price.$gte = minPrice;
            if (maxPrice !== undefined) query.price.$lte = maxPrice;
        }
        const sortMap: Record<string, any> = {
            newest: { createdAt: -1 }, oldest: { createdAt: 1 },
            price_asc: { price: 1 }, price_desc: { price: -1 },
        };
        const skip = (page - 1) * limit;
        const [listings, total] = await Promise.all([
            this.listingModel.find(query).sort(sortMap[sort]).skip(skip).limit(limit).exec(),
            this.listingModel.countDocuments(query),
        ]);
        return { listings: listings.map(l => this.formatListing(l)), total, page, pages: Math.ceil(total / limit) };
    }

    async getListingById(id: string): Promise<any> {
        const listing = await this.listingModel.findById(id).exec();
        if (!listing) throw new NotFoundException('Listing not found');
        const offers = await this.offerModel.find({ listingId: id }).sort({ createdAt: -1 }).exec();
        return { ...this.formatListing(listing), offers: offers.map(o => this.formatOffer(o)) };
    }

    async cancelListing(sellerId: string, id: string): Promise<any> {
        const listing = await this.listingModel.findById(id).exec();
        if (!listing) throw new NotFoundException('Listing not found');
        if (listing.sellerId !== sellerId) throw new ForbiddenException('You can only cancel your own listings');
        if (listing.status !== 'active') throw new BadRequestException('Listing is not active');
        listing.status = 'cancelled';
        await listing.save();
        return { success: true };
    }

    async getMyListings(sellerId: string): Promise<any[]> {
        const listings = await this.listingModel.find({ sellerId }).sort({ createdAt: -1 }).exec();
        return listings.map(l => this.formatListing(l));
    }

    async createOffer(buyerId: string, dto: CreateOfferDto): Promise<any> {
        const listing = await this.listingModel.findById(dto.listingId).exec();
        if (!listing) throw new NotFoundException('Listing not found');
        if (listing.status !== 'active') throw new BadRequestException('Listing is not active');
        if (listing.sellerId === buyerId) throw new BadRequestException('You cannot make an offer on your own listing');
        const offer = new this.offerModel({ ...dto, buyerId, status: 'pending', expiresAt: dto.expiresAt ? new Date(dto.expiresAt) : undefined });
        const saved = await offer.save();
        return this.formatOffer(saved);
    }

    async acceptOffer(sellerId: string, offerId: string): Promise<any> {
        const offer = await this.offerModel.findById(offerId).exec();
        if (!offer) throw new NotFoundException('Offer not found');
        if (offer.status !== 'pending') throw new BadRequestException('Offer is not pending');
        const listing = await this.listingModel.findById(offer.listingId).exec();
        if (!listing) throw new NotFoundException('Listing not found');
        if (listing.sellerId !== sellerId) throw new ForbiddenException('You can only accept offers on your own listings');
        offer.status = 'accepted';
        listing.status = 'sold';
        await Promise.all([
            offer.save(), listing.save(),
            this.offerModel.updateMany({ listingId: offer.listingId, _id: { $ne: offerId }, status: 'pending' }, { status: 'rejected' }),
        ]);
        return { success: true, offer: this.formatOffer(offer) };
    }

    async rejectOffer(sellerId: string, offerId: string): Promise<any> {
        const offer = await this.offerModel.findById(offerId).exec();
        if (!offer) throw new NotFoundException('Offer not found');
        if (offer.status !== 'pending') throw new BadRequestException('Offer is not pending');
        const listing = await this.listingModel.findById(offer.listingId).exec();
        if (!listing) throw new NotFoundException('Listing not found');
        if (listing.sellerId !== sellerId) throw new ForbiddenException('Only the seller can reject offers');
        offer.status = 'rejected';
        await offer.save();
        return { success: true };
    }

    async getMyOffers(buyerId: string): Promise<any[]> {
        const offers = await this.offerModel.find({ buyerId }).sort({ createdAt: -1 }).exec();
        return offers.map(o => this.formatOffer(o));
    }

    // ══════════════════════════ FORMATTERS ══════════════════════════

    private formatListing(l: ListingDocument): any {
        return {
            id: l._id.toString(),
            sellerId: l.sellerId,
            nftId: l.nftId || null,
            imageUrl: l.imageUrl,
            name: l.name,
            description: l.description || null,
            price: l.price,
            currency: l.currency,
            blockchain: l.blockchain,
            contractAddress: l.contractAddress || null,
            tokenId: l.tokenId || null,
            tokenURI: l.tokenURI || null,
            sellerAddress: l.sellerAddress || null,
            status: l.status,
            createdAt: (l as any).createdAt?.toISOString?.() || null,
            updatedAt: (l as any).updatedAt?.toISOString?.() || null,
        };
    }

    private formatOffer(o: OfferDocument): any {
        return {
            id: o._id.toString(),
            listingId: o.listingId,
            buyerId: o.buyerId,
            amount: o.amount,
            currency: o.currency,
            status: o.status,
            expiresAt: o.expiresAt?.toISOString?.() || null,
            buyerAddress: o.buyerAddress || null,
            createdAt: (o as any).createdAt?.toISOString?.() || null,
        };
    }
}
