import {
  WebSocketGateway,
  WebSocketServer,
  SubscribeMessage,
  MessageBody,
  ConnectedSocket,
  OnGatewayInit,
  OnGatewayConnection,
  OnGatewayDisconnect,
} from '@nestjs/websockets';
import { Server, Socket } from 'socket.io';
import { Logger } from '@nestjs/common';
import { JwtService } from '@nestjs/jwt';
import { ConfigService } from '@nestjs/config';
import { GeminiService } from './services/gemini.service';
import { UsersService } from '../users/users.service';

interface GeneratePayload {
  prompt: string;
  context?: string;
  currentCode?: string;
  /** Client indique qu’au moins une génération IA a déjà réussi : traiter le message comme modification sauf demande explicite de nouvelle app. */
  hasCompletedAiGeneration?: boolean;
  forceNewAnalysis?: boolean;
  /** Modèle Gemini pour la génération de code (liste blanche côté serveur). */
  codegenModelId?: string;
}

interface ConfirmPayload {
  enrichedPrompt: string;
  features: { label: string; enabled: boolean }[];
  extraInstructions?: string;
  codegenModelId?: string;
}

interface BillingDecision {
  mode: 'trial' | 'paid';
  balanceBefore: number;
  trialUsedBefore: number;
  /** True when PCTT was already pulled before streaming (paid mode). */
  prechargedPctt?: boolean;
}

const MODIFICATION_KEYWORDS = [
  'ajoute', 'ajout', 'change', 'changer', 'modifie', 'supprime', 'enleve', 'retire',
  'rends', 'rend', 'mets', 'met', 'deplace', 'remplace', 'corrige', 'fixe',
  'ameliore', 'augmente', 'reduis', 'agrandis', 'cache', 'affiche', 'inverse',
  'couleur', 'couleurs', 'fond', 'background', 'texte', 'titre',
  'add', 'remove', 'update', 'fix', 'move', 'replace', 'hide', 'show',
];

/** Phrases qui forcent une nouvelle analyse (nouveau projet), même si une app existe déjà. */
const NEW_APP_PHRASES = [
  'nouvelle application',
  'nouvelle app',
  'nouveau projet',
  'nouveau site',
  'from scratch',
  'repartir de zero',
  'repartir de zéro',
  'tout effacer',
  'efface tout',
  'recommencer',
  'nouvelle generation',
  'nouvelle génération',
  'generate a new',
  'brand new app',
  'créer une nouvelle application',
  'cree une nouvelle application',
  'refaire l\'application',
  'refaire depuis zero',
  'refaire depuis zéro',
];

function wantsFreshAnalysis(prompt: string): boolean {
  const lower = prompt.toLowerCase();
  return NEW_APP_PHRASES.some((p) => lower.includes(p));
}

function isModificationRequest(prompt: string, currentCode: string): boolean {
  if (!currentCode || currentCode.trim().length < 200) return false;
  const lowerPrompt = prompt.toLowerCase().trim();
  return MODIFICATION_KEYWORDS.some((kw) => lowerPrompt.startsWith(kw) || lowerPrompt.includes(` ${kw} `));
}

function shouldSkipAnalysis(
  prompt: string,
  currentCode: string,
  hasCompletedAiGeneration: boolean,
  forceNewAnalysis: boolean,
): boolean {
  if (forceNewAnalysis || wantsFreshAnalysis(prompt)) return false;
  const hasCode = currentCode.trim().length >= 200;
  if (!hasCode) return false;
  if (hasCompletedAiGeneration) return true;
  return isModificationRequest(prompt, currentCode);
}

@WebSocketGateway({
  cors: { origin: '*', credentials: true },
  namespace: '/',
})
export class WebMakerGateway implements OnGatewayInit, OnGatewayConnection, OnGatewayDisconnect {
  @WebSocketServer() server: Server;
  private logger: Logger = new Logger('WebMakerGateway');
  private readonly webMakerCost: number;
  private readonly freeTrialLimit: number;

  constructor(
    private readonly geminiService: GeminiService,
    private readonly jwtService: JwtService,
    private readonly configService: ConfigService,
    private readonly usersService: UsersService,
  ) {
    this.webMakerCost = Number(this.configService.get<string>('WEBMAKER_PCTT_COST', '15'));
    this.freeTrialLimit = Number(this.configService.get<string>('WEBMAKER_FREE_TRIAL_LIMIT', '3'));
  }

