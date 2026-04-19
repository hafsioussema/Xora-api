import { Injectable, BadRequestException, InternalServerErrorException } from '@nestjs/common';
import { InjectModel } from '@nestjs/mongoose';
import { ConfigService } from '@nestjs/config';
import { Model } from 'mongoose';
import { NFT, NFTDocument } from './schemas/nft.schema';
import { GenerateNFTDto, NFTGenerationResponseDto } from './dto/nft.dto';
import { Queue } from 'bullmq';
import { InjectQueue } from '@nestjs/bullmq';
import { User } from '../users/schemas/user.schema';
import { fal } from '@fal-ai/client';
import {
  Client as HederaClient,
  AccountId,
  PrivateKey,
  TokenCreateTransaction,
  TokenType,
  TokenSupplyType,
  TokenMintTransaction,
  TokenId,
  TransferTransaction,
  NftId,
} from '@hashgraph/sdk';
import { GoogleGenerativeAI } from '@google/generative-ai';

@Injectable()
export class NFTService {
  private hederaClient: HederaClient | null = null;
  private hederaOperatorId: string;
  private hederaOperatorKey: string;
  private hederaNftTokenId: string | null = null;
  private genAI: GoogleGenerativeAI | null = null;

  constructor(
    @InjectModel(NFT.name) private nftModel: Model<NFTDocument>,
    @InjectModel(User.name) private userModel: Model<User>,
    private configService: ConfigService,
    @InjectQueue('nft-generation') private nftQueue: Queue,
  ) {
    this.initFal();
    this.initHedera();
    this.initGemini();
  }

  // ═════════════════════ INIT ═════════════════════

  private initFal() {
    const falKey = this.configService.get<string>('FAL_KEY');
    if (falKey) {
      fal.config({ credentials: falKey });
      console.log('[NFTService] FAL.ai configured ✓');
    } else {
      console.warn('[NFTService] FAL_KEY not set — image generation will use placeholders');
    }
  }

  private initHedera() {
    this.hederaOperatorId = this.configService.get<string>('HEDERA_OPERATOR_ID') || '';
    // Strip 0x prefix if present (raw hex keys often have it)
    const rawKey = this.configService.get<string>('HEDERA_OPERATOR_KEY') || '';
    this.hederaOperatorKey = rawKey.startsWith('0x') ? rawKey.slice(2) : rawKey;
    const network = this.configService.get<string>('HEDERA_NETWORK') || 'testnet';

    // Validate HEDERA_NFT_TOKEN_ID — must be Hedera format (0.0.XXXXX), not an Ethereum address
    const rawTokenId = this.configService.get<string>('HEDERA_NFT_TOKEN_ID') || '';
    if (rawTokenId && /^\d+\.\d+\.\d+$/.test(rawTokenId)) {
      this.hederaNftTokenId = rawTokenId;
      console.log(`[NFTService] Using existing NFT collection: ${rawTokenId}`);
    } else {
      if (rawTokenId) {
        console.warn(`[NFTService] HEDERA_NFT_TOKEN_ID="${rawTokenId}" is not valid Hedera format (expected 0.0.XXXXX) — will create a new collection`);
      }
      this.hederaNftTokenId = null;
    }

    if (this.hederaOperatorId && this.hederaOperatorKey) {
      try {
        this.hederaClient = network === 'mainnet'
          ? HederaClient.forMainnet()
          : HederaClient.forTestnet();

        let pk: PrivateKey;
        try {
          // Attempt parsing as ED25519 first (HashPack default)
          pk = PrivateKey.fromStringED25519(this.hederaOperatorKey);
        } catch {
          // Fallback to ECDSA
          pk = PrivateKey.fromStringECDSA(this.hederaOperatorKey);
        }

        this.hederaClient.setOperator(
          AccountId.fromString(this.hederaOperatorId),
          pk,
        );
        console.log(`[NFTService] Hedera client configured for ${network} ✓ (operator: ${this.hederaOperatorId})`);
      } catch (e: any) {
        console.error('[NFTService] Failed to init Hedera client:', e.message);
        this.hederaClient = null;
      }
    } else {
      console.warn('[NFTService] HEDERA_OPERATOR_ID/KEY not set — minting disabled');
    }
  }

  private initGemini() {
    const apiKey = this.configService.get<string>('GEMINI_API_KEY');
    if (apiKey) {
      this.genAI = new GoogleGenerativeAI(apiKey);
      console.log('[NFTService] Gemini AI configured for rich metadata ✓');
    } else {
      console.warn('[NFTService] GEMINI_API_KEY not set. Will fallback to simple metadata.');
    }
  }

  // ═════════════════════ USERS ═════════════════════

