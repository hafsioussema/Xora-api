import {
  Controller,
  Post,
  Body,
  Get,
  Param,
  Sse,
  Logger,
  HttpException,
  HttpStatus,
} from '@nestjs/common';
import { Observable, Subject } from 'rxjs';
import { map } from 'rxjs/operators';
import { BudgetGuardOrchestratorService } from './services/budget-guard-orchestrator.service';
import {
  BudgetGuardRequest,
  BudgetStreamEvent,
  ExecutionMode,
} from './interfaces/budget-guard.interface';

// ── DTOs ──

class EstimateDto {
  prompt: string;
}

class ValidateDto {
  prompt: string;
  maxBudget: number;
}

class GenerateDto {
  prompt: string;
  maxBudget: number;
  executionMode: ExecutionMode;
  maxIterations?: number;
}

class StreamInitDto {
  prompt: string;
  maxBudget: number;
  executionMode: ExecutionMode;
  maxIterations?: number;
}

/**
 * BudgetGuardController
 *
 * Endpoints:
 *   POST /api/budget-guard/estimate      — Cost estimation only
 *   POST /api/budget-guard/validate      — Validate budget against estimation
 *   POST /api/budget-guard/generate      — Full budget-guarded generation
 *   POST /api/budget-guard/stream/init   — Create streaming job
 *   GET  /api/budget-guard/stream/:jobId — SSE stream for real-time tracking
 */
@Controller('api/budget-guard')
export class BudgetGuardController {
  private readonly logger = new Logger(BudgetGuardController.name);
  private readonly jobs = new Map<string, Subject<BudgetStreamEvent>>();

  constructor(
    private readonly orchestrator: BudgetGuardOrchestratorService,
  ) {}

  /**
   * Estimate the coin cost for a prompt (no generation).
   */
  @Post('estimate')
  async estimate(@Body() dto: EstimateDto) {
    if (!dto.prompt || dto.prompt.trim().length === 0) {
      throw new HttpException('Prompt is required', HttpStatus.BAD_REQUEST);
    }

    return this.orchestrator.estimate(dto.prompt);
  }

  /**
   * Validate a budget against the estimated cost.
   */
  @Post('validate')
  async validate(@Body() dto: ValidateDto) {
    if (!dto.prompt || dto.prompt.trim().length === 0) {
      throw new HttpException('Prompt is required', HttpStatus.BAD_REQUEST);
    }
    if (dto.maxBudget == null || dto.maxBudget <= 0) {
      throw new HttpException('maxBudget must be a positive number', HttpStatus.BAD_REQUEST);
    }

    return this.orchestrator.validate(dto.prompt, dto.maxBudget);
  }

  /**
   * Full budget-guarded smart contract generation (synchronous).
   */
  @Post('generate')
  async generate(@Body() dto: GenerateDto) {
    if (!dto.prompt || dto.prompt.trim().length === 0) {
      throw new HttpException('Prompt is required', HttpStatus.BAD_REQUEST);
    }
    if (dto.maxBudget == null || dto.maxBudget <= 0) {
      throw new HttpException('maxBudget must be a positive number', HttpStatus.BAD_REQUEST);
    }
    if (dto.executionMode && !['safe', 'unlimited'].includes(dto.executionMode)) {
      throw new HttpException('executionMode must be "safe" or "unlimited"', HttpStatus.BAD_REQUEST);
    }

    const request: BudgetGuardRequest = {
      prompt: dto.prompt,
      maxBudget: dto.maxBudget,
      executionMode: dto.executionMode || 'safe',
      maxIterations: dto.maxIterations,
    };

    return this.orchestrator.generate(request);
  }

  /**
   * Initialize a streaming generation job. Returns a jobId for SSE.
   */
  @Post('stream/init')
  async streamInit(@Body() dto: StreamInitDto) {
    if (!dto.prompt || dto.prompt.trim().length === 0) {
      throw new HttpException('Prompt is required', HttpStatus.BAD_REQUEST);
    }
    if (dto.maxBudget == null || dto.maxBudget <= 0) {
      throw new HttpException('maxBudget must be a positive number', HttpStatus.BAD_REQUEST);
    }

    const jobId = `bg_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`;
    const subject = new Subject<BudgetStreamEvent>();
    this.jobs.set(jobId, subject);

    // Start generation in the background
    const request: BudgetGuardRequest = {
      prompt: dto.prompt,
      maxBudget: dto.maxBudget,
      executionMode: dto.executionMode || 'safe',
      maxIterations: dto.maxIterations,
    };

    this.orchestrator
      .generateWithEvents(request, (event) => {
        subject.next(event);
      })
      .then((result) => {
        subject.next({
          type: 'complete',
          message: result.message,
          data: result,
          tracker: result.tracker,
          timestamp: Date.now(),
        });
        subject.complete();
        this.jobs.delete(jobId);
      })
      .catch((err) => {
        subject.next({
          type: 'error',
          message: err.message || 'Unknown error',
          timestamp: Date.now(),
        });
        subject.complete();
        this.jobs.delete(jobId);
      });

    return { jobId };
  }

  /**
   * SSE stream for a running generation job.
   */
  @Sse('stream/:jobId')
  stream(@Param('jobId') jobId: string): Observable<MessageEvent> {
    const subject = this.jobs.get(jobId);
    if (!subject) {
      throw new HttpException('Job not found or already completed', HttpStatus.NOT_FOUND);
    }

    return subject.pipe(
      map((event) => ({
        data: JSON.stringify(event),
      } as MessageEvent)),
    );
  }
}
