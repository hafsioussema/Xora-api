import { Injectable, BadRequestException, Logger } from '@nestjs/common';
import { ConfigService } from '@nestjs/config';

@Injectable()
export class DiscordService {
    private readonly logger = new Logger(DiscordService.name);

    constructor(private configService: ConfigService) { }

    /**
     * Créer credential Discord HTTP Header Auth dans n8n
     */
    async createDiscordCredential(
        botToken: string,
        name: string
    ): Promise<string> {
        const n8nUrl = this.configService.get('N8N_URL') || 'http://localhost:5678/api/v1';
        const n8nApiKey = this.configService.get('N8N_API_KEY');

        this.logger.log(`Creating Discord credential in n8n: ${name}`);

        const response = await fetch(`${n8nUrl}/credentials`, {
            method: 'POST',
            headers: {
                'X-N8N-API-KEY': n8nApiKey,
                'Content-Type': 'application/json'
            },
            body: JSON.stringify({
                name: name,
                type: 'discordBotApi',
                data: {
                    botToken: botToken
                }
            })
        });

        if (!response.ok) {
            const errorText = await response.text();
            this.logger.error(`Failed to create Discord credential: ${errorText}`);
            throw new BadRequestException('Failed to create Discord credential');
        }

        const data = await response.json();
        return data.id as string;
    }

    /**
     * Valider Bot Token Discord
     */
    async validateBotToken(botToken: string): Promise<boolean> {
        try {
            const response = await fetch('https://discord.com/api/v10/users/@me', {
                headers: {
                    'Authorization': `Bot ${botToken}`
                }
            });

            return response.ok;
        } catch {
            return false;
        }
    }

    /**
     * Enregistrer une Slash Command globale pour /chat
     */
    async registerChatCommand(applicationId: string, botToken: string): Promise<void> {
        this.logger.log(`Registering /chat command for app ${applicationId}`);
        const response = await fetch(`https://discord.com/api/v10/applications/${applicationId}/commands`, {
            method: 'POST',
            headers: {
                'Authorization': `Bot ${botToken}`,
                'Content-Type': 'application/json'
            },
            body: JSON.stringify({
                name: "chat",
                description: "Envoyer un message au workflow",
                type: 1, // CHAT_INPUT
                options: [
                    {
                        name: "message",
                        description: "Le message à envoyer",
                        type: 3, // STRING
                        required: true
                    }
                ]
            })
        });

        if (!response.ok) {
            const errorText = await response.text();
            this.logger.error(`Failed to register slash command: ${errorText}`);
        } else {
            this.logger.log(`Successfully registered /chat command for app ${applicationId}`);
        }
    }

    /**
     * Récupérer info du bot
     */
    async getBotInfo(botToken: string): Promise<{
        id: string;
        username: string;
        discriminator: string;
        avatar: string;
    }> {
        const response = await fetch('https://discord.com/api/v10/users/@me', {
            headers: {
                'Authorization': `Bot ${botToken}`
            }
        });

        if (!response.ok) {
            throw new BadRequestException('Invalid Discord bot token');
        }

        return response.json();
    }

    /**
     * Générer OAuth URL pour inviter bot sur serveur
     * Permissions: Send Messages + Read Messages + Read Message History
     */
    generateInviteUrl(
        applicationId: string,
        permissions: string = '3072' // Send + Read messages
    ): string {
        const scopes = 'bot applications.commands';
        return `https://discord.com/api/oauth2/authorize?client_id=${applicationId}&permissions=${permissions}&scope=${encodeURIComponent(scopes)}`;
    }

    /**
     * Vérifier que les intents requis sont documentés
     * Note: On ne peut pas vérifier via API, juste informer l'utilisateur
     */
    getRequiredIntents(): string[] {
        return [
            'MESSAGE_CONTENT', // CRITICAL: Required to read message content
            'GUILD_MESSAGES',  // Required to receive messages in servers
            'DIRECT_MESSAGES'  // Optional: For DM support
        ];
    }
}
