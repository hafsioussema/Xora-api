const email = process.env.N8N_ADMIN_EMAIL;
const password = process.env.N8N_ADMIN_PASSWORD;

fetch('http://localhost:5678/rest/login', {
  method: 'POST',
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify({ emailOrLdapLoginId: email, password })
}).then(async r => {
  console.log('Status:', r.status);
  console.log('Set-Cookie:', r.headers.get('set-cookie'));
  const body = await r.text();
  console.log('Body:', body);
}).catch(console.error);
