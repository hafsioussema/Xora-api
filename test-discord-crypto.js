const crypto = require('crypto');

const { publicKey, privateKey } = crypto.generateKeyPairSync('ed25519');

const rawPublicKeyHex = publicKey.export({ format: 'der', type: 'spki' }).toString('hex').slice(-64);

console.log('Test logic to reconstruct key from raw hex:');
const prefix = '302a300506032b6570032100';
const reconstructedKey = crypto.createPublicKey({
  key: Buffer.from(prefix + rawPublicKeyHex, 'hex'),
  format: 'der',
  type: 'spki'
});

const timestamp = '12345';
const body = '{"type":1}';
const message = Buffer.from(timestamp + body);

const signature = crypto.sign(null, message, privateKey);

const isVerified = crypto.verify(null, message, reconstructedKey, signature);
console.log('Verified:', isVerified);
