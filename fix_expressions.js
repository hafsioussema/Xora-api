const fs = require('fs');
const path = require('path');

const dir = path.join(__dirname, 'src', 'n8n_templates', 'whatsapp');
if (!fs.existsSync(dir)) {
    console.error("Directory not found: " + dir);
    process.exit(1);
}
const files = fs.readdirSync(dir).filter(f => f.endsWith('.json'));

files.forEach(file => {
    const filePath = path.join(dir, file);
    const data = JSON.parse(fs.readFileSync(filePath, 'utf8'));
    
    let modified = false;
    
    data.nodes.forEach(node => {
        // Fix HTTP Request nodes (Twilio Responses)
        if (node.type === 'n8n-nodes-base.httpRequest' && node.parameters.url && node.parameters.url.includes('twilio.com')) {
            if (node.parameters.bodyParameters && node.parameters.bodyParameters.parameters) {
                node.parameters.bodyParameters.parameters.forEach(param => {
                    if (param.name === 'To') {
                        // Ensure it starts with = to be recognized as an expression
                        if (!param.value.startsWith('=')) {
                            param.value = "=" + param.value;
                            modified = true;
                        }
                    }
                });
            }
        }
    });

    if (modified) {
        fs.writeFileSync(filePath, JSON.stringify(data, null, 4));
        console.log(`Updated expressions in: ${file}`);
    }
});
