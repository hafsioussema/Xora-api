const {
  AccountId,
  Client,
  Hbar,
  PrivateKey,
  TokenCreateTransaction,
  TokenSupplyType,
  TokenType,
} = require('@hashgraph/sdk');
const dotenv = require('dotenv');

dotenv.config();

function requireEnv(name) {
  const value = process.env[name];
  if (!value || !value.trim()) {
    throw new Error(`Missing required env var: ${name}`);
  }
  return value.trim();
}

function parsePositiveInt(name, fallback) {
  const raw = process.env[name];
  if (!raw || !raw.trim()) return fallback;
  const value = Number(raw);
  if (!Number.isFinite(value) || value < 0 || !Number.isInteger(value)) {
    throw new Error(`${name} must be a non-negative integer`);
  }
  return value;
}

function parseOperatorKey(rawKey) {
  const normalized = rawKey.startsWith('0x') ? rawKey.slice(2) : rawKey;

  // Try explicit parsers first to avoid ambiguous HEX parsing.
  try {
    return PrivateKey.fromStringECDSA(normalized);
  } catch {
    try {
      return PrivateKey.fromStringED25519(normalized);
    } catch {
      try {
        return PrivateKey.fromStringDer(normalized);
      } catch {
        return PrivateKey.fromString(normalized);
      }
    }
  }
}

function getClient(network) {
  switch (network) {
    case 'mainnet':
      return Client.forMainnet();
    case 'previewnet':
      return Client.forPreviewnet();
    case 'testnet':
    default:
      return Client.forTestnet();
  }
}

function getExplorerTokenUrl(network, tokenId) {
  const net = network === 'mainnet' ? 'mainnet' : network === 'previewnet' ? 'previewnet' : 'testnet';
  return `https://hashscan.io/${net}/token/${tokenId}`;
}

async function main() {
  const network = (process.env.HEDERA_NETWORK || 'testnet').toLowerCase();
  const operatorId = AccountId.fromString(requireEnv('HEDERA_OPERATOR_ID'));
  const operatorKey = parseOperatorKey(requireEnv('HEDERA_OPERATOR_KEY'));

  const tokenName = (process.env.HEDERA_TEST_TOKEN_NAME || 'PromptChain Test Coin').trim();
  const tokenSymbol = (process.env.HEDERA_TEST_TOKEN_SYMBOL || 'PCTT').trim();
  const tokenMemo = (process.env.HEDERA_TEST_TOKEN_MEMO || 'PromptChain Hedera test token').trim();

  const decimals = parsePositiveInt('HEDERA_TEST_TOKEN_DECIMALS', 2);
  const initialSupply = parsePositiveInt('HEDERA_TEST_TOKEN_INITIAL_SUPPLY', 1000000);
  const maxSupply = parsePositiveInt('HEDERA_TEST_TOKEN_MAX_SUPPLY', 0);

  if (!tokenName) throw new Error('HEDERA_TEST_TOKEN_NAME cannot be empty');
  if (!tokenSymbol) throw new Error('HEDERA_TEST_TOKEN_SYMBOL cannot be empty');

  const client = getClient(network);
  client.setOperator(operatorId, operatorKey);

  console.log(`Creating Hedera token on ${network}...`);
  console.log(`Name: ${tokenName}`);
  console.log(`Symbol: ${tokenSymbol}`);
  console.log(`Decimals: ${decimals}`);
  console.log(`Initial Supply: ${initialSupply}`);
  console.log(`Max Supply: ${maxSupply > 0 ? maxSupply : 'INFINITE'}`);

  try {
    let tx = new TokenCreateTransaction()
      .setTokenName(tokenName)
      .setTokenSymbol(tokenSymbol)
      .setTokenMemo(tokenMemo)
      .setTokenType(TokenType.FungibleCommon)
      .setTreasuryAccountId(operatorId)
      .setInitialSupply(initialSupply)
      .setDecimals(decimals)
      .setAdminKey(operatorKey.publicKey)
      .setSupplyKey(operatorKey.publicKey)
      .setMaxTransactionFee(new Hbar(30));

    if (maxSupply > 0) {
      tx = tx
        .setSupplyType(TokenSupplyType.Finite)
        .setMaxSupply(maxSupply);
    } else {
      tx = tx.setSupplyType(TokenSupplyType.Infinite);
    }

    const signedTx = await tx.freezeWith(client).sign(operatorKey);
    const submit = await signedTx.execute(client);
    const receipt = await submit.getReceipt(client);

    if (!receipt.tokenId) {
      throw new Error('Token creation succeeded but no tokenId was returned');
    }

    const tokenId = receipt.tokenId.toString();
    console.log('\nToken created successfully');
    console.log(`Token ID: ${tokenId}`);
    console.log(`Add to .env: HEDERA_TEST_TOKEN_ID=${tokenId}`);
    console.log(`Transaction ID: ${submit.transactionId.toString()}`);
    console.log(`Explorer: ${getExplorerTokenUrl(network, tokenId)}`);
  } finally {
    client.close();
  }
}

main().catch((error) => {
  console.error('\nFailed to create Hedera token');
  console.error(error?.message || error);
  process.exit(1);
});
