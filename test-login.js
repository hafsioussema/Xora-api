const email = "chkilisaif776@gmail.com";
const password = "CV4kDCB7uAD6q.j";

async function test() {
  try {
    const res = await fetch("http://localhost:5678/rest/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ emailOrLdapLoginId: email, password })
    });
    console.log("Status:", res.status);
    console.log("Cookies:", res.headers.get("set-cookie"));
    console.log("Body:", await res.text());
  } catch (e) {
    console.error(e);
  }
}
test();
