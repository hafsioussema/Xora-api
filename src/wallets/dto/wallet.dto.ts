import { ApiProperty, ApiPropertyOptional } from '@nestjs/swagger';
import { ChainType } from '../schemas/wallet.schema';

/**
 * DTO for connecting a new wallet
 */
export class ConnectWalletDto {
  @ApiProperty({
    description: 'Wallet address (format depends on chain)',
    example: '0x742d35Cc6634C0532925a3b844Bc9e7595f0bEb',
  })
  address: string;

  @ApiProperty({
    description: 'Blockchain network type',
    enum: ChainType,
    example: ChainType.ETHEREUM,
  })
  chainType: ChainType;

  @ApiPropertyOptional({
    description: 'Optional user-defined label for this wallet',
    example: 'My Trading Wallet',
  })
  label?: string;
}

/**
 * DTO for wallet verification
 */
export class VerifyWalletDto {
  @ApiProperty({
    description: 'SIWE message or Hedera signature message',
    example: 'localhost wants you to sign in...',
  })
  message: string;

  @ApiProperty({
    description: 'Cryptographic signature from wallet',
    example: '0x...',
  })
  signature: string;
}

/**
 * DTO for setting primary wallet
 */
export class SetPrimaryWalletDto {
  @ApiProperty({
    description: 'Wallet ID to set as primary',
    example: '507f1f77bcf86cd799439011',
  })
  walletId: string;
}

/**
 * DTO for wallet response
 */
export class WalletResponseDto {
  @ApiProperty()
  id: string;

  @ApiProperty()
  address: string;

  @ApiProperty({ enum: ChainType })
  chainType: ChainType;

  @ApiProperty()
  isPrimary: boolean;

  @ApiProperty()
  isVerified: boolean;

  @ApiProperty({ nullable: true })
  verifiedAt: Date | null;

  @ApiProperty({ nullable: true })
  label: string | null;

  @ApiProperty()
  createdAt: Date;

  @ApiProperty()
  updatedAt: Date;
}

/**
 * DTO for wallet list response
 */
export class WalletsListResponseDto {
  @ApiProperty({ type: [WalletResponseDto] })
  wallets: WalletResponseDto[];

  @ApiProperty({ nullable: true, type: WalletResponseDto })
  primaryWallet: WalletResponseDto | null;
}