  afterInit() { this.logger.log('WebMaker Gateway initialized'); }
  async handleConnection(client: Socket) {
    const token = this.extractToken(client);
    if (!token) {
      client.emit('generation-error', 'Authentication required');
      client.disconnect();
      return;
    }

    try {
      const payload = await this.jwtService.verifyAsync(token, {
        secret: this.configService.get<string>('JWT_SECRET') || 'your-secret-key',
      });
      (client.data as any).userId = payload?.sub || payload?.userId;
      this.logger.log(`Client connected: ${client.id}`);
    } catch (error) {
      this.logger.warn(`WebMaker socket auth failed for client ${client.id}`);
      client.emit('generation-error', 'Invalid or expired authentication token');
      client.disconnect();
    }
  }
  handleDisconnect(client: Socket) { this.logger.log(`Client disconnected: ${client.id}`); }

  @SubscribeMessage('webmaker-generate')
  async handleGenerate(
    @MessageBody() payload: GeneratePayload,
    @ConnectedSocket() client: Socket,
  ): Promise<void> {
    const {
      prompt,
      context = '',
      currentCode = '',
      hasCompletedAiGeneration = false,
      forceNewAnalysis = false,
      codegenModelId,
    } = payload;
    this.logger.log(`Prompt received: ${prompt.substring(0, 80)}...`);
    const userId = (client.data as any).userId as string | undefined;

    try {
      if (!userId) throw new Error('Authentication required');

      if (shouldSkipAnalysis(prompt, currentCode, hasCompletedAiGeneration, forceNewAnalysis)) {
        const billingDecision = await this.ensureEligibleForGeneration(userId);
        this.logger.log('Modification / suite de session : génération directe (sans analyse)');
        client.emit('generation-start');
        await this.runCodeGeneration(prompt, context, currentCode, client, userId, billingDecision, codegenModelId);
        return;
      }

      // New generation: analyze first, then wait for user confirmation via modal
      this.logger.log('Analyzing prompt...');
      const analysis = await this.geminiService.analyzePrompt(prompt, {
        codegenModelId,
      });
      this.logger.log(`Analysis complete: type=${analysis.detectedType}, stack=${analysis.recommendedStack}`);

      client.emit('analysis-result', {
        enrichedPrompt: analysis.enrichedPrompt,
        appName: analysis.appName,
        detectedType: analysis.detectedType,
        recommendedStack: analysis.recommendedStack,
        recommendedDb: analysis.recommendedDb,
        recommendedArch: analysis.recommendedArch,
        features: analysis.features,
      });
      // Now we wait for 'webmaker-confirm-generate' from the client
    } catch (error) {
      client.emit('generation-error', (error as Error).message);
      this.logger.error('Analysis error:', error);
    }
  }

  @SubscribeMessage('webmaker-confirm-generate')
  async handleConfirmGenerate(
    @MessageBody() payload: ConfirmPayload,
    @ConnectedSocket() client: Socket,
  ): Promise<void> {
    const { enrichedPrompt, features, extraInstructions, codegenModelId } = payload;
    this.logger.log('User confirmed config, generating code...');
    const userId = (client.data as any).userId as string | undefined;

    try {
      if (!userId) throw new Error('Authentication required');
      const billingDecision = await this.ensureEligibleForGeneration(userId);

      // Build final prompt from confirmed config
      const enabledFeatures = features.filter(f => f.enabled).map(f => f.label);
      let finalPrompt = enrichedPrompt;

      if (enabledFeatures.length > 0) {
        finalPrompt += `\n\nRequired features:\n${enabledFeatures.map(f => `- ${f}`).join('\n')}`;
      }
      if (extraInstructions && extraInstructions.trim()) {
        finalPrompt += `\n\nAdditional user instructions: ${extraInstructions}`;
      }

      client.emit('generation-start');
      await this.runCodeGeneration(finalPrompt, '', '', client, userId, billingDecision, codegenModelId);
    } catch (error) {
      client.emit('generation-error', (error as Error).message);
      this.logger.error('Generation error:', error);
    }
  }

