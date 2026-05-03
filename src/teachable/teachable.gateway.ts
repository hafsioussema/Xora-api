import {
    WebSocketGateway,
    WebSocketServer,
    SubscribeMessage,
    MessageBody,
    ConnectedSocket,
    OnGatewayConnection,
    OnGatewayDisconnect,
} from '@nestjs/websockets';
import { Server, Socket } from 'socket.io';
import { Injectable, UseGuards } from '@nestjs/common';
import { TeachableService } from './teachable.service';

/**
 * Teachable AI WebSocket Gateway
 * Provides real-time streaming predictions for deployed models
 */
@Injectable()
@WebSocketGateway({
    namespace: 'teachable-stream',
    cors: { origin: '*' },
})
export class TeachableGateway implements OnGatewayConnection, OnGatewayDisconnect {
    @WebSocketServer()
    server: Server;

    // Track connected clients and their API keys
    private clients: Map<string, { socket: Socket; apiKey: string; lastPrediction: number }> = new Map();

    constructor(private readonly teachableService: TeachableService) {}

    handleConnection(client: Socket) {
        console.log(`[TeachableGateway] Client connected: ${client.id}`);
    }

    handleDisconnect(client: Socket) {
        console.log(`[TeachableGateway] Client disconnected: ${client.id}`);
        this.clients.delete(client.id);
    }

    /**
     * Authenticate with API key for streaming
     */
    @SubscribeMessage('authenticate')
    async handleAuthenticate(
        @MessageBody() data: { apiKey: string },
        @ConnectedSocket() client: Socket,
    ) {
        try {
            // Validate API key by fetching model info
            const modelInfo = await this.teachableService.getApiInfo(data.apiKey);
            
            this.clients.set(client.id, {
                socket: client,
                apiKey: data.apiKey,
                lastPrediction: 0,
            });

            client.emit('authenticated', {
                success: true,
                modelName: modelInfo.name,
                modality: modelInfo.modality,
                classLabels: modelInfo.deployedClassLabels,
            });
        } catch (error) {
            client.emit('authenticated', { success: false, error: 'Invalid API key' });
            client.disconnect();
        }
    }

    /**
     * Real-time prediction stream
     * Rate limited to 30 predictions per second per client
     */
    @SubscribeMessage('predict')
    async handlePredict(
        @MessageBody() data: { input: number[] },
        @ConnectedSocket() client: Socket,
    ) {
        const clientData = this.clients.get(client.id);
        
        if (!clientData) {
            client.emit('error', { message: 'Not authenticated' });
            return;
        }

        // Rate limiting: 30 FPS max
        const now = Date.now();
        const minInterval = 1000 / 30; // 33.33ms
        
        if (now - clientData.lastPrediction < minInterval) {
            client.emit('rate_limited', { 
                message: 'Too many requests. Max 30 predictions/second.',
                retryAfter: Math.ceil(minInterval - (now - clientData.lastPrediction))
            });
            return;
        }

        clientData.lastPrediction = now;

        try {
            const result = await this.teachableService.predictWithApiKey(
                clientData.apiKey,
                data.input,
            );
            
            client.emit('prediction', {
                timestamp: now,
                predictions: result.predictions,
                modelName: result.modelName,
            });
        } catch (error: any) {
            client.emit('error', { message: error.message || 'Prediction failed' });
        }
    }

    /**
     * Batch prediction for multiple inputs
     */
    @SubscribeMessage('predictBatch')
    async handlePredictBatch(
        @MessageBody() data: { inputs: number[][] },
        @ConnectedSocket() client: Socket,
    ) {
        const clientData = this.clients.get(client.id);
        
        if (!clientData) {
            client.emit('error', { message: 'Not authenticated' });
            return;
        }

        // Limit batch size
        if (data.inputs.length > 100) {
            client.emit('error', { message: 'Batch size exceeds maximum of 100' });
            return;
        }

        try {
            const results = await Promise.all(
                data.inputs.map(input => 
                    this.teachableService.predictWithApiKey(clientData.apiKey, input)
                )
            );

            client.emit('batch_prediction', {
                timestamp: Date.now(),
                count: results.length,
                results: results.map(r => ({
                    predictions: r.predictions,
                    modelName: r.modelName,
                })),
            });
        } catch (error: any) {
            client.emit('error', { message: error.message || 'Batch prediction failed' });
        }
    }

    /**
     * Get API usage stats
     */
    @SubscribeMessage('getStats')
    async handleGetStats(@ConnectedSocket() client: Socket) {
        const clientData = this.clients.get(client.id);
        
        if (!clientData) {
            client.emit('error', { message: 'Not authenticated' });
            return;
        }

        try {
            const info = await this.teachableService.getApiInfo(clientData.apiKey) as any;
            client.emit('stats', {
                modelName: info.name,
                modality: info.modality,
                totalCalls: info.apiCallCount,
                createdAt: info.createdAt,
            });
        } catch (error: any) {
            client.emit('error', { message: error.message });
        }
    }
}
