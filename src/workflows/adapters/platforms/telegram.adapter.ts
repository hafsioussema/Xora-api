import { Injectable, Logger, HttpException, HttpStatus } from '@nestjs/common';
import axios from 'axios';

@Injectable()
export class TelegramAdapter {
    private readonly logger = new Logger(TelegramAdapter.name);
    private readonly baseUrl = 'https://api.telegram.org/bot';

    /**
     * Validates the bot token and returns information about the bot.
     * @param token The Telegram bot token.
     * @returns The bot information if valid.
     * @throws HttpException if the token is invalid.
     */
    async getMe(token: string): Promise<any> {
        try {
            const response = await axios.get(`${this.baseUrl}${token}/getMe`);
            return response.data.result;
        } catch (error) {
            this.logger.error(`Failed to validate Telegram token: ${error.message}`);
            throw new HttpException('Invalid Telegram Bot Token', HttpStatus.BAD_REQUEST);
        }
    }

    /**
     * Sets the webhook for the bot.
     * @param token The Telegram bot token.
     * @param url The HTTPS URL to send updates to.
     * @returns The result of the operation.
     */
    async setWebhook(token: string, url: string): Promise<any> {
        try {
            const response = await axios.post(`${this.baseUrl}${token}/setWebhook`, {
                url,
            });
            this.logger.log(`Webhook set to ${url}`);
            return response.data;
        } catch (error) {
            this.logger.error(`Failed to set webhook: ${error.message}`);
            throw new HttpException('Failed to set Telegram Webhook', HttpStatus.BAD_GATEWAY);
        }
    }

    /**
     * Removes the webhook for the bot.
     * @param token The Telegram bot token.
     * @returns The result of the operation.
     */
    async deleteWebhook(token: string): Promise<any> {
        try {
            const response = await axios.post(`${this.baseUrl}${token}/deleteWebhook`);
            this.logger.log('Webhook deleted');
            return response.data;
        } catch (error) {
            this.logger.error(`Failed to delete webhook: ${error.message}`);
            throw new HttpException('Failed to delete Telegram Webhook', HttpStatus.BAD_GATEWAY);
        }
    }
}