  async getOrCreateDefaultUser(): Promise<string> {
    let defaultUser = await this.userModel.findOne({ email: 'demo@promptchain.com' });
    if (!defaultUser) {
      defaultUser = new this.userModel({
        email: 'demo@promptchain.com',
        firstName: 'Demo',
        lastName: 'User',
        role: 'user',
        password: 'demo123456',
        credits: 1000,
      });
      await defaultUser.save();
    }
    return defaultUser._id.toString();
  }

  // ═════════════════════ GENERATE ═════════════════════

  async generateNFT(userId: string, generateNFTDto: GenerateNFTDto): Promise<any> {
    const user = await this.userModel.findById(userId);
    if (!user) throw new BadRequestException('User not found');

    // PCT Token deduction has already been handled by the frontend wallet flow.
    // Proceed with adding generation jobs to the queue.

    try {
      const { prompt, modelId, supply, styles, steps = 1, provider = 'free', apiKey, referenceImage } = generateNFTDto;
      const count = generateNFTDto.singleImage ? 1 : supply;
      const jobIds = [];

      for (let i = 0; i < count; i++) {
        const job = await this.nftQueue.add('generate-single', {
          prompt, modelId, supply: generateNFTDto.singleImage ? supply : 1, styles, steps, provider, apiKey, referenceImage, userId, i, creditsUsed: 0
        });
        jobIds.push(job.id);
      }

      return {
        success: true,
        message: 'NFT batch validation queued perfectly.',
        jobIds,
        creditsUsed: 0,
        remainingCredits: user.pctBalance || 0,
      };
    } catch (error: any) {
      console.error('NFT Generation Queue Error:', error);
      throw new InternalServerErrorException(`Failed to queue NFT: ${error.message}`);
    }
  }

  async processSingleNFTGeneration(data: any): Promise<any> {
    const { prompt, modelId, supply, styles, steps, provider, apiKey, referenceImage, userId, i, creditsUsed } = data;

    // 1) Generate image with AI
    const imageUrl = await this.generateImage(prompt, modelId, styles, i, provider, apiKey, referenceImage);

    // 2) Upload to IPFS (image + metadata)
    const { ipfsImageUrl, tokenURI } = await this.uploadToIPFS(imageUrl, prompt, modelId, styles, i);

    // 3) Create Rich Metadata
    let name = `${prompt.split(' ').slice(0, 4).join(' ')} #${i + 1}`;
    let description = `AI-generated NFT using ${modelId}. Prompt: "${prompt}"`;

    try {
      if (this.genAI) {
        const model = this.genAI.getGenerativeModel({ model: "gemini-2.5-flash" });
        const result = await model.generateContent(`You are an expert art curator writing metadata for a newly minted NFT art piece based on the prompt: "${prompt}".\nRespond with EXACTLY two lines.\nLine 1: A short, creative, and catchy 2-5 word Title for the artwork. Do not wrap in quotes.\nLine 2: A highly descriptive, exciting, and professional 1-2 sentence description of the artwork. Do not wrap in quotes.\nDo not include any other text or labels like "Title:" or "Description:".`);
        const responseText = result.response.text().trim().split('\n');
        const cleanLines = responseText.map(l => l.trim()).filter(l => l.length > 0);
        if (cleanLines.length >= 2) {
          name = `${cleanLines[0].substring(0, 40)} #${i + 1}`;
          description = cleanLines.slice(1).join(' ').substring(0, 500);
        }
      }
    } catch (err) {
      console.error('[NFTService] Failed to generate rich metadata with Gemini, falling back to simple text:', err);
    }

    // 4) Save to DB (as draft - not in My NFTs yet)
    const nft = new this.nftModel({
      prompt,
      modelId,
      supply,
      styles,
      imageUrl,
      ipfsImageUrl,
      tokenURI,
      userId,
      creditsUsed,
      generatorDraft: true,
      metadata: {
        name,
        description,
        attributes: [
          { trait_type: 'Model', value: modelId },
          { trait_type: 'Generation', value: steps === 1 ? 'Single Step' : 'Multi Step' },
          ...(styles.length > 0 ? [{ trait_type: 'Style', value: styles.join(', ') }] : []),
        ],
      },
    });
    const saved = await nft.save();
    return this.formatNFTResponse(saved);
  }

  async getJobStatus(jobId: string) {
    const job = await this.nftQueue.getJob(jobId);
    if (!job) throw new BadRequestException(`Job ${jobId} not found`);
    const isCompleted = await job.isCompleted();
    const isFailed = await job.isFailed();
    return {
      id: job.id,
      isCompleted,
      isFailed,
      failedReason: job.failedReason,
      result: isCompleted ? job.returnvalue : null
    };
  }

  // ═════════════════════ AI IMAGE GEN ═════════════════════

