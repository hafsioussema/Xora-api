const fs = require('fs');
const path = require('path');

const dir = path.join(__dirname, 'src', 'n8n_templates', 'whatsapp');
const files = fs.readdirSync(dir).filter(f => f.endsWith('.json'));

const NEW_JS_CODE = `// Platform adapter - normalize WhatsApp (Twilio) input
const body = $input.item.json.body || $input.item.json;
const text = body.Body || '';
// Extract just the phone number digits safely
let userId = (body.WaId || body.From || '').toString();
userId = userId.replace('whatsapp:', '').replace('+', '');
const firstName = body.ProfileName || 'User';

return {
  json: {
    message: { text: text, from: { id: userId, first_name: firstName, last_name: '' } }
  }
};`;

files.forEach(file => {
    const filePath = path.join(dir, file);
    const data = JSON.parse(fs.readFileSync(filePath, 'utf8'));
    
    let modified = false;
    
    data.nodes.forEach(node => {
        // 1. Change Webhook to POST
        if (node.type === 'n8n-nodes-base.webhook') {
            node.parameters.httpMethod = 'POST';
            modified = true;
        }
        
        // 2. Change Normalize Input jsCode
        if (node.name === 'Normalize Input' && node.type === 'n8n-nodes-base.code') {
            node.parameters.jsCode = NEW_JS_CODE;
            modified = true;
        }
        
        // 3. Fix HTTP Request nodes (Twilio Responses)
        if (node.type === 'n8n-nodes-base.httpRequest' && node.parameters.url && node.parameters.url.includes('twilio.com')) {
            if (node.parameters.bodyParameters && node.parameters.bodyParameters.parameters) {
                node.parameters.bodyParameters.parameters.forEach(param => {
                    if (param.name === 'From') {
                        param.value = "=whatsapp:+{{ ('{{WHATSAPP_NUMBER}}').replace(/[^0-9]/g, '') }}";
                        modified = true;
                    }
                    if (param.name === 'To') {
                        param.value = "=whatsapp:+{{ $('Normalize Input').item.json.message.from.id.replace(/[^0-9]/g, '') }}";
                        modified = true;
                    }
                });
            }
        }
    });

    if (modified) {
        fs.writeFileSync(filePath, JSON.stringify(data, null, 4));
        console.log(`Updated: ${file}`);
    }
});
