const fs = require('fs');
const path = require('path');

const dir = path.join(__dirname, 'src', 'n8n_templates', 'whatsapp');
const files = fs.readdirSync(dir).filter(f => f.endsWith('.json'));

files.forEach(file => {
    const filePath = path.join(dir, file);
    let content = fs.readFileSync(filePath, 'utf8');
    
    // 1. Fix literal \\n to \n in JS code strings within JSON
    // We want the JS code to contain \n, which means in the JSON string it should be \\n.
    // If it is currently \\\\n in JSON, it becomes \\n literal in JS.
    // We replace \\\\n with \\n
    content = content.replace(/\\\\\\\\n/g, '\\\\n');
    
    const data = JSON.parse(content);
    let modified = true; // content was modified by regex already potentially

    data.nodes.forEach(node => {
        // 2. Specific fix for appointment-booking.json Recipient
        if (file === 'appointment-booking.json' && node.name === 'Send Availability') {
            if (node.parameters && node.parameters.bodyParameters && node.parameters.bodyParameters.parameters) {
                node.parameters.bodyParameters.parameters.forEach(param => {
                    if (param.name === 'To') {
                        param.value = "={{ $json.chatId }}";
                    }
                });
            }
        }
    });

    fs.writeFileSync(filePath, JSON.stringify(data, null, 4));
    console.log(`Processed: ${file}`);
});
