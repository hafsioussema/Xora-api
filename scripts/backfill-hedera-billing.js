const mongoose = require('mongoose');
const dotenv = require('dotenv');

dotenv.config();

function isHederaAccountId(value) {
  if (!value) return false;
  return /^\d+\.\d+\.\d+$/.test(String(value).trim());
}

function normalizeNetwork(value) {
  const normalized = String(value || '').trim().toLowerCase();
  if (normalized === 'mainnet' || normalized === 'testnet' || normalized === 'previewnet') {
    return normalized;
  }
  return 'testnet';
}

function parseArgs(argv) {
  const args = new Set(argv.slice(2));
  return {
    apply: args.has('--apply'),
    verbose: args.has('--verbose'),
  };
}

async function main() {
  const { apply, verbose } = parseArgs(process.argv);
  const mongoUri = process.env.MONGODB_URI;
  if (!mongoUri) {
    throw new Error('Missing MONGODB_URI environment variable');
  }

  const hederaNetwork = normalizeNetwork(process.env.HEDERA_NETWORK);
  await mongoose.connect(mongoUri);

  const usersCollection = mongoose.connection.collection('users');
  const users = await usersCollection.find({}, {
    projection: {
      _id: 1,
      email: 1,
      walletAddress: 1,
      hederaAccountId: 1,
      hederaNetwork: 1,
    },
  }).toArray();

  const report = {
    scanned: users.length,
    alreadyCanonical: 0,
    backfillCandidates: 0,
    migrated: 0,
    skippedInvalidHederaField: 0,
    missingHederaLink: 0,
    failed: 0,
  };

  const unresolved = [];

  for (const user of users) {
    const walletAddress = user.walletAddress ? String(user.walletAddress).trim() : null;
    const hederaAccountId = user.hederaAccountId ? String(user.hederaAccountId).trim() : null;

    const hasValidHederaField = isHederaAccountId(hederaAccountId);
    const hasInvalidHederaField = !!hederaAccountId && !hasValidHederaField;
    const walletIsHedera = isHederaAccountId(walletAddress);

    if (hasValidHederaField) {
      report.alreadyCanonical += 1;
      if (apply && !user.hederaNetwork) {
        await usersCollection.updateOne(
          { _id: user._id },
          { $set: { hederaNetwork } },
        );
      }
      continue;
    }

    if (hasInvalidHederaField) {
      report.skippedInvalidHederaField += 1;
      unresolved.push({
        userId: String(user._id),
        email: user.email || null,
        reason: 'invalid_hedera_account_id_field',
        walletAddress,
        hederaAccountId,
      });
      continue;
    }

    if (walletIsHedera) {
      report.backfillCandidates += 1;
      if (apply) {
        try {
          const updateResult = await usersCollection.updateOne(
            {
              _id: user._id,
              $or: [{ hederaAccountId: null }, { hederaAccountId: { $exists: false } }],
            },
            {
              $set: {
                hederaAccountId: walletAddress,
                hederaNetwork,
              },
            },
          );

          if (updateResult.modifiedCount > 0) {
            report.migrated += 1;
          }
        } catch (error) {
          report.failed += 1;
          unresolved.push({
            userId: String(user._id),
            email: user.email || null,
            reason: 'migration_failed',
            walletAddress,
            error: error.message,
          });
        }
      }
      continue;
    }

    report.missingHederaLink += 1;
    unresolved.push({
      userId: String(user._id),
      email: user.email || null,
      reason: walletAddress ? 'wallet_address_not_hedera_format' : 'wallet_not_linked',
      walletAddress,
      hederaAccountId,
    });
  }

  const mode = apply ? 'APPLY' : 'DRY-RUN';
  console.log(`\n[PCTT Hedera Backfill] Mode: ${mode}`);
  console.log(`[PCTT Hedera Backfill] Network default: ${hederaNetwork}`);
  console.log(`[PCTT Hedera Backfill] Scanned: ${report.scanned}`);
  console.log(`[PCTT Hedera Backfill] Already canonical: ${report.alreadyCanonical}`);
  console.log(`[PCTT Hedera Backfill] Backfill candidates: ${report.backfillCandidates}`);
  console.log(`[PCTT Hedera Backfill] Migrated: ${report.migrated}`);
  console.log(`[PCTT Hedera Backfill] Missing Hedera link: ${report.missingHederaLink}`);
  console.log(`[PCTT Hedera Backfill] Invalid hederaAccountId field: ${report.skippedInvalidHederaField}`);
  console.log(`[PCTT Hedera Backfill] Failed: ${report.failed}`);

  if (unresolved.length > 0) {
    const preview = unresolved.slice(0, 25);
    console.log(`\n[PCTT Hedera Backfill] Unresolved sample (${preview.length}/${unresolved.length}):`);
    for (const row of preview) {
      console.log(JSON.stringify(row));
    }
    if (verbose && unresolved.length > preview.length) {
      const remaining = unresolved.slice(25);
      for (const row of remaining) {
        console.log(JSON.stringify(row));
      }
    }
  }

  await mongoose.disconnect();
}

main().catch(async (error) => {
  console.error('\n[PCTT Hedera Backfill] Failed');
  console.error(error.message || error);
  try {
    await mongoose.disconnect();
  } catch {
    // ignore
  }
  process.exit(1);
});
