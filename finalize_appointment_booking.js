const fs = require('fs');
const path = require('path');

const filePath = path.join(__dirname, 'src', 'n8n_templates', 'whatsapp', 'appointment-booking.json');
const data = JSON.parse(fs.readFileSync(filePath, 'utf8'));

data.nodes.forEach(node => {
    if (node.type === 'n8n-nodes-base.httpRequest' && node.parameters.url && node.parameters.url.includes('twilio.com')) {
        if (node.parameters.bodyParameters && node.parameters.bodyParameters.parameters) {
            node.parameters.bodyParameters.parameters.forEach(param => {
                if (param.name === 'To') {
                    param.value = "={{ $json.chatId }}";
                }
            });
        }
    }
});

fs.writeFileSync(filePath, JSON.stringify(data, null, 4));
console.log('Finalized appointment-booking.json');
