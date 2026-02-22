const fs = require('fs');
const path = require('path');

const srcDir = path.join(__dirname, 'src', 'n8n_templates', 'telegram');
const destDir = path.join(__dirname, 'src', 'n8n_templates', 'discord');

const templates = [
    'intelligent-assistant.json',
    'faq-bot.json',
    'lead-collector.json',
    'appointment-booking.json',
    'command-bot.json'
];

templates.forEach(file => {
    console.log(`Converting ${file} to Discord Webhook nodes (v3.0 - Crypto Signature Verification)...`);
    const content = fs.readFileSync(path.join(srcDir, file), 'utf8');
    let data = JSON.parse(content);

    // Position of nodes
    let triggerIndex = data.nodes.findIndex(n => n.type === 'n8n-nodes-base.telegramTrigger');
    let triggerName = '';
    let triggerPos = [0, 0];

    if (triggerIndex !== -1) {
        const triggerNode = data.nodes[triggerIndex];
        triggerName = triggerNode.name;
        triggerPos = triggerNode.position;

        // 1) Replace Trigger with Webhook
        data.nodes[triggerIndex] = {
            "parameters": {
                "httpMethod": "POST",
                "path": "discord-webhook-{{WEBHOOK_ID}}",
                "responseMode": "responseNode",
                "options": {
                    "rawBody": true // MUST enable rawBody for Signature Verification
                }
            },
            "id": "discord-webhook",
            "name": "Discord Webhook",
            "type": "n8n-nodes-base.webhook",
            "typeVersion": 1.1,
            "position": triggerPos,
            "webhookId": "{{WEBHOOK_ID}}"
        };
    } else {
        console.error(`No telegram trigger found in ${file}`);
        return;
    }

    // --- NODE DEFINITIONS ---
    // 2) Signature Verification Node using crypto
    const verifyNodeName = "Verify Discord Signature";
    data.nodes.push({
        "parameters": {
            "jsCode": `const crypto = require('crypto');

const RAW_BODY = $input.item.json.body;
const SIGNATURE = $input.item.json.headers['x-signature-ed25519'];
const TIMESTAMP = $input.item.json.headers['x-signature-timestamp'];
const PUBLIC_KEY = "{{PUBLIC_KEY}}"; // Injected by PromptChain

if (!SIGNATURE || !TIMESTAMP || !RAW_BODY) {
  return [{ json: { verified: false, error: "Missing headers or body" } }];
}

try {
  const prefix = '302a300506032b6570032100'; // DER prefix for Ed25519
  const publicKey = crypto.createPublicKey({
    key: Buffer.from(prefix + PUBLIC_KEY, 'hex'),
    format: 'der',
    type: 'spki'
  });

  const message = Buffer.from(TIMESTAMP + (typeof RAW_BODY === 'string' ? RAW_BODY : JSON.stringify(RAW_BODY)));
  
  const isVerified = crypto.verify(
    null,
    message,
    publicKey,
    Buffer.from(SIGNATURE, 'hex')
  );

  return [{ json: { verified: isVerified, body: typeof RAW_BODY === 'string' ? JSON.parse(RAW_BODY) : RAW_BODY } }];
} catch (e) {
  return [{ json: { verified: false, error: e.message } }];
}`
        },
        "id": "verify-signature",
        "name": verifyNodeName,
        "type": "n8n-nodes-base.code",
        "typeVersion": 2,
        "position": [triggerPos[0] + 250, triggerPos[1]]
    });

    // 3) IF Node: Is Signature Verified?
    const ifNodeName = "Is Signature Verified?";
    data.nodes.push({
        "parameters": {
            "conditions": {
                "boolean": [
                    {
                        "value1": "={{ $json.verified }}",
                        "value2": true
                    }
                ]
            }
        },
        "id": "if-verified",
        "name": ifNodeName,
        "type": "n8n-nodes-base.if",
        "typeVersion": 1,
        "position": [triggerPos[0] + 500, triggerPos[1]]
    });

    // 4) Respond 401 (False Branch)
    const unauthorizedNodeName = "Respond 401";
    data.nodes.push({
        "parameters": {
            "respondWith": "text",
            "responseBody": "invalid request signature",
            "options": {
                "responseCode": 401
            }
        },
        "id": "respond-401",
        "name": unauthorizedNodeName,
        "type": "n8n-nodes-base.respondToWebhook",
        "typeVersion": 1,
        "position": [triggerPos[0] + 500, triggerPos[1] + 250]
    });

    // 5) Normalize Input & Determine PONG vs ACK
    const normalizeNodeName = "Normalize Input";
    data.nodes.push({
        "parameters": {
            "jsCode": `const msg = $input.item.json.body || {};

// If Discord is Ping-ing us, respond with PONG
if (msg.type === 1) {
  return {
    json: {
      isPong: true,
      message: null
    }
  };
}

// Otherwise, it's a real interaction. We must ACK it (type 5).
let text = msg.data && msg.data.options ? msg.data.options[0].value : '';
if (!text && msg.data && msg.data.name) text = msg.data.name;

let userId = msg.member?.user?.id || msg.user?.id || '';
let chatId = msg.channel_id || '';
let guildId = msg.guild_id || '';
let username = msg.member?.user?.username || msg.user?.username || 'User';

return {
  json: {
    isPong: false,
    message: { 
        text: text, 
        from: { id: userId, first_name: username, username: username, last_name: '' },
        chat: { id: chatId, guild: guildId }
    },
    raw: msg
  }
};`
        },
        "id": "normalize-input",
        "name": normalizeNodeName,
        "type": "n8n-nodes-base.code",
        "typeVersion": 2,
        "position": [triggerPos[0] + 750, triggerPos[1] - 50]
    });

    // 6) IF Node: Is PONG?
    const isPongNodeName = "Is PONG?";
    data.nodes.push({
        "parameters": {
            "conditions": {
                "boolean": [
                    {
                        "value1": "={{ $json.isPong }}",
                        "value2": true
                    }
                ]
            }
        },
        "id": "is-pong",
        "name": isPongNodeName,
        "type": "n8n-nodes-base.if",
        "typeVersion": 1,
        "position": [triggerPos[0] + 1000, triggerPos[1] - 50]
    });

    // 7) Respond to Webhook (PONG or ACK)
    const respondWebhookNodeName = "Respond to Discord";
    data.nodes.push({
        "parameters": {
            "respondWith": "json",
            "responseBody": "={{ $json.isPong ? { type: 1 } : { type: 5 } }}",
            "options": {}
        },
        "id": "respond-discord",
        "name": respondWebhookNodeName,
        "type": "n8n-nodes-base.respondToWebhook",
        "typeVersion": 1,
        "position": [triggerPos[0] + 1250, triggerPos[1] - 50] // Same for both branches
    });

    // --- RE-WIRING ---
    const triggerOutputs = data.connections[triggerName]?.main?.[0] || [];

    data.connections["Discord Webhook"] = {
        main: [[{ "node": verifyNodeName, "type": "main", "index": 0 }]]
    };
    data.connections[verifyNodeName] = {
        main: [[{ "node": ifNodeName, "type": "main", "index": 0 }]]
    };
    data.connections[ifNodeName] = {
        main: [
            [{ "node": normalizeNodeName, "type": "main", "index": 0 }], // True
            [{ "node": unauthorizedNodeName, "type": "main", "index": 0 }] // False
        ]
    };
    data.connections[normalizeNodeName] = {
        main: [[{ "node": isPongNodeName, "type": "main", "index": 0 }]]
    };
    data.connections[isPongNodeName] = {
        main: [
            [{ "node": respondWebhookNodeName, "type": "main", "index": 0 }], // True (PONG) -> Stop here
            [
                { "node": respondWebhookNodeName, "type": "main", "index": 0 },
                ...triggerOutputs // False (ACK) -> Respond AND continue workflow
            ]
        ]
    };

    delete data.connections[triggerName];
    delete data.connections["Telegram Trigger"];
    delete data.connections["Discord Trigger"]; // Clean up if my last run left it

    // Update Discord Send nodes
    const responseIndices = [];
    data.nodes.forEach((n, i) => {
        if (n.type === 'n8n-nodes-base.telegram' && (n.name.includes('Response') || n.name.includes('Send '))) {
            responseIndices.push(i);
        } else if (n.type === 'n8n-nodes-base.discord') {
            responseIndices.push(i); // Already converted in previous step, we need to make sure attributes are correct
        }
    });

    const nameMap = {};
    responseIndices.forEach(idx => {
        const oldNode = data.nodes[idx];
        const oldName = oldNode.name;
        // ensure Name is Discord
        const newName = oldName.includes('Telegram') ? oldName.replace('Telegram', 'Discord') : oldName;
        nameMap[oldName] = newName;

        let content = oldNode.parameters?.text || oldNode.parameters?.content || "={{ $json.response }}";
        if (content === "={{ $json.response }}") {
            // For discord we can just leave it as is
        }

        data.nodes[idx] = {
            "parameters": {
                "resource": "message",
                "operation": "send",
                // Discord webhook interactions don't use 'chatId'. They use 'channelId' in regular sending, but wait!
                // To reply to an interaction we can send a POST to Discord's webhooks.
                // Or if we use the Discord node, it needs a channel ID or it needs to be an Interaction Response.
                "guildId": {
                    "__rl": true,
                    "value": "={{ $('Normalize Input').item.json.message.chat.guild || $json.guildId || $json.message?.chat?.guild }}",
                    "mode": "id"
                },
                "channelId": {
                    "__rl": true,
                    "value": "={{ $('Normalize Input').item.json.message.chat.id || $json.chatId || $json.message?.chat?.id }}",
                    "mode": "id"
                },
                "content": content,
                "options": {}
            },
            "id": oldNode.id,
            "name": newName,
            "type": "n8n-nodes-base.discord",
            "typeVersion": 2,
            "position": oldNode.position,
            "credentials": {
                "discordBotApi": {
                    "id": "{{DISCORD_CREDENTIAL_ID}}",
                    "name": "{{BOT_NAME}}"
                }
            }
        };
    });

    let connectionsStr = JSON.stringify(data.connections);
    Object.keys(nameMap).forEach(oldName => {
        if (data.connections[oldName] && oldName !== nameMap[oldName]) {
            data.connections[nameMap[oldName]] = data.connections[oldName];
            delete data.connections[oldName];
        }
        if (oldName !== nameMap[oldName]) {
            connectionsStr = connectionsStr.replace(new RegExp(`"node":\\s*"${oldName}"`, 'g'), `"node": "${nameMap[oldName]}"`);
        }
    });
    data.connections = JSON.parse(connectionsStr);

    let jsonStr = JSON.stringify(data);
    // Replace all Telegram/Trigger references with the new Normalize node
    jsonStr = jsonStr.replace(/\$\('Telegram Trigger'\)/g, "$('Normalize Input')");
    jsonStr = jsonStr.replace(/\$\("Telegram Trigger"\)/g, "$('Normalize Input')");
    jsonStr = jsonStr.replace(/\$\('Discord Trigger'\)/g, "$('Normalize Input')");
    jsonStr = jsonStr.replace(/\$\("Discord Trigger"\)/g, "$('Normalize Input')");
    data = JSON.parse(jsonStr);

    fs.writeFileSync(path.join(destDir, file), JSON.stringify(data, null, 4));
});

console.log('All templates converted successfully to Discord Webhook nodes (v3.0 - Crypto Signature Verified)!');

