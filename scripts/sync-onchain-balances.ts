import { Client, AccountId, PrivateKey, TokenId, TransferTransaction } from '@hashgraph/sdk';
import * as mongoose from 'mongoose';
import * as dotenv from 'dotenv';
import * as path from 'path';

// Load environment variables
dotenv.config({ path: path.join(__dirname, '..', '.env') });

const MONGODB_URI = process.env.MONGODB_URI;
const TREASURY_ACCOUNT_ID = process.env.TREASURY_ACCOUNT_ID;
const TREASURY_PRIVATE_KEY = process.env.TREASURY_PRIVATE_KEY;
const PCTT_TOKEN_ID = process.env.PCTT_TOKEN_ID;

if (!MONGODB_URI || !TREASURY_ACCOUNT_ID || !TREASURY_PRIVATE_KEY || !PCTT_TOKEN_ID) {
  console.error('Missing required environment variables (MONGODB_URI, TREASURY_ACCOUNT_ID, TREASURY_PRIVATE_KEY, PCTT_TOKEN_ID)');
  process.exit(1);
}

// User Schema (Partial)
const userSchema = new mongoose.Schema({
  email: String,
  walletAddress: String,
  pctBalance: Number,
}, { strict: false });

const User = mongoose.model('User', userSchema);

async function main() {
  console.log('🔄 Starting MongoDB -> On-Chain PCTT sync...');

  // Initialize Hedera Client
  const client = Client.forTestnet();
  client.setOperator(
    AccountId.fromString(TREASURY_ACCOUNT_ID!),
    PrivateKey.fromString(TREASURY_PRIVATE_KEY!)
  );

  const tokenId = TokenId.fromString(PCTT_TOKEN_ID!);

  // Connect to MongoDB
  await mongoose.connect(MONGODB_URI!);
  console.log('✅ Connected to MongoDB');

  // Find users with pctBalance > 0
  const users = await User.find({ pctBalance: { $gt: 0 } });
  console.log(`Found ${users.length} user(s) with virtual pctBalance > 0`);

  for (const user of users) {
    console.log(`-------------------------------------------------`);
    console.log(`👤 User: ${user.email} (Virtual Balance: ${user.pctBalance} PCTT)`);

    if (!user.walletAddress) {
      console.log('⚠️ No Hedera walletAddress linked. Skipping.');
      continue;
    }

    try {
      const receiverAccountId = AccountId.fromString(user.walletAddress);

      // Attempt the transfer. Note: If the token is not associated by the receiver,
      // this transaction will fail with TOKEN_NOT_ASSOCIATED_TO_ACCOUNT.
      const transaction = new TransferTransaction()
        .addTokenTransfer(tokenId, client.operatorAccountId!, -(user.pctBalance!))
        .addTokenTransfer(tokenId, receiverAccountId, user.pctBalance!)
        .freezeWith(client);

      console.log(`⏳ Sending ${user.pctBalance} PCTT to ${user.walletAddress}...`);
      
      const txResponse = await transaction.execute(client);
      const receipt = await txResponse.getReceipt(client);
      
      console.log(`✅ Success! TxId: ${txResponse.transactionId.toString()} | Status: ${receipt.status}`);

      // Update MongoDB: set pctBalance to 0 (since it is now on-chain)
      // Or we can add an onChainMigrated flag
      await User.updateOne(
        { _id: user._id },
        { 
          $set: { pctBalance: 0, pcttMigratedOnChain: true }, 
          $push: { 
            migrationLogs: { 
              migratedAmount: user.pctBalance,
              date: new Date(),
              txId: txResponse.transactionId.toString()
            }
          }
        }
      );
      
      console.log(`✅ MongoDB updated: virtual balance cleared.`);

    } catch (error: any) {
      if (error.status?.toString() === 'TOKEN_NOT_ASSOCIATED_TO_ACCOUNT') {
        console.log(`⚠️ User ${user.walletAddress} has not associated the PCTT token. They must associate it first!`);
      } else {
        console.error(`❌ Error migrating user ${user.email}:`, error.message || error);
      }
    }
  }

  console.log(`-------------------------------------------------`);
  console.log('🎉 Sync complete.');
  await mongoose.disconnect();
  process.exit(0);
}

main().catch(err => {
  console.error('Fatal error:', err);
  mongoose.disconnect();
  process.exit(1);
});
