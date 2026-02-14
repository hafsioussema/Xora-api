import { Controller, Post, Body, Logger, Req, Res } from '@nestjs/common';
import { IntegrationService } from './integration.service';
import { IsString, IsNotEmpty, IsOptional, IsNumber, IsEnum } from 'class-validator';
import { Request, Response } from 'express';

class GenerateSmartContractDto {
  @IsString()
  @IsNotEmpty()
  prompt: string;

  @IsOptional()
  @IsNumber()
  maxIterations?: number;

  @IsOptional()
  @IsEnum(['ai', 'template'])
  mode?: 'ai' | 'template';
}

@Controller('integration')
export class IntegrationController {
  private readonly logger = new Logger(IntegrationController.name);

  constructor(private integrationService: IntegrationService) { }

  /**
   * POST /api/integration/analyze-and-generate
   * Complete end-to-end: Analysis → Code Generation
   */
  @Post('analyze-and-generate')
  async analyzeAndGenerate(
    @Body() request: GenerateSmartContractDto,
  ): Promise<any> {
    this.logger.log(`🔄 Received integration request`);

    const response = await this.integrationService.generateFromUserIntent(
      request.prompt,
      request.maxIterations || 3,
      request.mode || 'ai', // Default to 'ai' if not provided
    );

    return {
      ...response,
      message: response.success
        ? '✅ Smart contract generated successfully'
        : '❌ Generation failed - see iterations for details',
    };
  }

  /**
   * POST /api/integration/analyze-and-generate/stream
   * Stream progress + code tokens via SSE
   */
  @Post('analyze-and-generate/stream')
  async analyzeAndGenerateStream(
    @Body() request: GenerateSmartContractDto,
    @Req() req: Request,
    @Res() res: Response,
  ): Promise<void> {
    this.logger.log(`🔄 Received streaming integration request`);

    res.setHeader('Content-Type', 'text/event-stream');
    res.setHeader('Cache-Control', 'no-cache, no-transform');
    res.setHeader('Connection', 'keep-alive');
    res.setHeader('X-Accel-Buffering', 'no');
    res.flushHeaders?.();

    let closed = false;
    let heartbeat: ReturnType<typeof setInterval> | null = null;
    req.on('close', () => {
      closed = true;
      if (heartbeat) {
        clearInterval(heartbeat);
        heartbeat = null;
      }
    });

    const sendEvent = (event: string, data: any) => {
      if (closed) {
        return;
      }
      res.write(`event: ${event}\n`);
      res.write(`data: ${JSON.stringify(data)}\n\n`);
    };

    heartbeat = setInterval(() => {
      if (closed) {
        return;
      }
      res.write(`event: ping\n`);
      res.write(`data: {"timestamp":${Date.now()}}\n\n`);
    }, 15000);

    try {
      sendEvent('progress', {
        step: 'analysis',
        status: 'start',
        message: 'Starting streaming generation',
        timestamp: Date.now(),
      });

      const response = await this.integrationService.generateFromUserIntent(
        request.prompt,
        request.maxIterations || 3,
        request.mode || 'ai',
        (event) => sendEvent('progress', event),
      );

      const code = response.codeGeneration?.code || '';
      const tokens = code.split(/(\s+)/).filter((token) => token.length > 0);

      sendEvent('progress', {
        step: 'code_stream',
        status: 'start',
        message: 'Streaming generated code',
        timestamp: Date.now(),
      });

      for (const token of tokens) {
        if (closed) {
          break;
        }
        sendEvent('code', { token });
      }

      sendEvent('done', {
        response,
        timestamp: Date.now(),
      });
      if (heartbeat) {
        clearInterval(heartbeat);
        heartbeat = null;
      }
      res.end();
    } catch (error) {
      sendEvent('error', {
        message: error.message || 'Streaming failed',
        timestamp: Date.now(),
      });
      if (heartbeat) {
        clearInterval(heartbeat);
        heartbeat = null;
      }
      res.end();
    }
  }

  /**
   * POST /api/integration/validate
   * Validate analysis before generation
   */
  @Post('validate')
  async validate(@Body() request: { prompt: string }): Promise<any> {
    this.logger.log(`✓ Validating integration`);

    // Quick analysis
    const response = await this.integrationService.generateFromUserIntent(
      request.prompt,
      1, // Just validate, don't regenerate
    );

    const validation = await this.integrationService.validateIntegration(
      response.analysis,
    );

    return {
      analysis: response.analysis,
      validation,
      ready: validation.compatible,
    };
  }
}
