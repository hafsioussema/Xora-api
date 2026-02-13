import { Injectable, Logger } from '@nestjs/common';
import { ConfigService } from '@nestjs/config';
import { createCipheriv, createDecipheriv, randomBytes } from 'crypto';

/**
 * EncryptionService
 * 
 * Provides AES-256-GCM encryption/decryption for sensitive data (e.g., OAuth tokens).
 * 
 * **Security Notes:**
 * - Uses AES-256-GCM for authenticated encryption
 * - Requires `ENCRYPTION_KEY` environment variable (32-byte base64 string)
 * - Generates unique IV (Initialization Vector) for each encryption
 * - Includes authentication tag to prevent tampering
 * 
 * **Format:** `{iv}:{authTag}:{encryptedData}` (all hex-encoded)
 * 
 * @example
 * const encrypted = encryptionService.encrypt('sensitive-token');
 * const decrypted = encryptionService.decrypt(encrypted);
 */
@Injectable()
export class EncryptionService {
    private readonly logger = new Logger(EncryptionService.name);
    private readonly algorithm = 'aes-256-gcm';
    private readonly key: Buffer;

    constructor(private readonly configService: ConfigService) {
        const keyBase64 = this.configService.get<string>('ENCRYPTION_KEY');

        if (!keyBase64) {
            throw new Error('ENCRYPTION_KEY is not set in environment variables. Generate one with: openssl rand -base64 32');
        }

        // Convert base64 key to Buffer
        this.key = Buffer.from(keyBase64, 'base64');

        // Validate key length (must be 32 bytes for AES-256)
        if (this.key.length !== 32) {
            throw new Error(`Invalid ENCRYPTION_KEY length: expected 32 bytes, got ${this.key.length}`);
        }

        this.logger.log('EncryptionService initialized with AES-256-GCM');
    }

    /**
     * Encrypt plaintext using AES-256-GCM
     * 
     * @param plaintext - Text to encrypt
     * @returns Encrypted string in format: `{iv}:{authTag}:{encryptedData}`
     * 
     * @throws Error if encryption fails
     */
    encrypt(plaintext: string): string {
        try {
            // Generate random IV (12 bytes recommended for GCM)
            const iv = randomBytes(12);

            // Create cipher
            const cipher = createCipheriv(this.algorithm, this.key, iv);

            // Encrypt
            let encrypted = cipher.update(plaintext, 'utf8', 'hex');
            encrypted += cipher.final('hex');

            // Get authentication tag (16 bytes for GCM)
            const authTag = cipher.getAuthTag();

            // Return format: iv:authTag:encryptedData
            return `${iv.toString('hex')}:${authTag.toString('hex')}:${encrypted}`;
        } catch (error) {
            this.logger.error('Encryption failed', error.stack);
            throw new Error('Failed to encrypt data');
        }
    }

    /**
     * Decrypt ciphertext using AES-256-GCM
     * 
     * @param encrypted - Encrypted string in format: `{iv}:{authTag}:{encryptedData}`
     * @returns Decrypted plaintext
     * 
     * @throws Error if decryption fails (invalid format, wrong key, or tampered data)
     */
    decrypt(encrypted: string): string {
        try {
            // Parse encrypted string
            const parts = encrypted.split(':');
            if (parts.length !== 3) {
                throw new Error('Invalid encrypted data format');
            }

            const [ivHex, authTagHex, encryptedData] = parts;

            // Convert hex strings to Buffers
            const iv = Buffer.from(ivHex, 'hex');
            const authTag = Buffer.from(authTagHex, 'hex');

            // Create decipher
            const decipher = createDecipheriv(this.algorithm, this.key, iv);
            decipher.setAuthTag(authTag);

            // Decrypt
            let decrypted = decipher.update(encryptedData, 'hex', 'utf8');
            decrypted += decipher.final('utf8');

            return decrypted;
        } catch (error) {
            this.logger.error('Decryption failed', error.stack);
            throw new Error('Failed to decrypt data. Data may be corrupted or key is incorrect.');
        }
    }
}