  private async runCodeGeneration(
    prompt: string,
    context: string,
    currentCode: string,
    client: Socket,
    userId: string,
    billingDecision: BillingDecision,
    codegenModelId?: string,
  ): Promise<void> {
    let billingState: BillingDecision = { ...billingDecision };
    if (billingDecision.mode === 'paid') {
      const d = await this.usersService.deductPcttBalanceById(userId, this.webMakerCost);
      if (!d.success) {
        throw new Error(d.error || 'PCTT payment failed before generation');
      }
      billingState = { ...billingDecision, prechargedPctt: true };
    }

    await this.geminiService.generateCodeStream(
      prompt, context, currentCode,
      (chunk) => client.emit('generation-chunk', chunk),
      async (completeCode) => {
        try {
          let description = 'Component generated successfully.';
          const prior = typeof currentCode === 'string' ? currentCode.trim() : '';
          try {
            description = await this.geminiService.generateDescription(prompt, completeCode, {
              priorCode: prior.length >= 80 ? prior : undefined,
              codegenModelId,
            });
          } catch { /* fallback */ }

          const billingSummary = await this.settleGenerationBilling(userId, billingState);
          client.emit('generation-complete', {
            code: completeCode,
            description: `${description}\n\n${billingSummary}`,
          });
          this.logger.log('Code generation completed');
        } catch (e: any) {
          if (billingState.prechargedPctt) {
            const refund = await this.usersService.refundPcttBalanceById(userId, this.webMakerCost);
            if (!refund.success) {
              this.logger.error(`[Billing][web-maker] refund after completion error failed: ${refund.error}`);
            }
          }
          client.emit('generation-error', e?.message || 'Generation completion failed');
          this.logger.error('Code generation completion error:', e);
        }
      },
      (error) => {
        if (billingState.prechargedPctt) {
          void this.usersService.refundPcttBalanceById(userId, this.webMakerCost).then((refund) => {
            if (!refund.success) {
              this.logger.error(`[Billing][web-maker] refund after stream error failed: ${refund.error}`);
            }
          });
        }
        client.emit('generation-error', error.message);
        this.logger.error('Code generation error:', error);
      },
      { codegenModelId },
    );
  }

  private extractToken(client: Socket): string | null {
    const authToken = client.handshake.auth?.token;
    if (typeof authToken === 'string' && authToken.trim()) {
      return authToken.trim().replace(/^Bearer\s+/i, '');
    }

    const headerToken = client.handshake.headers?.authorization;
    if (typeof headerToken === 'string' && headerToken.startsWith('Bearer ')) {
      return headerToken.slice(7).trim();
    }

    return null;
  }

  private async ensureEligibleForGeneration(userId: string): Promise<BillingDecision> {
    const user = await this.usersService.findById(userId);
    if (!user) {
      throw new Error('User not found');
    }

    const trialUsed = user.webMakerTrialUsed ?? 0;
    if (trialUsed < this.freeTrialLimit) {
      this.logger.log(
        `[Billing][web-maker] user=${userId} eligible mode=trial trialUsed=${trialUsed}/${this.freeTrialLimit}`,
      );
      return { mode: 'trial', balanceBefore: 0, trialUsedBefore: trialUsed };
    }

    // Fetch live on-chain PCTT balance from Hedera testnet mirror node
    const pcttBalance = await this.usersService.getPcttBalanceById(userId);
    if (pcttBalance < this.webMakerCost) {
      throw new Error(
        `Insufficient PCTT balance. Required: ${this.webMakerCost} PCTT, current: ${pcttBalance} PCTT.`,
      );
    }

    this.logger.log(
      `[Billing][web-maker] user=${userId} eligible mode=paid trialUsed=${trialUsed}/${this.freeTrialLimit} pcttBalance=${pcttBalance} nextCharge=${this.webMakerCost}`,
    );
    return { mode: 'paid', balanceBefore: pcttBalance, trialUsedBefore: trialUsed };
  }

  private async settleGenerationBilling(userId: string, billingDecision: BillingDecision): Promise<string> {
    if (billingDecision.mode === 'trial') {
      const trial = await this.usersService.consumeWebMakerTrialById(userId, this.freeTrialLimit);
      if (trial.success) {
        this.logger.log(
          `[Billing][web-maker] user=${userId} mode=trial consumed=1 trialUsed=${trial.trialsUsed}/${this.freeTrialLimit} trialRemaining=${trial.trialsRemaining} balanceUnchanged=${billingDecision.balanceBefore}`,
        );
        return `Free trial applied (${trial.trialsUsed}/${this.freeTrialLimit} used, ${trial.trialsRemaining} remaining).`;
      }
      // In race conditions, fallback to paid mode.
      this.logger.warn(
        `[Billing][web-maker] user=${userId} trial-race detected trialUsedBefore=${billingDecision.trialUsedBefore}/${this.freeTrialLimit} fallback=paid`,
      );
    }

    if (billingDecision.prechargedPctt) {
      const newBal = await this.usersService.getPcttBalanceById(userId);
      this.logger.log(
        `[Billing][web-maker] user=${userId} mode=paid precharged=true balanceAfter=${newBal}`,
      );
      return `${this.webMakerCost} PCTT charged. New balance: ${newBal} PCTT.`;
    }

    const deduction = await this.usersService.deductPcttBalanceById(userId, this.webMakerCost);
    if (!deduction.success) {
      throw new Error(deduction.error || 'Billing failed after generation');
    }

    this.logger.log(
      `[Billing][web-maker] user=${userId} mode=paid chargedPctt=${this.webMakerCost} balanceBefore=${billingDecision.balanceBefore} balanceAfter=${deduction.newBalance}`,
    );

    return `${this.webMakerCost} PCTT charged. New balance: ${deduction.newBalance} PCTT.`;
  }
}
