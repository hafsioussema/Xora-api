import { Injectable, Logger } from '@nestjs/common';
import { ConfigService } from '@nestjs/config';
import { SecurityAuditService } from '../security-audit/security-audit.service';
import { IntegrationService } from '../integration/integration.service';
import { ChainMigrationService } from '../migration/services/chain-migration.service';
import { ChainDetectorService } from '../migration/services/chain-detector.service';
import { MigrationCostService } from '../migration/services/migration-cost.service';
import { UsersService } from '../users/users.service';
import {
  CHAIN_REGISTRY,
  BlockchainEcosystem,
} from '../migration/interfaces/migration.interface';
import { GoogleGenerativeAI, GenerativeModel, FunctionDeclaration, Schema, SchemaType } from '@google/generative-ai';
import {
  ChatPendingConfirmationService,
  PendingChatPayload,
} from './chat-pending-confirmation.service';
import { computeAuditToolPct, computeGenerationToolPctEstimate } from './chat-cost.utils';

const CHAT_FLAT_FEE_PCTT = 2;
const BUY_PCT_PATH = '/smart-contract';

function wantsMigrationIntent(message: string): boolean {
  const t = message.toLowerCase();
  if (
    /\b(migrat|migration|cross[-\s]?chain|port\s+(?:this|the|ce|le|my)|chain\s*migrat)\b/i.test(t)
  ) {
    return true;
  }
  if (
    /\b(translate|convert|adapt|porter|adapter)\b/i.test(t) &&
    /\b(chain|blockchain|hedera|solana|evm|solidity)\b/i.test(t)
  ) {
    return true;
  }
  const chains = Object.keys(CHAIN_REGISTRY) as BlockchainEcosystem[];
  return chains.some((c) => {
    const re = new RegExp(
      `\\b(to|vers|toward|sur)\\s+${c}\\b|\\b${c}\\s+(chain|network)\\b`,
      'i',
    );
    return re.test(t);
  });
}

