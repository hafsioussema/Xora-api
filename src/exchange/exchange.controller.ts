import {
  Controller,
  Post,
  Get,
  Body,
  Param,
  Query,
  Req,
  UseGuards,
  HttpException,
  HttpStatus,
  Logger,
} from '@nestjs/common';
import { ApiTags, ApiOperation, ApiResponse, ApiBearerAuth, ApiBody } from '@nestjs/swagger';
import { JwtAuthGuard } from '../auth/guards/jwt-auth.guard';
import { ExchangeService } from './exchange.service';
import { HederaMirrorService } from './hedera-mirror.service';

@ApiTags('Exchange')
@Controller('exchange')
export class ExchangeController {
  private readonly logger = new Logger(ExchangeController.name);

  constructor(
    private readonly exchangeService: ExchangeService,
    private readonly mirrorService: HederaMirrorService,
  ) {}

  /**
   * GET /api/exchange/rate
   * Get current PCTT/HBAR exchange rate (public)
   */
  @Get('rate')
  @ApiOperation({ summary: 'Get PCTT/HBAR exchange rate' })
  @ApiResponse({ status: 200, description: 'Current exchange rate' })
  getRate() {
    return this.exchangeService.getRate();
  }

  /**
   * POST /api/exchange/quote
   * Get a price quote for a buy or sell (public)
   */
  @Post('quote')
  @ApiOperation({ summary: 'Get exchange quote' })
  @ApiBody({
    schema: {
      properties: {
        direction: { type: 'string', enum: ['buy', 'sell'] },
        amount: { type: 'number', description: 'HBAR amount (buy) or PCTT amount (sell)' },
      },
    },
  })
  @ApiResponse({ status: 200, description: 'Exchange quote' })
  getQuote(@Body() body: { direction: 'buy' | 'sell'; amount: number }) {
    if (!body.direction || !['buy', 'sell'].includes(body.direction)) {
      throw new HttpException('direction must be "buy" or "sell"', HttpStatus.BAD_REQUEST);
    }
    if (!body.amount || body.amount <= 0) {
      throw new HttpException('amount must be a positive number', HttpStatus.BAD_REQUEST);
    }
    return this.exchangeService.getQuote(body.direction, body.amount);
  }

  /**
   * POST /api/exchange/confirm-buy
   * Confirm HBAR→PCTT purchase after user has sent HBAR to treasury
   * Requires JWT authentication
   */
  @Post('confirm-buy')
  @UseGuards(JwtAuthGuard)
  @ApiBearerAuth('JWT')
  @ApiOperation({
    summary: 'Confirm HBAR→PCTT buy',
    description: 'After user sends HBAR to treasury via HashConnect, call this to verify payment and receive PCTT on-chain',
  })
  @ApiBody({
    schema: {
      properties: {
        hbarTxId: { type: 'string', description: 'Hedera transaction ID of HBAR transfer' },
        amountHbar: { type: 'number', description: 'Amount of HBAR sent' },
        userAccountId: { type: 'string', description: 'User Hedera account ID (0.0.xxx)' },
      },
    },
  })
  @ApiResponse({ status: 200, description: 'Buy confirmed, PCTT transferred on-chain' })
  @ApiResponse({ status: 400, description: 'Verification failed' })
  async confirmBuy(
    @Req() req: any,
    @Body() body: { hbarTxId: string; amountHbar: number; userAccountId: string },
  ) {
    const userId = req.user?.userId || req.user?.sub;
    if (!userId) {
      throw new HttpException('User ID not found in JWT', HttpStatus.UNAUTHORIZED);
    }
    if (!body.hbarTxId || !body.amountHbar || !body.userAccountId) {
      throw new HttpException('hbarTxId, amountHbar and userAccountId are required', HttpStatus.BAD_REQUEST);
    }

    this.logger.log(`💰 Buy request from user ${userId}: ${body.amountHbar} HBAR | tx: ${body.hbarTxId}`);

    const result = await this.exchangeService.confirmBuy(
      userId,
      body.userAccountId,
      body.hbarTxId,
      body.amountHbar,
    );

    if (!result.success) {
      throw new HttpException(result.error || 'Buy failed', HttpStatus.BAD_REQUEST);
    }

    return result;
  }

