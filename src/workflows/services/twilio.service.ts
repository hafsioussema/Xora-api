import { Injectable, Logger } from '@nestjs/common';
import * as twilio from 'twilio';

@Injectable()
export class TwilioService {
    private readonly logger = new Logger(TwilioService.name);

    /**
     * Lists incoming phone numbers associated with the Twilio account.
     * Helpful for debugging or providing users a list of their numbers.
     */
    async listWhatsAppNumbers(accountSid: string, authToken: string): Promise<any[]> {
        try {
            const client = twilio(accountSid, authToken);
            // Twilio returns all incoming phone numbers. We filter for those that start with 'whatsapp:' or standard numbers.
            // In a real scenario, numbers enabled for WhatsApp might just be regular numbers configured for the WhatsApp Sender channel.
            const numbers = await client.incomingPhoneNumbers.list();
            return numbers;
        } catch (error: any) {
            this.logger.error(`Failed to list Twilio numbers: ${error.message}`);
            throw error;
        }
    }

    /**
     * Finds the Twilio Phone Number SID (PN...) given the exact phone number string.
     * @param phoneNumber The phone number (e.g., '+1234567890' or 'whatsapp:+1234567890')
     */
    async getPhoneNumberSid(accountSid: string, authToken: string, phoneNumber: string): Promise<string | null> {
        try {
            const client = twilio(accountSid, authToken);

            // Normalize the phone number. Users might input 'whatsapp:+1234' or just '+1234'
            const searchNumber = phoneNumber.replace('whatsapp:', '').trim();

            const numbers = await client.incomingPhoneNumbers.list({ phoneNumber: searchNumber });

            if (numbers && numbers.length > 0) {
                return numbers[0].sid;
            }

            // If strict search fails, fetch all and try generic matching
            const allNumbers = await client.incomingPhoneNumbers.list();
            const match = allNumbers.find(n => n.phoneNumber.includes(searchNumber));

            if (match) {
                return match.sid;
            }

            return null;
        } catch (error: any) {
            this.logger.error(`Error finding Phone Number SID for ${phoneNumber}: ${error.message}`);
            throw error;
        }
    }

    /**
     * Updates the SMS URL (which handles incoming WhatsApp text messages) for a specific Twilio Phone Number SID.
     */
    async configureIncomingWebhook(accountSid: string, authToken: string, phoneSid: string, webhookUrl: string): Promise<boolean> {
        try {
            const client = twilio(accountSid, authToken);

            await client.incomingPhoneNumbers(phoneSid).update({
                smsUrl: webhookUrl,
                smsMethod: 'POST' // Standard for n8n webhooks
            });

            this.logger.log(`Successfully updated webhook URL for Phone SID ${phoneSid} to ${webhookUrl}`);
            return true;
        } catch (error: any) {
            this.logger.error(`Failed to configure incoming webhook for SID ${phoneSid}: ${error.message}`);
            throw error;
        }
    }

    /**
     * Verifies the current SMS URL configuration for a Twilio Phone Number SID.
     */
    async verifyWebhookConfiguration(accountSid: string, authToken: string, phoneSid: string): Promise<string | null> {
        try {
            const client = twilio(accountSid, authToken);
            const numberDetails = await client.incomingPhoneNumbers(phoneSid).fetch();
            return numberDetails.smsUrl;
        } catch (error: any) {
            this.logger.error(`Failed to verify webhook configuration for SID ${phoneSid}: ${error.message}`);
            throw error;
        }
    }
}
