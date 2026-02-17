import { Injectable, BadRequestException, InternalServerErrorException } from '@nestjs/common';
import { InjectModel } from '@nestjs/mongoose';
import { Model } from 'mongoose';
import { NFT, NFTDocument } from './schemas/nft.schema';
import { GenerateNFTDto, NFTGenerationResponseDto } from './dto/nft.dto';
import { User } from '../users/schemas/user.schema';

@Injectable()
export class NFTService {
  constructor(
    @InjectModel(NFT.name) private nftModel: Model<NFTDocument>,
    @InjectModel(User.name) private userModel: Model<User>,
  ) { }

  async getOrCreateDefaultUser(): Promise<string> {
    // Try to find existing default user
    let defaultUser = await this.userModel.findOne({ email: 'demo@promptchain.com' });

    if (!defaultUser) {
      // Create default user if it doesn't exist
      defaultUser = new this.userModel({
        email: 'demo@promptchain.com',
        firstName: 'Demo',
        lastName: 'User',
        role: 'user',
        password: 'demo123456', // Add required password field
        credits: 1000, // Give demo user plenty of credits
      });
      await defaultUser.save();
    }

    return defaultUser._id.toString();
  }

  async generateNFT(userId: string, generateNFTDto: GenerateNFTDto): Promise<NFTGenerationResponseDto> {
    // Check user credits
    const user = await this.userModel.findById(userId);
    if (!user) {
      throw new BadRequestException('User not found');
    }

    const creditsNeeded = this.calculateCredits(generateNFTDto.supply, generateNFTDto.steps);
    if (user.credits < creditsNeeded) {
      throw new BadRequestException(`Insufficient credits. Needed: ${creditsNeeded}, Available: ${user.credits}`);
    }

    try {
      // Generate NFT using AI service
      const generatedNFTs = await this.generateWithAI(generateNFTDto);

      // Save NFTs to database
      const savedNFTs = [];
      for (const nftData of generatedNFTs) {
        const nft = new this.nftModel({
          ...nftData,
          userId,
          creditsUsed: creditsNeeded / generatedNFTs.length,
        });
        const savedNFT = await nft.save();
        savedNFTs.push(savedNFT);
      }

      // Update user credits
      await this.userModel.findByIdAndUpdate(
        userId,
        { $inc: { credits: -creditsNeeded } },
        { new: true },
      );

      return {
        success: true,
        nfts: savedNFTs.map(nft => this.formatNFTResponse(nft)),
        creditsUsed: creditsNeeded,
        remainingCredits: user.credits - creditsNeeded,
      };
    } catch (error) {
      console.error('NFT Generation Error:', error);
      throw new InternalServerErrorException('Failed to generate NFT');
    }
  }

  async getUserNFTs(userId: string): Promise<any[]> {
    const nfts = await this.nftModel
      .find({ userId })
      .sort({ createdAt: -1 })
      .exec();

    return nfts.map(nft => this.formatNFTResponse(nft));
  }

  async getUserNFTsByMultipleIds(userIds: string[]): Promise<any[]> {
    const nfts = await this.nftModel
      .find({ userId: { $in: userIds } })
      .sort({ createdAt: -1 })
      .exec();

    return nfts.map(nft => this.formatNFTResponse(nft));
  }

  async getAllNFTs(): Promise<any[]> {
    const nfts = await this.nftModel
      .find()
      .sort({ createdAt: -1 })
      .limit(50)
      .exec();

    return nfts.map(nft => this.formatNFTResponse(nft));
  }

  async getNFTById(id: string): Promise<any> {
    const nft = await this.nftModel.findById(id).exec();
    if (!nft) {
      throw new BadRequestException('NFT not found');
    }
    return this.formatNFTResponse(nft);
  }

  private async generateWithAI(generateNFTDto: GenerateNFTDto): Promise<Partial<NFT>[]> {
    // This is where you'd integrate with actual AI services like:
    // - DALL-E, Midjourney, Stable Diffusion, etc.
    // For now, we'll simulate the generation process

    const { prompt, modelId, supply, styles, steps = 1 } = generateNFTDto;
    const generatedNFTs: Partial<NFT>[] = [];

    // Simulate AI generation delay
    await new Promise(resolve => setTimeout(resolve, 2000));

    // Generate mock NFTs based on supply
    for (let i = 0; i < (generateNFTDto.singleImage ? 1 : supply); i++) {
      const imageUrl = await this.generateImage(prompt, modelId, styles, i);

      generatedNFTs.push({
        prompt,
        modelId,
        supply: generateNFTDto.singleImage ? supply : 1,
        styles,
        imageUrl,
        metadata: {
          name: `${prompt.split(' ').slice(0, 3).join(' ')} #${i + 1}`,
          description: `AI-generated NFT using ${modelId} model. Prompt: "${prompt}"`,
          attributes: [
            {
              trait_type: 'Model',
              value: modelId,
            },
            {
              trait_type: 'Generation',
              value: steps === 1 ? 'Single Step' : 'Multi Step',
            },
            ...(styles.length > 0 ? [{
              trait_type: 'Style',
              value: styles.join(', '),
            }] : []),
          ],
        },
      });
    }

    return generatedNFTs;
  }

  private async generateImage(prompt: string, modelId: string, styles: string[], index: number): Promise<string> {
    // In a real implementation, this would call an AI image generation service
    // For demo purposes, we'll return placeholder images

    // Simulate different models producing different results
    const modelMap: { [key: string]: string } = {
      'VeloGen': 'velogen',
      'NebulaForge XL': 'nebulaforge',
      'Visionary Forge': 'visionary',
      'Dall-E': 'dalle',
      'GPT-4o': 'gpt4o',
    };

    const modelKey = modelMap[modelId] || 'default';

    // Use existing placeholder images or generate URLs
    const placeholderImages = [
      '/images/art1.png',
      '/images/art2.png',
      // Add more placeholder images as needed
    ];

    // For demo, cycle through placeholder images
    const imageUrl = placeholderImages[index % placeholderImages.length];

    // In production, this would be:
    // const response = await axios.post('https://api.ai-service.com/generate', {
    //   prompt,
    //   model: modelId,
    //   style: styles,
    //   index,
    // });
    // return response.data.imageUrl;

    return imageUrl;
  }

  private calculateCredits(supply: number, steps: number = 1): number {
    // Credit calculation logic
    const baseCredits = 1;
    const supplyMultiplier = Math.min(supply / 10, 5); // Cap at 5x for large supplies
    const stepsMultiplier = steps;

    return Math.ceil(baseCredits * supplyMultiplier * stepsMultiplier);
  }

  private formatNFTResponse(nft: NFTDocument): any {
    return {
      id: nft._id.toString(),
      prompt: nft.prompt,
      modelId: nft.modelId,
      supply: nft.supply,
      styles: nft.styles,
      imageUrl: nft.imageUrl,
      userId: nft.userId,
      isDeployed: nft.isDeployed,
      transactionHash: nft.transactionHash,
      contractAddress: nft.contractAddress,
      tokenId: nft.tokenId,
      metadata: nft.metadata,
      creditsUsed: nft.creditsUsed,
      createdAt: nft.createdAt.toISOString(),
      updatedAt: nft.updatedAt.toISOString(),
    };
  }
}
