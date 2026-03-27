import { Injectable, Logger } from '@nestjs/common';
import { ConfigService } from '@nestjs/config';
import { SecurityAuditService } from '../security-audit/security-audit.service';
import { IntegrationService } from '../integration/integration.service';
import { GoogleGenerativeAI, GenerativeModel, FunctionDeclaration, Schema, SchemaType } from '@google/generative-ai';

@Injectable()
export class ChatService {
  private genAI: GoogleGenerativeAI;
  private model: GenerativeModel;
  private readonly logger = new Logger(ChatService.name);

  constructor(
    private configService: ConfigService,
    private securityAuditService: SecurityAuditService,
    private integrationService: IntegrationService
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
              description: 'The natural language prompt describing the smart contract to generate (e.g. "Create an ERC20 token with a supply of 1000").'
            }
          },
          required: ['prompt'],
        },
      };

      const auditContractDeclaration: FunctionDeclaration = {
        name: 'auditContract',
        description: 'Audit a smart contract code for security vulnerabilities and gas optimizations.',
        parameters: {
          type: SchemaType.OBJECT,
          properties: {
            code: {
               type: SchemaType.STRING,
               description: 'The raw Solidity code to audit.'
            }
          },
          required: ['code'],
        },
      };

      this.model = this.genAI.getGenerativeModel({
        model: 'gemini-2.5-flash',
        tools: [{
          functionDeclarations: [generateContractDeclaration, auditContractDeclaration],
        }],
      });
    } else {
      this.logger.warn('GEMINI_API_KEY not set. Chatbot will not function correctly.');
    }
  }

  async processMessage(userMessage: string, history: any[] = [], contextCode?: string) {
    if (!this.model) {
      return { type: 'text', content: 'AI Service is not configured. Missing GEMINI_API_KEY.' };
    }

    try {
      this.logger.log(`🤖 Agent received message: "${userMessage.substring(0, 50)}..."`);
      
      // We format history for Gemini
      const formattedHistory = history.map(msg => ({
        role: msg.role === 'ai' ? 'model' : 'user',
        parts: [{ text: msg.content }]
      }));

      // A simple system prompt prefix for the message
      const systemContext = `[SYSTEM CONTEXT: You are a highly advanced Web3 AI Agent inside the PromptChain platform. You can generate smart contracts and audit code. Use the provided tools immediately if the user asks you to build a contract or audit code. Be concise, extremely technical, and use a cyberpunk/hacker tone (but helpful).]\n\n`;
      
      let finalMessage = userMessage;
      if (contextCode) {
        finalMessage += `\n\n[CONTEXT CODE TO AUDIT OR REFERENCE]:\n\`\`\`solidity\n${contextCode}\n\`\`\``;
      }
      
      const chat = this.model.startChat({ history: formattedHistory });
      
      this.logger.log(`Invoking Gemini model...`);
      const result = await chat.sendMessage(systemContext + finalMessage);
      const functionCalls = result.response.functionCalls();

      if (functionCalls && functionCalls.length > 0) {
        const call = functionCalls[0];
        this.logger.log(`🔧 Agent decided to use tool: ${call.name}`);
        
        // Let the frontend handle the rich widget rendering!
        // We will execute the tool in the backend and return the rich JSON instead of text.
        let actionResult = null;

        if (call.name === 'generateContract') {
            const prompt = (call.args as any).prompt;
            actionResult = await this.integrationService.analyzeAndGenerate(prompt, 2);
            // Always wrap codeGeneration as expected by the frontend
            let codeGen = actionResult?.codeGeneration;
            let wrappedData = {
              ...actionResult,
              codeGeneration: codeGen && codeGen.code ? {
                code: codeGen.code,
                blueprint: codeGen.blueprint,
                compilation: codeGen.compilation,
                iterations: codeGen.iterations,
                totalIterations: codeGen.totalIterations,
                generationTime: codeGen.generationTime,
                // Ajoutez d'autres champs utiles ici si besoin
              } : null
            };
            return {
              type: 'tool_call',
              tool: 'generateContract',
              content: `I'm generating the smart contract for you based on: "${prompt}". Please check the widget below.`,
              data: wrappedData
            };
        }
        else if (call.name === 'auditContract') {
            const code = contextCode || (call.args as any).code;
            const nameMatch = code?.match(/(?:contract|interface|library)\s+(\w+)/);
            const name = nameMatch ? nameMatch[1] : 'Unknown';
            actionResult = await this.securityAuditService.auditContract(code, name);
            
            // Attach code for IDE teleportation
            actionResult.originalCode = code;
            actionResult.contractName = name;
            
            return {
              type: 'tool_call',
              tool: 'auditContract',
              content: `I have thoroughly audited the provided smart contract code. Here is the detailed security report.`,
              data: actionResult
            };
        }
      }

      // Fallback: If no tools were called, it's a standard text response.
      const responseText = result.response.text();
      return {
        type: 'text',
        content: responseText
      };

    } catch (error) {
      this.logger.error(`Agent error: ${error.message}`);
      return {
        type: 'error',
        content: `My neural pathways encountered an error: ${error.message}`
      };
    }
  }
}
