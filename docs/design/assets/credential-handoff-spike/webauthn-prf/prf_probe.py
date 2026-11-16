"""Headless check: does Chromium's WebAuthn PRF work (virtual authenticator), is the output
deterministic per (credential, salt), and can it wrap a key? Synthetic. Run inside the
browser-agent image or any env with playwright + chromium. Needs a secure context (localhost)."""
import asyncio, base64, http.server, threading, json
from playwright.async_api import async_playwright

PAGE = b"<!doctype html><title>prf</title>"
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self): self.send_response(200); self.send_header("Content-Type", "text/html"); self.end_headers(); self.wfile.write(PAGE)
    def log_message(self, *a): pass
srv = http.server.HTTPServer(("127.0.0.1", 18999), H); threading.Thread(target=srv.serve_forever, daemon=True).start()

JS = """
async (hasPrfNote) => {
  const b64 = (a) => btoa(String.fromCharCode(...new Uint8Array(a)));
  const salt1 = new TextEncoder().encode('eri-vault-wrap-v1'), salt2 = new TextEncoder().encode('other');
  const cred = await navigator.credentials.create({publicKey: {
    challenge: crypto.getRandomValues(new Uint8Array(32)), rp: {name: 'spike'},
    user: {id: new Uint8Array([1]), name: 'u', displayName: 'u'}, pubKeyCredParams: [{type: 'public-key', alg: -7}],
    authenticatorSelection: {residentKey: 'required', userVerification: 'required'},
    extensions: {prf: {}}}});
  const ext = cred.getClientExtensionResults();
  const get = async (salt) => (await navigator.credentials.get({publicKey: {
    challenge: crypto.getRandomValues(new Uint8Array(32)), allowCredentials: [{type: 'public-key', id: cred.rawId}],
    userVerification: 'required', extensions: {prf: {eval: {first: salt}}}}})).getClientExtensionResults();
  const a = await get(salt1), b = await get(salt1), c = await get(salt2);
  const f = (r) => r.prf && r.prf.results ? b64(r.prf.results.first) : null;
  // use the PRF output as an AES-GCM key (HKDF), wrap 32 test bytes, unwrap
  let wrapped = null;
  if (f(a)) {
    const k = await crypto.subtle.importKey('raw', a.prf.results.first, 'HKDF', false, ['deriveKey']);
    const aes = await crypto.subtle.deriveKey({name: 'HKDF', hash: 'SHA-256', salt: new Uint8Array(), info: new TextEncoder().encode('wrap')}, k, {name: 'AES-GCM', length: 256}, false, ['encrypt', 'decrypt']);
    const iv = crypto.getRandomValues(new Uint8Array(12)), pt = crypto.getRandomValues(new Uint8Array(32));
    const ct = await crypto.subtle.encrypt({name: 'AES-GCM', iv}, aes, pt);
    const k2 = await crypto.subtle.importKey('raw', b.prf.results.first, 'HKDF', false, ['deriveKey']);
    const aes2 = await crypto.subtle.deriveKey({name: 'HKDF', hash: 'SHA-256', salt: new Uint8Array(), info: new TextEncoder().encode('wrap')}, k2, {name: 'AES-GCM', length: 256}, false, ['decrypt']);
    wrapped = b64(await crypto.subtle.decrypt({name: 'AES-GCM', iv}, aes2, ct)) === b64(pt);
  }
  return {createExt: ext, prfEnabledAtCreate: !!(ext.prf && ext.prf.enabled), sameSaltSameOutput: f(a) !== null && f(a) === f(b),
          otherSaltDiffers: f(a) !== f(c), outputBytes: f(a) ? atob(f(a)).length : 0, wrapUnwrapRoundtrip: wrapped};
}
"""
async def one(p, prf):
    br = await p.chromium.launch(); ctx = await br.new_context(); page = await ctx.new_page()
    await page.goto("http://localhost:18999/")
    cdp = await ctx.new_cdp_session(page); await cdp.send("WebAuthn.enable")
    await cdp.send("WebAuthn.addVirtualAuthenticator", {"options": {"protocol": "ctap2", "ctap2Version": "ctap2_1", "transport": "internal",
        "hasResidentKey": True, "hasUserVerification": True, "isUserVerified": True, "hasPrf": prf}})
    try: print(f"virtual authenticator hasPrf={prf}:", json.dumps(await page.evaluate(JS, "x")))
    except Exception as e: print(f"hasPrf={prf}: ERROR", str(e)[:160])
    v = br.version; await br.close(); return v

async def main():
    async with async_playwright() as p:
        v = await one(p, True); await one(p, False); print("chromium", v)
asyncio.run(main())
