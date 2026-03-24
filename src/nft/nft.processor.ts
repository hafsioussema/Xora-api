import { Processor, WorkerHost } from '@nestjs/bullmq';
import { Job } from 'bullmq';
import { NFTService } from './nft.service';

@Processor('nft-generation')
export class NFTProcessor extends WorkerHost {
  constructor(private readonly nftService: NFTService) {
    super();
  }

  async process(job: Job<any, any, string>): Promise<any> {
    try {
      // Defer to the NFTService to process the single image job logic 
      const nft = await this.nftService.processSingleNFTGeneration(job.data);
      return nft;
    } catch (error: any) {
      console.error(`[NFTProcessor] Job ${job.id} failed:`, error.message);
      throw error;
    }
  }
}
