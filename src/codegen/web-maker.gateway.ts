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
import { GeminiService } from './services/gemini.service';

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

  constructor(private readonly geminiService: GeminiService) {}

  afterInit() { this.logger.log('WebMaker Gateway initialized'); }
  handleConnection(client: Socket) { this.logger.log(`Client connected: ${client.id}`); }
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

    try {
      if (shouldSkipAnalysis(prompt, currentCode, hasCompletedAiGeneration, forceNewAnalysis)) {
        this.logger.log('Modification / suite de session : génération directe (sans analyse)');
        client.emit('generation-start');
        await this.runCodeGeneration(prompt, context, currentCode, client, codegenModelId);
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

    try {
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
      await this.runCodeGeneration(finalPrompt, '', '', client, codegenModelId);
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
    codegenModelId?: string,
  ): Promise<void> {
    await this.geminiService.generateCodeStream(
      prompt, context, currentCode,
      (chunk) => client.emit('generation-chunk', chunk),
      async (completeCode) => {
        let description = 'Component generated successfully.';
        const prior = typeof currentCode === 'string' ? currentCode.trim() : '';
        try {
          description = await this.geminiService.generateDescription(prompt, completeCode, {
            priorCode: prior.length >= 80 ? prior : undefined,
            codegenModelId,
          });
        } catch { /* fallback */ }

        client.emit('generation-complete', { code: completeCode, description });
        this.logger.log('Code generation completed');
      },
      (error) => {
        client.emit('generation-error', error.message);
        this.logger.error('Code generation error:', error);
      },
      { codegenModelId },
    );
  }
}