  /**
   * POST /api/exchange/initiate-sell
   * Create a sell order (PCTT→HBAR). Returns treasury info for user to send PCTT.
   */
  @Post('initiate-sell')
  @UseGuards(JwtAuthGuard)
  @ApiBearerAuth('JWT')
  @ApiOperation({
    summary: 'Initiate PCTT→HBAR sell',
    description: 'Creates a sell order. Returns treasury account for user to send PCTT via HashConnect.',
  })
  @ApiBody({
    schema: {
      properties: {
        amountPctt: { type: 'number', description: 'Amount of PCTT to sell' },
        userAccountId: { type: 'string', description: 'User Hedera account ID (0.0.xxx)' },
      },
    },
  })
  @ApiResponse({ status: 200, description: 'Sell order created' })
  async initiateSell(
    @Req() req: any,
    @Body() body: { amountPctt: number; userAccountId: string },
  ) {
    const userId = req.user?.userId || req.user?.sub;
    if (!userId) {
      throw new HttpException('User ID not found in JWT', HttpStatus.UNAUTHORIZED);
    }
    if (!body.amountPctt || !body.userAccountId) {
      throw new HttpException('amountPctt and userAccountId are required', HttpStatus.BAD_REQUEST);
    }

    const result = await this.exchangeService.initiateSell(userId, body.userAccountId, body.amountPctt);

    if ('error' in result) {
      throw new HttpException(result.error, HttpStatus.BAD_REQUEST);
    }

    return result;
  }

  /**
   * POST /api/exchange/confirm-sell
   * Confirm PCTT→HBAR sell after user has sent PCTT to treasury
   */
  @Post('confirm-sell')
  @UseGuards(JwtAuthGuard)
  @ApiBearerAuth('JWT')
  @ApiOperation({
    summary: 'Confirm PCTT→HBAR sell',
    description: 'After user sends PCTT to treasury, call this to verify and receive HBAR on-chain',
  })
  @ApiBody({
    schema: {
      properties: {
        orderId: { type: 'string', description: 'Sell order ID from initiate-sell' },
        pcttTxId: { type: 'string', description: 'Hedera transaction ID of PCTT transfer' },
      },
    },
  })
  @ApiResponse({ status: 200, description: 'Sell confirmed, HBAR transferred' })
  async confirmSell(
    @Req() req: any,
    @Body() body: { orderId: string; pcttTxId: string },
  ) {
    const userId = req.user?.userId || req.user?.sub;
    if (!userId) {
      throw new HttpException('User ID not found in JWT', HttpStatus.UNAUTHORIZED);
    }
    if (!body.orderId || !body.pcttTxId) {
      throw new HttpException('orderId and pcttTxId are required', HttpStatus.BAD_REQUEST);
    }

    const result = await this.exchangeService.confirmSell(userId, body.orderId, body.pcttTxId);

    if (!result.success) {
      throw new HttpException(result.error || 'Sell failed', HttpStatus.BAD_REQUEST);
    }

    return result;
  }

  /**
   * GET /api/exchange/balance/:accountId
   * Get on-chain PCTT and HBAR balance for an account (public)
   */
  @Get('balance/:accountId')
  @ApiOperation({ summary: 'Get on-chain PCTT and HBAR balance' })
  @ApiResponse({ status: 200, description: 'Account balances' })
  async getBalance(@Param('accountId') accountId: string) {
    return this.exchangeService.getOnChainBalance(accountId);
  }

  /**
   * GET /api/exchange/token-status/:accountId
   * Check if the user has associated the PCTT token (public)
   */
  @Get('token-status/:accountId')
  @ApiOperation({ summary: 'Check PCTT token association status' })
  async getTokenStatus(@Param('accountId') accountId: string) {
    const tokenId = this.exchangeService.getRate().tokenId;
    const isAssociated = await this.mirrorService.isTokenAssociated(accountId, tokenId);
    return { accountId, tokenId, isAssociated };
  }

  /**
   * GET /api/exchange/allowance-status/:accountId
   * Check the user's allowance for the treasury to pull PCTT (public)
   */
  @Get('allowance-status/:accountId')
  @ApiOperation({ summary: 'Check PCTT token allowance status' })
  async getAllowanceStatus(@Param('accountId') accountId: string) {
    const tokenId = this.exchangeService.getRate().tokenId;
    const treasuryId = process.env.PCT_TREASURY_ACCOUNT_ID;
    if (!treasuryId) {
      throw new HttpException('Treasury account not configured', HttpStatus.INTERNAL_SERVER_ERROR);
    }
    const allowance = await this.mirrorService.getTokenAllowance(accountId, treasuryId, tokenId);
    return { accountId, tokenId, spenderId: treasuryId, allowance };
  }

  /**
   * GET /api/exchange/history
   * Get exchange order history for the authenticated user
   */
  @Get('history')
  @UseGuards(JwtAuthGuard)
  @ApiBearerAuth('JWT')
  @ApiOperation({ summary: 'Get exchange order history' })
  async getHistory(@Req() req: any, @Query('limit') limit?: string) {
    const userId = req.user?.userId || req.user?.sub;
    if (!userId) {
      throw new HttpException('User ID not found in JWT', HttpStatus.UNAUTHORIZED);
    }
    const orders = await this.exchangeService.getOrderHistory(userId, parseInt(limit || '20', 10));
    return { orders };
  }
}