function wantsNewsIntent(message: string): boolean {
  const t = message.toLowerCase();
  const newsKeywords = /\b(news|actualité|actualites|nouvelles|latest|what\s+is\s+new|what's\s+new|crypto\s+news|blockchain\s+news|quoi\s+de\s+neuf|dernières\s+infos)\b/i;
  const cryptoContext = /\b(crypto|bitcoin|ethereum|blockchain|defi|nft|market|prix|price)\b/i;
  
  if (newsKeywords.test(t)) {
    return true;
  }
  // Match questions like "what's happening in crypto?" or "give me crypto updates"
  if (/\b(what|give|show|display|get|fetch)\b/i.test(t) && cryptoContext.test(t)) {
    return true;
  }
  return false;
}

function extractCodeFence(message: string): string | null {
  const fence = /```(?:solidity|rust|move|cairo|typescript|javascript)?\s*([\s\S]*?)```/gi;
  let best = '';
  let m: RegExpExecArray | null;
  while ((m = fence.exec(message)) !== null) {
    const block = (m[1] || '').trim();
    if (
      block.length > best.length &&
      block.length > 30 &&
      /contract\s+\w+|interface\s+\w+|pragma\s+solidity|fn\s+\w+|\bmodule\s+\w+/i.test(block)
    ) {
      best = block;
    }
  }
  return best || null;
}

function extractTargetEcosystem(message: string): BlockchainEcosystem | null {
  const lower = message.toLowerCase();
  const chains = [...(Object.keys(CHAIN_REGISTRY) as BlockchainEcosystem[])].sort(
    (a, b) => b.length - a.length,
  );
  for (const c of chains) {
    if (new RegExp(`\\b(to|vers|toward|into|sur)\\s+${c}\\b`, 'i').test(lower)) {
      return c;
    }
  }
  for (const c of chains) {
    if (new RegExp(`(→|->)\\s*${c}\\b`, 'i').test(lower)) {
      return c;
    }
  }
  for (const c of chains) {
    if (new RegExp(`\\b${c}\\b`, 'i').test(lower)) {
      return c;
    }
  }
  return null;
}

@Injectable()
export class ChatService {
  private genAI: GoogleGenerativeAI;
  private model: GenerativeModel;
  private readonly logger = new Logger(ChatService.name);

  constructor(
    private configService: ConfigService,
    private securityAuditService: SecurityAuditService,
    private integrationService: IntegrationService,
    private chainMigrationService: ChainMigrationService,
    private chainDetector: ChainDetectorService,
    private migrationCostService: MigrationCostService,
    private usersService: UsersService,
    private pendingStore: ChatPendingConfirmationService,
  ) {
    const apiKey = this.configService.get<string>('GEMINI_API_KEY');
    if (apiKey) {
      this.genAI = new GoogleGenerativeAI(apiKey);

      const generateContractDeclaration: FunctionDeclaration = {
        name: 'generateContract',
        description: 'Generate a smart contract based on user natural language requirements.',
        parameters: {
          type: SchemaType.OBJECT,
          properties: {
            prompt: {
              type: SchemaType.STRING,
              description:
                'The natural language prompt describing the smart contract to generate (e.g. "Create an ERC20 token with a supply of 1000").',
            },
          },
          required: ['prompt'],
        },
      };

      const auditContractDeclaration: FunctionDeclaration = {
        name: 'auditContract',
        description:
          'Audit smart contract source for security and gas. Prefer attached context code when present.',
        parameters: {
          type: SchemaType.OBJECT,
          properties: {
            code: {
              type: SchemaType.STRING,
              description: 'Raw source only if no context attachment.',
            },
          },
          required: ['code'],
        },
      };

      const migrateContractDeclaration: FunctionDeclaration = {
        name: 'migrateContract',
        description:
          'REQUIRED whenever the user wants to move, migrate, port, translate, convert, or adapt smart contract SOURCE CODE from one blockchain to another (any language/VM). You CAN and MUST use this tool — never reply that migration is impossible or unsupported. Target may be EVM (ethereum, polygon, bsc, hedera) or non-EVM (solana, aptos, etc.).',
        parameters: {
          type: SchemaType.OBJECT,
          properties: {
            targetChain: {
              type: SchemaType.STRING,
              description:
                'Target id: ethereum, hedera, solana, aptos, sui, starknet, algorand, polygon, bsc, avalanche, tron, near, cosmos, polkadot, cardano, ton',
            },
            sourceChain: {
              type: SchemaType.STRING,
              description: 'Optional source chain; omit for auto-detect.',
            },
            sourceCode: {
              type: SchemaType.STRING,
              description: 'Full pasted source if no slash-attached context.',
            },
            customInstructions: {
              type: SchemaType.STRING,
              description: 'Optional (HTS, SPL, patterns, etc.).',
            },
          },
          required: ['targetChain'],
        },
      };

      this.model = this.genAI.getGenerativeModel({
        model: 'gemini-2.5-flash',
        tools: [
          {
            functionDeclarations: [
              generateContractDeclaration,
              auditContractDeclaration,
              migrateContractDeclaration,
            ],
          },
        ],
      });
    } else {
      this.logger.warn('GEMINI_API_KEY not set. Chatbot will not function correctly.');
    }
  }

  async processMessage(
    userMessage: string,
    history: any[] = [],
    contextCode?: string,
    userId?: string,
    options?: { pendingConfirmationId?: string },
  ) {
    if (options?.pendingConfirmationId) {
      if (!userId) {
        return {
          type: 'text',
          content: 'Sign in is required to confirm a paid action.',
          skipFlatChatFee: true,
        };
      }
      return this.executeConfirmedPending(userId, options.pendingConfirmationId);
    }

    if (!this.model) {
      return { type: 'text', content: 'AI Service is not configured. Missing GEMINI_API_KEY.' };
    }

    try {
      this.logger.log(`🤖 Agent received message: "${userMessage.substring(0, 50)}..."`);

      const formattedHistory = history.map((msg) => ({
        role: msg.role === 'ai' ? 'model' : 'user',
        parts: [{ text: msg.content }],
      }));

      const systemContext = `[SYSTEM CONTEXT — PromptChain Omni-Chain Agent]
Hard rules:
1) If the user asks to migrate, port, translate, convert, or adapt contract code between chains/languages, you MUST call the tool \`migrateContract\` with the correct targetChain (see tool schema). Do this even if source is already Solidity and target is Ethereum (still call the tool for platform tuning).
2) NEVER say you "cannot" migrate, port, or move contracts between blockchains — that is false; the platform runs a migration pipeline.
3) For new contracts from scratch use \`generateContract\`. For security review use \`auditContract\`.
4) When [CONTEXT CODE] blocks exist, pass that code via migrateContract (omit sourceCode if attach only) or auditContract.

Tone: concise, technical, cyberpunk/hacker but helpful.

`;

      let finalMessage = userMessage;
      if (contextCode) {
        finalMessage += `\n\n[CONTEXT CODE — use for audit/migration tools]:\n\`\`\`\n${contextCode}\n\`\`\``;
      }

      const codeForHeuristic = (contextCode || extractCodeFence(userMessage) || '').trim();
      const targetHeuristic = extractTargetEcosystem(userMessage);

      const chat = this.model.startChat({ history: formattedHistory });

      // Check for news intent before calling Gemini
      if (wantsNewsIntent(userMessage)) {
        this.logger.log(`📰 News intent detected, fetching crypto news...`);
        return this.fetchAndReturnNews();
      }

      this.logger.log(`Invoking Gemini model...`);
      const result = await chat.sendMessage(systemContext + finalMessage);
      let functionCalls = result.response.functionCalls();

      if (
        (!functionCalls || functionCalls.length === 0) &&
        wantsMigrationIntent(userMessage) &&
        codeForHeuristic &&
        targetHeuristic
      ) {
        this.logger.log(
          `🔧 Migration heuristic: model returned no tool call; synthesizing migrateContract for ${targetHeuristic}`,
        );
        functionCalls = [
          {
            name: 'migrateContract',
            args: {
              targetChain: targetHeuristic,
              sourceCode: contextCode ? undefined : codeForHeuristic,
              customInstructions: userMessage.replace(/```[\s\S]*?```/g, ' ').trim().slice(0, 2000),
            },
          } as any,
        ];
      }

      if (functionCalls && functionCalls.length > 0) {
        const call = functionCalls[0];
        this.logger.log(`🔧 Agent decided to use tool: ${call.name}`);

        if (call.name === 'generateContract') {
          const prompt = (call.args as any).prompt as string;
          if (!prompt?.trim()) {
            return {
              type: 'text',
              content: 'Describe what to generate (contract type, business rules).',
              skipFlatChatFee: true,
            };
          }
          const toolPct = computeGenerationToolPctEstimate(prompt);
          return this.offerPaidToolConfirm(
            userId,
            { tool: 'generateContract', prompt },
            'Contract generation (estimate)',
            toolPct,
          );
        }

        if (call.name === 'auditContract') {
          const code = contextCode || (call.args as any).code;
          if (!code?.trim()) {
            return {
              type: 'text',
              content:
                'I need source code to audit. Paste it here or type `/` to attach a saved contract, then ask for the audit.',
              skipFlatChatFee: true,
            };
          }
          const nameMatch = code?.match(/(?:contract|interface|library)\s+(\w+)/);
          const name = nameMatch ? nameMatch[1] : 'Unknown';
          const toolPct = computeAuditToolPct(code);
          return this.offerPaidToolConfirm(
            userId,
            { tool: 'auditContract', code, contractName: name },
            'Security audit (same pricing as the Audit page)',
            toolPct,
          );
        }

        if (call.name === 'migrateContract') {
          const args = call.args as {
            targetChain?: string;
            sourceChain?: string;
            sourceCode?: string;
            customInstructions?: string;
          };
          const code = (contextCode || args.sourceCode || '').trim();
          if (!code) {
            return {
              type: 'text',
              content:
                'Cross-chain migration requires contract source. Paste it or use `/` to attach a saved contract, then specify the target chain (e.g. Hedera, Solana, Polygon).',
              skipFlatChatFee: true,
            };
          }

          const targetKey = args.targetChain?.toLowerCase()?.trim() as BlockchainEcosystem;
          if (!targetKey || !CHAIN_REGISTRY[targetKey]) {
            const valid = Object.keys(CHAIN_REGISTRY).join(', ');
            return {
              type: 'text',
              content: `Unknown target chain. Supported values: ${valid}`,
              skipFlatChatFee: true,
            };
          }

          let explicitSource = args.sourceChain?.toLowerCase()?.trim() as BlockchainEcosystem | undefined;
          if (explicitSource && !CHAIN_REGISTRY[explicitSource]) {
            explicitSource = undefined;
          }

          const detected = this.chainDetector.detectChain(code);
          const sourceForCost = explicitSource || detected.detectedChain;

          const costEstimation = this.migrationCostService.estimateCost(code, sourceForCost, targetKey, {
            optimizeForTarget: true,
            includeTests: false,
            customInstructions: args.customInstructions,
          });
          const toolPct = costEstimation.estimatedCost;

          return this.offerPaidToolConfirm(
            userId,
            {
              tool: 'migrateContract',
              sourceCode: code,
              explicitSource,
              targetChain: targetKey,
              customInstructions: args.customInstructions,
            },
            'Cross-chain migration (engine)',
            toolPct,
            [
              costEstimation.difficultyLabel,
              costEstimation.breakdown.base,
              ...costEstimation.breakdown.options,
            ],
          );
        }
      }

      const responseText = result.response.text();
      return {
        type: 'text',
        content: responseText,
      };
    } catch (error) {
      this.logger.error(`Agent error: ${error.message}`);
      return {
        type: 'error',
        content: `My neural pathways encountered an error: ${error.message}`,
      };
    }
  }

  private async fetchAndReturnNews(): Promise<any> {
    try {
      // Import HttpService dynamically or use axios directly
      const axios = (await import('axios')).default;
      
      // Fetch from our own news endpoint (using dynamic port for Docker/Prod support)
      const port = process.env.PORT || 3001;
      const response = await axios.get(`http://127.0.0.1:${port}/api/news?limit=5`);
      const articles = response.data?.articles || [];
      
      if (articles.length === 0) {
        return {
          type: 'text',
          content: 'No crypto news available at the moment. Try again later.',
          skipFlatChatFee: true,
        };
      }
      
      // Format articles for structured display
      const formattedArticles = articles.map((article: any, index: number) => ({
        id: String(index + 1),
        title: article.title,
        summary: article.body?.substring(0, 150) || article.title,
        imageUrl: article.imageurl,
        url: article.url,
        source: article.source_info?.name || 'Crypto News',
        publishedAt: new Date(article.published_on * 1000).toLocaleDateString(),
      }));
      
      return {
        type: 'news',
        content: `📰 **Latest Crypto Intelligence**\n\nHere are the top ${formattedArticles.length} stories from the blockchain ecosystem:`,
        newsData: {
          articles: formattedArticles,
          total: formattedArticles.length,
        },
        skipFlatChatFee: true,
      };
    } catch (error) {
      this.logger.error('Failed to fetch news:', error.message);
      return {
        type: 'text',
        content: 'Sorry, I could not fetch the latest crypto news right now. Try again later.',
        skipFlatChatFee: true,
      };
    }
  }

  private async offerPaidToolConfirm(
    userId: string | undefined,
    payload: PendingChatPayload,
    toolLabel: string,
    toolPct: number,
    breakdownLabels?: string[],
  ) {
    const chatFee = CHAT_FLAT_FEE_PCTT;
    const total = toolPct + chatFee;
    if (!userId) {
      return {
        type: 'text',
        content:
          'Sign in to run generation, audit, or migration from chat (paid in PCTT).',
        skipFlatChatFee: true,
      };
    }
    const balance = await this.usersService.getPcttBalanceById(userId);
    if (balance < total) {
      return {
        type: 'text',
        content:
          `**Insufficient PCTT balance**\n\n` +
          `- ${toolLabel}: **${toolPct} PCTT**\n` +
          `- Chat session: **${chatFee} PCTT**\n` +
          `- **Total required: ${total} PCTT**\n` +
          `- Your balance: **${balance} PCTT**\n\n` +
          `Buy PCTT from **[Smart Contract](${BUY_PCT_PATH})** (buy coins), then try again.`,
        skipFlatChatFee: true,
        insufficientBalance: true,
        requiredPct: total,
        availablePct: balance,
        buyPctPath: BUY_PCT_PATH,
      };
    }

    const pendingId = this.pendingStore.create(userId, payload, {
      chat: chatFee,
      tool: toolPct,
      total,
      breakdownLabels,
    });

    let extra = '';
    if (breakdownLabels?.length) {
      extra = '\n\n_Detail:_ ' + breakdownLabels.filter(Boolean).join(' · ');
    }

    return {
      type: 'cost_confirm',
      pendingConfirmationId: pendingId,
      tool: payload.tool,
      content:
        `**Omni-Chain quote — confirmation required**\n\n` +
        `- ${toolLabel}: **${toolPct} PCTT**\n` +
        `- Chat session: **${chatFee} PCTT**\n` +
        `- **Total: ${total} PCTT** (current balance **${balance} PCTT** → **${balance - total} PCTT** after execution)\n` +
        extra +
        `\n\nClick **Confirm** below or send **yes** / **confirm**.`,
      costs: { chat: chatFee, tool: toolPct, total, balance },
      buyPctPath: BUY_PCT_PATH,
      skipFlatChatFee: true,
    };
  }

  private async executeConfirmedPending(userId: string, pendingId: string) {
    const rec = this.pendingStore.consume(userId, pendingId);
    if (!rec) {
      return {
        type: 'text',
        content:
          'This quote has expired or is invalid. Start the request again (generation, audit, or migration) for a new quote.',
        skipFlatChatFee: true,
      };
    }
    const { costs, payload } = rec;
    const balance = await this.usersService.getPcttBalanceById(userId);
    if (balance < costs.total) {
      return {
        type: 'text',
        content:
          `**Insufficient PCTT balance**\n\n**${costs.total} PCTT** required (you have **${balance} PCTT**). ` +
          `Buy PCTT from **[Smart Contract](${BUY_PCT_PATH})**.`,
        skipFlatChatFee: true,
        insufficientBalance: true,
        requiredPct: costs.total,
        availablePct: balance,
        buyPctPath: BUY_PCT_PATH,
      };
    }

    switch (payload.tool) {
      case 'generateContract':
        return this.runPaidGenerate(payload.prompt, userId, costs.tool);
      case 'auditContract':
        return this.runPaidAudit(payload.code, payload.contractName, userId, costs.tool);
      case 'migrateContract':
        return this.runPaidMigrate(payload, userId, costs.tool);
      default:
        return { type: 'error', content: 'Unknown action.', skipFlatChatFee: true };
    }
  }

  private async runPaidGenerate(prompt: string, userId: string, toolPct: number) {
    if (userId && toolPct > 0) {
      const deduct = await this.usersService.deductPcttBalanceById(userId, toolPct);
      if (!deduct.success) {
        return {
          type: 'text',
          content:
            `**Payment failed**\n\n${deduct.error || 'Could not charge PCTT.'} ` +
            `Buy or approve PCTT from **[Smart Contract](${BUY_PCT_PATH})**, then try again.`,
          skipFlatChatFee: true,
        };
      }
    }

    const actionResult = await this.integrationService.analyzeAndGenerate(prompt, 2, userId);
    if (!actionResult?.success || !actionResult?.codeGeneration?.code) {
      if (userId && toolPct > 0) {
        await this.usersService.refundPcttBalanceById(userId, toolPct);
      }
      return {
        type: 'text',
        content:
          actionResult?.message ||
          'Generation failed. Your PCTT tool fee was refunded. Retry or clarify your prompt.',
        skipFlatChatFee: true,
      };
    }
    const pcttNewBalance = await this.usersService.getPcttBalanceById(userId);
    const codeGen = actionResult?.codeGeneration;
    const wrappedData = {
      ...actionResult,
      codeGeneration:
        codeGen && codeGen.code
          ? {
              code: codeGen.code,
              blueprint: codeGen.blueprint,
              compilation: codeGen.compilation,
              iterations: codeGen.iterations,
              totalIterations: codeGen.totalIterations,
              generationTime: codeGen.generationTime,
            }
          : null,
      pctToolCost: toolPct,
      pcttNewBalance,
    };
    return {
      type: 'tool_call',
      tool: 'generateContract',
      content: `Contract generated (charged **${toolPct} PCTT** tool + **${CHAT_FLAT_FEE_PCTT} PCTT** chat session).`,
      data: wrappedData,
    };
  }

  private async runPaidAudit(code: string, name: string, userId: string, toolPct: number) {
    if (userId && toolPct > 0) {
      const deduct = await this.usersService.deductPcttBalanceById(userId, toolPct);
      if (!deduct.success) {
        return {
          type: 'text',
          content:
            `**Payment failed**\n\n${deduct.error || 'Could not charge PCTT.'} ` +
            `Buy or approve PCTT from **[Smart Contract](${BUY_PCT_PATH})**, then try again.`,
          skipFlatChatFee: true,
        };
      }
    }

    let actionResult: unknown;
    try {
      actionResult = await this.securityAuditService.auditContract(code, name);
    } catch (e: any) {
      if (userId && toolPct > 0) {
        await this.usersService.refundPcttBalanceById(userId, toolPct);
      }
      throw e;
    }
    const ar = actionResult as unknown as Record<string, unknown>;
    ar.originalCode = code;
    ar.contractName = name;
    const pcttNewBalance = await this.usersService.getPcttBalanceById(userId);
    (actionResult as any).pctToolCost = toolPct;
    (actionResult as any).pcttNewBalance = pcttNewBalance;
    return {
      type: 'tool_call',
      tool: 'auditContract',
      content: `Audit complete (charged **${toolPct} PCTT** tool + **${CHAT_FLAT_FEE_PCTT} PCTT** chat session).`,
      data: actionResult,
    };
  }

  private async runPaidMigrate(
    payload: Extract<PendingChatPayload, { tool: 'migrateContract' }>,
    userId: string,
    toolPct: number,
  ) {
    if (userId && toolPct > 0) {
      const deduct = await this.usersService.deductPcttBalanceById(userId, toolPct);
      if (!deduct.success) {
        return {
          type: 'text',
          content:
            `**Payment failed**\n\n${deduct.error || 'Could not charge PCTT.'} ` +
            `Buy or approve PCTT from **[Smart Contract](${BUY_PCT_PATH})**, then try again.`,
          skipFlatChatFee: true,
        };
      }
    }

    try {
      const migResult = await this.chainMigrationService.migrateContract({
        sourceCode: payload.sourceCode,
        sourceChain: payload.explicitSource,
        targetChain: payload.targetChain,
        preserveComments: true,
        optimizeForTarget: true,
        includeTests: false,
        customInstructions: payload.customInstructions,
      });
      const pcttNewBalance = await this.usersService.getPcttBalanceById(userId);
      const detected = this.chainDetector.detectChain(payload.sourceCode);
      const sourceForCost = payload.explicitSource || detected.detectedChain;
      return {
        type: 'tool_call',
        tool: 'migrateContract',
        content: `Migration **${sourceForCost}** → **${payload.targetChain}** complete (~${migResult.stats?.confidenceScore}% confidence). Charged **${toolPct} PCTT** + **${CHAT_FLAT_FEE_PCTT} PCTT** chat session.`,
        data: {
          ...migResult,
          pcttCost: toolPct,
          pcttNewBalance,
          resolvedSourceChain: sourceForCost,
          targetChainId: payload.targetChain,
        },
      };
    } catch (err: any) {
      this.logger.error(`migrateContract confirmed run failed: ${err?.message}`);
      if (userId && toolPct > 0) {
        await this.usersService.refundPcttBalanceById(userId, toolPct);
      }
      return {
        type: 'text',
        content: `Migration failed: ${err?.message || 'unknown error'}. Your PCTT tool fee was refunded.`,
        skipFlatChatFee: true,
      };
    }
  }
}