  private async generateImage(prompt: string, modelId: string, styles: string[], index: number, provider: string, apiKey?: string, referenceImage?: string): Promise<string> {
    const styleStr = styles.length > 0 ? `, ${styles.join(', ')} style` : '';
    const fullPrompt = `${prompt}${styleStr}, high quality, detailed, digital art, NFT artwork`;

    switch (provider.toLowerCase()) {
      case 'gemini':
        return this.generateImageGemini(fullPrompt, apiKey);
      case 'openai':
        return this.generateImageOpenAI(fullPrompt, apiKey);
      case 'fal':
        return this.generateImageFal(fullPrompt, modelId, apiKey, referenceImage);
      case 'free':
      default:
        return this.generateImageFree(fullPrompt, index, referenceImage);
    }
  }

  private async generateImageGemini(fullPrompt: string, customApiKey?: string): Promise<string> {
    const geminiKey = customApiKey || this.configService.get<string>('GEMINI_API_KEY');
    if (!geminiKey) throw new BadRequestException('Gemini API key is required you must supply one');

    const geminiModels = [
      'gemini-2.5-flash-image',
      'gemini-2.0-flash-exp-image-generation',
      'imagen-4.0-fast-generate-001',
    ];

    for (const model of geminiModels) {
      try {
        const isImagen = model.startsWith('imagen');
        console.log(`[NFTService] Trying Gemini provider with model ${model}...`);

        const url = isImagen
          ? `https://generativelanguage.googleapis.com/v1beta/models/${model}:predict?key=${geminiKey}`
          : `https://generativelanguage.googleapis.com/v1beta/models/${model}:generateContent?key=${geminiKey}`;

        const body = isImagen
          ? {
            instances: [{ prompt: fullPrompt }],
            parameters: { sampleCount: 1 },
          }
          : {
            contents: [{ parts: [{ text: `Generate an image: ${fullPrompt}` }] }],
            generationConfig: { responseModalities: ['TEXT', 'IMAGE'] },
          };

        const controller = new AbortController();
        const timeout = setTimeout(() => controller.abort(), 60000);
        const res = await fetch(url, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(body),
          signal: controller.signal,
        });
        clearTimeout(timeout);

        if (res.ok) {
          const data = await res.json() as any;

          if (isImagen && data?.predictions?.length > 0) {
            const b64 = data.predictions[0].bytesBase64Encoded;
            if (b64) {
              console.log(`[NFTService] ✓ Image generated with ${model} (${(b64.length / 1024).toFixed(0)} KB base64)`);
              return `data:image/png;base64,${b64}`;
            }
          }

          const parts = data?.candidates?.[0]?.content?.parts || [];
          for (const part of parts) {
            if (part.inlineData) {
              const b64 = part.inlineData.data;
              const mime = part.inlineData.mimeType || 'image/png';
              console.log(`[NFTService] ✓ Image generated with ${model} (${(b64.length / 1024).toFixed(0)} KB base64)`);
              return `data:${mime};base64,${b64}`;
            }
          }
          console.warn(`[NFTService] ${model} returned OK but no image data`);
        } else {
          const errBody = await res.text();
          console.warn(`[NFTService] ${model} returned ${res.status}: ${errBody.slice(0, 150)}`);

          if (res.status === 429) {
            console.log('[NFTService] Rate limited, waiting 3s before next model...');
            await new Promise(r => setTimeout(r, 3000));
          } else if (res.status === 400 || res.status === 403) {
            throw new Error(`Gemini API key invalid or lacked permissions: ${res.status}`);
          }
        }
      } catch (e: any) {
        console.warn(`[NFTService] ${model} failed: ${e.message}`);
        if (e.message.includes('API key invalid')) {
          throw new BadRequestException(e.message);
        }
      }
    }
    throw new BadRequestException('All Gemini image models failed. Please check your API key quotas.');
  }

  private async generateImageOpenAI(fullPrompt: string, customApiKey?: string): Promise<string> {
    if (!customApiKey) throw new BadRequestException('OpenAI API key is required');
    console.log(`[NFTService] Generating with OpenAI DALL-E 3...`);

    try {
      const response = await fetch('https://api.openai.com/v1/images/generations', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'Authorization': `Bearer ${customApiKey}`
        },
        body: JSON.stringify({
          model: 'dall-e-3',
          prompt: fullPrompt,
          n: 1,
          size: '1024x1024',
          response_format: 'b64_json'
        })
      });

      if (!response.ok) {
        const error = await response.json() as any;
        throw new Error(error.error?.message || response.statusText);
      }

      const data = await response.json() as any;
      const b64 = data.data?.[0]?.b64_json;
      if (b64) {
        console.log(`[NFTService] ✓ Image generated with OpenAI`);
        return `data:image/png;base64,${b64}`;
      }
      throw new Error('No image returned from OpenAI');
    } catch (error: any) {
      console.error(`[NFTService] OpenAI error:`, error.message);
      throw new BadRequestException(`OpenAI generation failed: ${error.message}`);
    }
  }

  private async generateImageFal(fullPrompt: string, modelId: string, customApiKey?: string, referenceImage?: string): Promise<string> {
    if (!customApiKey) throw new BadRequestException('Fal.ai API key is required');
    console.log(`[NFTService] Generating with Fal.ai...`);

    try {
      fal.config({ credentials: customApiKey });
      const input: any = { prompt: fullPrompt, num_images: 1, image_size: { width: 1024, height: 1024 } };

      if (referenceImage) {
        input.image_url = referenceImage;
        input.strength = 0.85; // Image-to-image default strength
        console.log('[NFTService] Passing reference image to Fal.ai');
      }

      const response = await fal.subscribe(modelId || 'fal-ai/flux/schnell', { input });

      const imageUrl = response.data?.images?.[0]?.url;
      if (imageUrl) {
        console.log(`[NFTService] ✓ Image generated with Fal.ai`);
        return imageUrl;
      }
      throw new Error('No image returned from Fal.ai');
    } catch (error: any) {
      console.error(`[NFTService] Fal error:`, error.message);
      throw new BadRequestException(`Fal.ai generation failed: ${error.message}`);
    }
  }

  private async generateImageFree(fullPrompt: string, index: number, referenceImage?: string): Promise<string> {
    console.log('[NFTService] Requesting free image generation via Pollinations...');

    // Pollinations.ai API Integration based on official v1/images/generations endpoint
    const pollinationsKey = this.configService.get<string>('POLLINATIONS_API_KEY');

    if (pollinationsKey) {
      try {
        const response = await fetch('https://gen.pollinations.ai/v1/images/generations', {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            'Authorization': `Bearer ${pollinationsKey}`
          },
          body: JSON.stringify({
            prompt: fullPrompt,
            model: 'flux',
            size: '1024x1024',
            n: 1,
            response_format: 'b64_json'
          }),
        });

        if (response.ok) {
          const data = await response.json();
          if (data && data.data && data.data.length > 0 && data.data[0].b64_json) {
            console.log(`[NFTService] ✓ Free image ready from Pollinations API (Base64)`);
            return `data:image/jpeg;base64,${data.data[0].b64_json}`;
          }
        }

        console.warn(`[NFTService] Pollinations API returned status: ${response.status}`);
        const errorText = await response.text().catch(() => '');
        console.error(`[NFTService] Pollinations Error details:`, errorText);
      } catch (e: any) {
        console.warn(`[NFTService] Pollinations fallback failed: ${e.message}`);
      }
    } else {
      console.log('[NFTService] No POLLINATIONS_API_KEY found in environment variables.');
    }

    // Fallback to Gemini if configured globally.
    const geminiKey = this.configService.get<string>('GEMINI_API_KEY');
    if (geminiKey) {
      console.log('[NFTService] Falling back to global Gemini key...');
      try {
        return await this.generateImageGemini(fullPrompt, geminiKey);
      } catch (e: any) {
        console.warn(`[NFTService] Gemini fallback failed: ${e.message}`);
      }
    }

    throw new InternalServerErrorException('The free image generation provider (Pollinations.ai) now requires an API key. Please add POLLINATIONS_API_KEY to your backend .env file, or use a premium provider.');
  }

  // ═════════════════════ IPFS (PINATA) ═════════════════════

  private async uploadToIPFS(
    imageUrl: string,
    prompt: string,
    modelId: string,
    styles: string[],
    index: number,
  ): Promise<{ ipfsImageUrl: string; tokenURI: string }> {
    const pinataJwt = this.configService.get<string>('PINATA_JWT');

    if (!pinataJwt || imageUrl.startsWith('/images/')) {
      return { ipfsImageUrl: imageUrl, tokenURI: '' };
    }

    try {
      // 1) Get image bytes
      let imgBuffer: Buffer | null = null;

      if (imageUrl.startsWith('data:')) {
        // Base64 data URI from Gemini
        const b64Data = imageUrl.split(',')[1];
        if (b64Data) {
          imgBuffer = Buffer.from(b64Data, 'base64');
          console.log(`[NFTService] ✓ Decoded base64 image (${(imgBuffer.length / 1024).toFixed(0)} KB)`);
        }
      } else {
        // URL-based image — retry with delays for on-demand generation
        for (let attempt = 1; attempt <= 3; attempt++) {
          try {
            console.log(`[NFTService] Fetching image for IPFS (attempt ${attempt}/3)...`);
            const imgResponse = await fetch(imageUrl, { redirect: 'follow' });
            if (imgResponse.ok) {
              imgBuffer = Buffer.from(await imgResponse.arrayBuffer());
              console.log(`[NFTService] ✓ Image fetched (${(imgBuffer.length / 1024).toFixed(0)} KB)`);
              break;
            }
            console.warn(`[NFTService] Image fetch attempt ${attempt} returned ${imgResponse.status}`);
          } catch (fetchErr: any) {
            console.warn(`[NFTService] Image fetch attempt ${attempt} failed: ${fetchErr.message}`);
          }
          if (attempt < 3) {
            console.log(`[NFTService] Waiting 10s for image generation...`);
            await new Promise(r => setTimeout(r, 10000));
          }
        }
      }

      if (!imgBuffer || imgBuffer.length < 1000) {
        console.warn('[NFTService] Could not fetch image for IPFS, skipping pin');
        return { ipfsImageUrl: imageUrl, tokenURI: '' };
      }

      // 2) Pin image to IPFS via Pinata
      const imgFormData = new FormData();
      const imgBlob = new Blob([new Uint8Array(imgBuffer)], { type: 'image/png' });
      imgFormData.append('file', imgBlob, `nft-${Date.now()}-${index}.png`);
      imgFormData.append('pinataMetadata', JSON.stringify({ name: `PromptChain NFT Image #${index + 1}` }));

      const imgPinRes = await fetch('https://api.pinata.cloud/pinning/pinFileToIPFS', {
        method: 'POST',
        headers: { Authorization: `Bearer ${pinataJwt}` },
        body: imgFormData,
      });

      if (!imgPinRes.ok) {
        const errText = await imgPinRes.text();
        throw new Error(`Pinata image pin failed: ${imgPinRes.status} ${errText}`);
      }

      const imgPinData = await imgPinRes.json() as any;
      const imageCID = imgPinData.IpfsHash;
      const ipfsImageUrl = `ipfs://${imageCID}`;
      console.log(`[NFTService] Image pinned to IPFS: ${imageCID}`);

      // 3) Create and pin metadata JSON
      const metadata = {
        name: `${prompt.split(' ').slice(0, 4).join(' ')} #${index + 1}`,
        description: `AI-generated NFT by PromptChain. Model: ${modelId}. Prompt: "${prompt}"`,
        image: ipfsImageUrl,
        attributes: [
          { trait_type: 'Model', value: modelId },
          { trait_type: 'Platform', value: 'PromptChain' },
          ...(styles.length > 0 ? [{ trait_type: 'Style', value: styles.join(', ') }] : []),
        ],
      };

      const metaPinRes = await fetch('https://api.pinata.cloud/pinning/pinJSONToIPFS', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          Authorization: `Bearer ${pinataJwt}`,
        },
        body: JSON.stringify({
          pinataContent: metadata,
          pinataMetadata: { name: `PromptChain NFT Metadata #${index + 1}` },
        }),
      });

      if (!metaPinRes.ok) {
        const errText = await metaPinRes.text();
        throw new Error(`Pinata metadata pin failed: ${metaPinRes.status} ${errText}`);
      }

      const metaPinData = await metaPinRes.json() as any;
      const metadataCID = metaPinData.IpfsHash;
      const tokenURI = `ipfs://${metadataCID}`;
      console.log(`[NFTService] Metadata pinned to IPFS: ${metadataCID}`);

      return { ipfsImageUrl, tokenURI };
    } catch (e: any) {
      console.error('[NFTService] IPFS upload error:', e.message);
      return { ipfsImageUrl: imageUrl, tokenURI: '' };
    }
  }

  // ═════════════════════ HEDERA MINT ═════════════════════

  async mintOnHedera(nftId: string, accountId?: string): Promise<any> {
    if (!this.hederaClient) {
      throw new BadRequestException('Hedera client not configured. Set HEDERA_OPERATOR_ID and HEDERA_OPERATOR_KEY in .env');
    }

    const nft = await this.nftModel.findById(nftId).exec();
    if (!nft) throw new BadRequestException('NFT not found');
    if (nft.isDeployed) throw new BadRequestException('NFT already minted');
    if (!nft.tokenURI) throw new BadRequestException('NFT has no IPFS metadata — generate with Pinata configured first');

    try {
      const tokenId = await this.getOrCreateNFTCollection();
      const metadataBytes = Buffer.from(nft.tokenURI);
      const operatorKey = PrivateKey.fromStringECDSA(this.hederaOperatorKey);

      // ── Step 1: Mint the NFT to the treasury ──
      const mintTx = new TokenMintTransaction()
        .setTokenId(TokenId.fromString(tokenId))
        .addMetadata(metadataBytes)
        .freezeWith(this.hederaClient);

      const mintSign = await mintTx.sign(operatorKey);
      const mintSubmit = await mintSign.execute(this.hederaClient);
      const mintReceipt = await mintSubmit.getReceipt(this.hederaClient);

      const serialNumber = mintReceipt.serials[0]?.toNumber() || 0;
      const mintTxHash = mintSubmit.transactionId.toString();

      console.log(`[NFTService] Minted NFT serial #${serialNumber} on Hedera (tx: ${mintTxHash})`);

      let transferTxHash = mintTxHash;

      // ── Step 2: Transfer NFT to user's wallet if accountId is provided ──
      if (accountId) {
        try {
          console.log(`[NFTService] Transferring NFT serial #${serialNumber} to ${accountId}...`);
          const nftId = new NftId(TokenId.fromString(tokenId), serialNumber);

          const transferTx = new TransferTransaction()
            .addNftTransfer(
              nftId,
              AccountId.fromString(this.hederaOperatorId),
              AccountId.fromString(accountId),
            )
            .freezeWith(this.hederaClient);

          const transferSign = await transferTx.sign(operatorKey);
          const transferSubmit = await transferSign.execute(this.hederaClient);
          const transferReceipt = await transferSubmit.getReceipt(this.hederaClient);

          transferTxHash = transferSubmit.transactionId.toString();
          console.log(`[NFTService] ✅ NFT transferred to ${accountId} (tx: ${transferTxHash}, status: ${transferReceipt.status})`);
        } catch (transferError: any) {
          console.error(`[NFTService] ⚠️ Transfer failed (NFT remains in treasury): ${transferError.message}`);
          // Don't throw — the NFT was still minted successfully, it just stays in the treasury
        }
      }

      await this.nftModel.findByIdAndUpdate(nftId, {
        isDeployed: true,
        transactionHash: transferTxHash,
        hederaTokenId: tokenId,
        hederaSerialNumber: serialNumber,
        contractAddress: tokenId,
        tokenId: `${tokenId}/${serialNumber}`,
      });

      const network = this.configService.get<string>('HEDERA_NETWORK') || 'testnet';
      const hashscanUrl = `https://hashscan.io/${network}/transaction/${transferTxHash}`;

      return {
        success: true,
        transactionHash: transferTxHash,
        hederaTokenId: tokenId,
        serialNumber,
        hashscanUrl,
        transferredTo: accountId || null,
      };
    } catch (e: any) {
      console.error('[NFTService] Hedera mint error:', e.message);
      throw new InternalServerErrorException(`Hedera mint failed: ${e.message}`);
    }
  }

  private async getOrCreateNFTCollection(): Promise<string> {
    if (this.hederaNftTokenId) return this.hederaNftTokenId;

    console.log('[NFTService] Creating new NFT collection on Hedera...');

    const supplyKey = PrivateKey.fromStringECDSA(this.hederaOperatorKey);

    const createTx = new TokenCreateTransaction()
      .setTokenName('PromptChain AI NFT')
      .setTokenSymbol('PCNFT')
      .setTokenType(TokenType.NonFungibleUnique)
      .setSupplyType(TokenSupplyType.Infinite)
      .setTreasuryAccountId(AccountId.fromString(this.hederaOperatorId))
      .setSupplyKey(supplyKey.publicKey)
      .freezeWith(this.hederaClient);

    const createSign = await createTx.sign(supplyKey);
    const createSubmit = await createSign.execute(this.hederaClient);
    const createReceipt = await createSubmit.getReceipt(this.hederaClient);

    const tokenId = createReceipt.tokenId!.toString();
    this.hederaNftTokenId = tokenId;

    console.log(`[NFTService] NFT collection created: ${tokenId} — add HEDERA_NFT_TOKEN_ID=${tokenId} to .env`);
    return tokenId;
  }

  // ═════════════════════ EVM MINT (SERVER-SIDE) ═════════════════════

  async mintOnEVM(nftId: string): Promise<any> {
    const evmPrivateKey = this.configService.get<string>('EVM_MINTER_PRIVATE_KEY') || this.configService.get<string>('EVM_DEPLOYMENT_PRIVATE_KEY');
    const evmRpcUrl = this.configService.get<string>('EVM_RPC_URL') || this.configService.get<string>('ETH_SEPOLIA_RPC') || 'https://rpc.ankr.com/eth_sepolia';
    const evmContractAddress = this.configService.get<string>('EVM_NFT_CONTRACT_ADDRESS');

    if (!evmPrivateKey || !evmContractAddress) {
      throw new BadRequestException(
        'EVM minting not configured. Set EVM_MINTER_PRIVATE_KEY and EVM_NFT_CONTRACT_ADDRESS in .env',
      );
    }

    const nft = await this.nftModel.findById(nftId).exec();
    if (!nft) throw new BadRequestException('NFT not found');
    if (nft.web3Minted) throw new BadRequestException('NFT already minted on EVM');

    try {
      const { ethers } = await import('ethers');
      const provider = new ethers.JsonRpcProvider(evmRpcUrl);
      const wallet = new ethers.Wallet(evmPrivateKey, provider);

      const abi = [
        'function safeMint(address to, string memory uri) public',
      ];
      const contract = new ethers.Contract(evmContractAddress, abi, wallet);

      // Build the metadata URI
      const metadataJson = {
        name: nft.metadata?.name || nft.prompt?.substring(0, 40) || 'PromptChain NFT',
        description: nft.metadata?.description || nft.prompt || '',
        image: nft.ipfsImageUrl || nft.imageUrl,
        attributes: nft.metadata?.attributes || [],
      };
      const tokenUri = nft.tokenURI || `data:application/json;base64,${Buffer.from(JSON.stringify(metadataJson)).toString('base64')}`;

      console.log(`[NFTService] Minting NFT on EVM to ${wallet.address}...`);

      const tx = await contract.safeMint(wallet.address, tokenUri);
      const receipt = await tx.wait();

      const txHash = receipt.hash;
      console.log(`[NFTService] ✓ EVM mint successful (tx: ${txHash})`);

      // Update in DB
      await this.nftModel.findByIdAndUpdate(nftId, {
        web3Minted: true,
        web3TxHash: txHash,
      });

      // Determine explorer URL
      const chainId = (await provider.getNetwork()).chainId;
      let explorerBase = 'https://sepolia.etherscan.io';
      if (chainId === 1n) explorerBase = 'https://etherscan.io';
      else if (chainId === 137n) explorerBase = 'https://polygonscan.com';
      else if (chainId === 8453n) explorerBase = 'https://basescan.org';

      return {
        success: true,
        txHash,
        explorerUrl: `${explorerBase}/tx/${txHash}`,
      };
    } catch (e: any) {
      console.error('[NFTService] EVM mint error:', e.message);
      throw new InternalServerErrorException(`EVM mint failed: ${e.message}`);
    }
  }

  // ═════════════════════ SOLANA MINT (SERVER-SIDE) ═════════════════════

  async markSolanaMinted(nftId: string, txHash: string): Promise<any> {
    const nft = await this.nftModel.findById(nftId).exec();
    if (!nft) throw new BadRequestException('NFT not found');

    await this.nftModel.findByIdAndUpdate(nftId, {
      solanaMinted: true,
      solanaTxHash: txHash,
    });

    return {
      success: true,
      message: 'NFT marked as minted on Solana',
      solanaTxHash: txHash,
    };
  }

  async mintOnSolanaServer(nftId: string): Promise<any> {
    const solanaPrivateKey = this.configService.get<string>('SOLANA_MINTER_PRIVATE_KEY');
    const solanaRpcUrl = this.configService.get<string>('SOLANA_RPC_URL') || 'https://api.devnet.solana.com';

    if (!solanaPrivateKey) {
      throw new BadRequestException(
        'Solana minting not configured. Set SOLANA_MINTER_PRIVATE_KEY in .env',
      );
    }

    const nft = await this.nftModel.findById(nftId).exec();
    if (!nft) throw new BadRequestException('NFT not found');
    if (nft.solanaMinted) throw new BadRequestException('NFT already minted on Solana');

    try {
      // Dynamic import to avoid hard dependency — install @solana/web3.js and @metaplex-foundation packages
      // @ts-ignore
      const { Connection, Keypair } = await import('@solana/web3.js');
      // @ts-ignore
      const { createUmi } = await import('@metaplex-foundation/umi-bundle-defaults');
      // @ts-ignore
      const { keypairIdentity } = await import('@metaplex-foundation/umi');
      // @ts-ignore
      const { createNft, mplTokenMetadata } = await import('@metaplex-foundation/mpl-token-metadata');
      // @ts-ignore
      const { generateSigner, percentAmount } = await import('@metaplex-foundation/umi');

      // Parse the private key (base58 or JSON array)
      let secretKey: Uint8Array;
      if (solanaPrivateKey.startsWith('[')) {
        secretKey = new Uint8Array(JSON.parse(solanaPrivateKey));
      } else {
        // Assume base58 encoded
        const bs58 = await import('bs58');
        secretKey = bs58.default.decode(solanaPrivateKey);
      }

      const keypair = Keypair.fromSecretKey(secretKey);

      console.log(`[NFTService] Minting NFT on Solana from ${keypair.publicKey.toBase58()}...`);

      const baseUmi = createUmi(solanaRpcUrl, 'confirmed').use(mplTokenMetadata());
      const umi = baseUmi.use(keypairIdentity(baseUmi.eddsa.createKeypairFromSecretKey(secretKey)));

      const mint = generateSigner(umi);
      const metadataUri = nft.tokenURI || nft.ipfsImageUrl || nft.imageUrl;

      let builder = createNft(umi, {
        mint,
        name: nft.metadata?.name || 'PromptChain NFT',
        uri: metadataUri,
        sellerFeeBasisPoints: percentAmount(0),
      });

      builder = await builder.setLatestBlockhash(umi);
      const tx = await builder.sendAndConfirm(umi, {
        send: { skipPreflight: true },
        confirm: { commitment: 'confirmed' },
      });

      const bs58Lib = await import('bs58');
      const txSignature = bs58Lib.default.encode(tx.signature);
      console.log(`[NFTService] ✓ Solana mint successful (tx: ${txSignature})`);

      await this.nftModel.findByIdAndUpdate(nftId, {
        solanaMinted: true,
        solanaTxHash: txSignature,
      });

      const cluster = solanaRpcUrl.includes('devnet') ? 'devnet' : 'mainnet-beta';

      return {
        success: true,
        txHash: txSignature,
        explorerUrl: `https://explorer.solana.com/tx/${txSignature}?cluster=${cluster}`,
      };
    } catch (e: any) {
      console.error('[NFTService] Solana mint error:', e.message);
      throw new InternalServerErrorException(`Solana mint failed: ${e.message}`);
    }
  }

  // ═════════════════════ QUERIES ═════════════════════

  async getUserNFTs(userId: string): Promise<any[]> {
    const nfts = await this.nftModel.find({ userId, generatorDraft: { $ne: true } }).sort({ createdAt: -1 }).exec();
    return nfts.map(nft => this.formatNFTResponse(nft));
  }

  async getUserNFTsByMultipleIds(userIds: string[]): Promise<any[]> {
    const nfts = await this.nftModel.find({ userId: { $in: userIds }, generatorDraft: { $ne: true } }).sort({ createdAt: -1 }).exec();
    return nfts.map(nft => this.formatNFTResponse(nft));
  }

  async getAllNFTs(): Promise<any[]> {
    const nfts = await this.nftModel.find().sort({ createdAt: -1 }).limit(50).exec();
    return nfts.map(nft => this.formatNFTResponse(nft));
  }

  async getNFTById(id: string): Promise<any> {
    const nft = await this.nftModel.findById(id).exec();
    if (!nft) throw new BadRequestException('NFT not found');
    return this.formatNFTResponse(nft);
  }

  async updateMetadata(nftId: string, dto: { name?: string; description?: string; attributes?: Array<{ trait_type: string; value: string }> }): Promise<any> {
    const nft = await this.nftModel.findById(nftId).exec();
    if (!nft) throw new BadRequestException('NFT not found');

    const updatedMetadata = {
      ...nft.metadata,
      ...(dto.name !== undefined && { name: dto.name }),
      ...(dto.description !== undefined && { description: dto.description }),
      ...(dto.attributes !== undefined && { attributes: dto.attributes }),
    };

    await this.nftModel.findByIdAndUpdate(nftId, { metadata: updatedMetadata });
    const updated = await this.nftModel.findById(nftId).exec();
    return this.formatNFTResponse(updated);
  }

  async deleteNFT(id: string): Promise<{ success: boolean }> {
    const nft = await this.nftModel.findById(id).exec();
    if (!nft) throw new BadRequestException('NFT not found');
    await this.nftModel.findByIdAndDelete(id).exec();
    return { success: true };
  }

  async transferToCollection(id: string): Promise<{ success: boolean }> {
    const nft = await this.nftModel.findById(id).exec();
    if (!nft) throw new BadRequestException('NFT not found');
    await this.nftModel.findByIdAndUpdate(id, { generatorDraft: false });
    return { success: true };
  }

  // ═════════════════════ HELPERS ═════════════════════

  private calculateCredits(supply: number, steps: number = 1): number {
    const baseCredits = 1;
    const supplyMultiplier = Math.min(supply / 10, 5);
    const stepsMultiplier = steps;
    return Math.ceil(baseCredits * supplyMultiplier * stepsMultiplier);
  }

  private formatNFTResponse(nft: NFTDocument): any {
    const network = this.configService.get<string>('HEDERA_NETWORK') || 'testnet';
    return {
      id: nft._id.toString(),
      prompt: nft.prompt,
      modelId: nft.modelId,
      supply: nft.supply,
      styles: nft.styles,
      imageUrl: nft.imageUrl,
      ipfsImageUrl: nft.ipfsImageUrl || null,
      tokenURI: nft.tokenURI || null,
      userId: nft.userId,
      isDeployed: nft.isDeployed,
      transactionHash: nft.transactionHash || null,
      contractAddress: nft.contractAddress || null,
      tokenId: nft.tokenId || null,
      hederaTokenId: nft.hederaTokenId || null,
      hederaSerialNumber: nft.hederaSerialNumber || null,
      hashscanUrl: nft.transactionHash
        ? `https://hashscan.io/${network}/transaction/${nft.transactionHash}`
        : null,
      web3Minted: nft.web3Minted || false,
      web3TxHash: nft.web3TxHash || null,
      solanaMinted: nft.solanaMinted || false,
      solanaTxHash: nft.solanaTxHash || null,
      metadata: nft.metadata,
      creditsUsed: nft.creditsUsed,
      createdAt: nft.createdAt.toISOString(),
      updatedAt: nft.updatedAt.toISOString(),
    };
  }
}
