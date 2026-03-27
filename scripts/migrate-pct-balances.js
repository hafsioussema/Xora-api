/**
 * Migration script: .pct-balances.json → MongoDB users.pctBalance
 * 
 * Usage: node scripts/migrate-pct-balances.js
 */
const mongoose = require('mongoose');
const fs = require('fs');
const path = require('path');

require('dotenv').config({ path: path.join(__dirname, '..', '.env') });

const MONGODB_URI = process.env.MONGODB_URI || 'mongodb://localhost:27017/promptchain';
const JSON_FILE = path.join(__dirname, '..', '.pct-balances.json');

async function migrate() {
  console.log('🔌 Connecting to MongoDB:', MONGODB_URI);
  await mongoose.connect(MONGODB_URI);

  const db = mongoose.connection.db;
  const users = db.collection('users');

  // Step 1: Initialize pctBalance = 0 for all users who don't have it yet
  const initResult = await users.updateMany(
    { pctBalance: { $exists: false } },
    { $set: { pctBalance: 0 } }
  );
  console.log(`✅ Step 1: Initialized pctBalance=0 for ${initResult.modifiedCount} users`);

  // Step 2: Read JSON file and migrate balances
  if (!fs.existsSync(JSON_FILE)) {
    console.log('⚠️ No .pct-balances.json found — nothing to migrate');
    await mongoose.disconnect();
    return;
  }

  const balances = JSON.parse(fs.readFileSync(JSON_FILE, 'utf-8'));
  const entries = Object.entries(balances);
  console.log(`📦 Found ${entries.length} balance(s) in JSON file:`, balances);

  for (const [accountId, amount] of entries) {
    // Try to find user with this wallet address
    let user = await users.findOne({ walletAddress: accountId.toLowerCase() });

    if (!user) {
      // Hedera accountIds (0.0.xxx) might not match walletAddress format
      // Try to find user with this exact accountId
      user = await users.findOne({ walletAddress: accountId });
    }

    if (!user) {
      // No wallet linked — find the most likely main user
      // Try known main accounts
      for (const email of ['ousemahafsi@gmail.com', 'ouss@gmail.com', 'oussema@gmail.com']) {
        user = await users.findOne({ email });
        if (user) break;
      }
    }

    if (user) {
      const result = await users.updateOne(
        { _id: user._id },
        { $set: { pctBalance: amount, walletAddress: accountId } }
      );
      console.log(`✅ Migrated ${amount} PCT: ${accountId} → ${user.email} (updated: ${result.modifiedCount > 0})`);
    } else {
      console.log(`❌ No user found for accountId ${accountId} — ${amount} PCT NOT migrated`);
    }
  }

  // Step 3: Verify migration
  const withBalance = await users.find(
    { pctBalance: { $gt: 0 } },
    { projection: { email: 1, walletAddress: 1, pctBalance: 1 } }
  ).toArray();

  console.log('\n=== Users with PCT balance > 0 ===');
  withBalance.forEach(u => console.log(`  ${u.email}: ${u.pctBalance} PCT (wallet: ${u.walletAddress})`));

  // Step 4: Backup and mark JSON file as migrated
  const backupPath = JSON_FILE + '.migrated.bak';
  fs.copyFileSync(JSON_FILE, backupPath);
  console.log(`\n📁 JSON file backed up to: ${backupPath}`);

  await mongoose.disconnect();
  console.log('\n✅ Migration complete!');
}

migrate().catch(err => {
  console.error('❌ Migration failed:', err);
  process.exit(1);
});
