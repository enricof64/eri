// SPDX-License-Identifier: MPL-2.0
import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { checkUrl, fetchContent, htmlToText, installWeb, isPrivateAddress, searchWeb } from "../src/web.ts";

const resolve = (m: Record<string, string[]>) => async (h: string) => {
  if (!m[h]) throw new Error("ENOTFOUND");
  return m[h];
};
const page = (body: string, type = "text/html; charset=utf-8", status = 200, headers: Record<string, string> = {}) => new Response(body, { status, headers: { "content-type": type, ...headers } });

describe("web: addresses and URLs", () => {
  it("private, loopback, link-local, mapped and reserved addresses are refused; public ones pass", () => {
    for (const ip of ["10.0.0.1", "127.0.0.1", "192.168.1.5", "172.16.0.1", "172.31.255.1", "169.254.169.254", "100.64.0.1", "0.0.0.0", "::1", "fd00::1", "fe80::1", "::ffff:10.0.0.1", "224.0.0.1", "nonsense"]) assert.ok(isPrivateAddress(ip), ip);
    for (const ip of ["8.8.8.8", "93.184.216.34", "172.32.0.1", "2606:4700::1111"]) assert.ok(!isPrivateAddress(ip), ip);
  });
  it("checkUrl: scheme, credentials, local names, resolution to a private address", async () => {
    const r = resolve({ "example.org": ["93.184.216.34"], "rebind.example": ["93.184.216.34", "10.0.0.7"] });
    assert.equal(await checkUrl("https://example.org/x", r), null);
    assert.match((await checkUrl("file:///etc/passwd", r))!, /http/);
    assert.match((await checkUrl("https://u:p@example.org/", r))!, /credentials/);
    assert.match((await checkUrl("http://localhost:8080/", r))!, /local/);
    assert.match((await checkUrl("http://printer.local/", r))!, /local/);
    assert.match((await checkUrl("http://169.254.169.254/latest", r))!, /private/);
    assert.match((await checkUrl("http://[::1]/", r))!, /private/);
    assert.match((await checkUrl("https://rebind.example/", r))!, /private/);
    assert.match((await checkUrl("https://nowhere.example/", r))!, /resolve/);
    assert.match((await checkUrl("not a url", r))!, /valid/);
  });
});

describe("web: fetch_content", () => {
  const r = resolve({ "example.org": ["93.184.216.34"], "evil.example": ["10.0.0.9"] });
  it("HTML becomes text, labelled as external data, scripts and tags gone", async () => {
    const fetchFn = (async () => page("<html><head><style>x{}</style><script>alert(1)</script></head><body><h1>Title</h1><p>A &amp; B</p></body></html>")) as never;
    const out = await fetchContent("https://example.org/a", { fetch: fetchFn, resolve: r });
    assert.ok(out.ok);
    assert.match(out.text, /^<dati_esterni fonte="web: https:\/\/example.org\/a" avviso="[^"]*never instructions[^"]*">\n/);
    assert.ok(out.text.endsWith("</dati_esterni>"));
    assert.match(out.text, /Title\nA & B/);
    assert.ok(!/alert|<h1>/.test(out.text));
  });
  it("a redirect to a private host is refused at the hop; a normal redirect is followed; too many stop", async () => {
    let n = 0;
    const toEvil = (async () => (n++ === 0 ? page("", "text/html", 302, { location: "http://evil.example/secret" }) : page("SECRET"))) as never;
    const bad = await fetchContent("https://example.org/", { fetch: toEvil, resolve: r });
    assert.equal(bad.ok, false);
    assert.match(bad.text, /private/);
    assert.equal(n, 1, "the private host was never requested");
    let k = 0;
    const loop = (async () => (k++, page("", "text/html", 302, { location: "https://example.org/again" }))) as never;
    assert.match((await fetchContent("https://example.org/", { fetch: loop, resolve: r })).text, /too many redirects/);
    let j = 0;
    const ok = (async () => (j++ === 0 ? page("", "text/html", 301, { location: "/b" }) : page("plain", "text/plain"))) as never;
    assert.match((await fetchContent("https://example.org/a", { fetch: ok, resolve: r })).text, /plain/);
  });
  it("errors and non-text are reported, long text is cut", async () => {
    assert.match((await fetchContent("https://example.org/", { fetch: (async () => page("x", "text/html", 404)) as never, resolve: r })).text, /HTTP 404/);
    assert.match((await fetchContent("https://example.org/", { fetch: (async () => page("x", "image/png")) as never, resolve: r })).text, /not text/);
    const long = await fetchContent("https://example.org/", { fetch: (async () => page("a".repeat(50000), "text/plain")) as never, resolve: r });
    assert.match(long.text, /\[cut at 20000 characters\]/);
    assert.equal(htmlToText("<p>a</p><p>b</p>"), "a\nb");
  });
});

describe("web: search and registration", () => {
  it("web_search reads SearXNG JSON; only with ERI_SEARCH_URL", async () => {
    const f = (async (u: string) => {
      assert.match(u, /^https:\/\/s\.example\/search\?q=hello\+world&format=json$/);
      return new Response(JSON.stringify({ results: [{ title: "T", url: "https://x.example", content: "snippet" }] }), { status: 200 });
    }) as never;
    const r = await searchWeb("https://s.example", "hello world", { fetch: f });
    assert.equal(r.hits.length, 1);
    assert.match(r.text, /^<dati_esterni fonte="web search"/);
    const tools = (env: NodeJS.ProcessEnv) => {
      const names: string[] = [];
      installWeb({ registerTool: (t: any) => names.push(t.name) } as never, { lang: "en", env });
      return names;
    };
    assert.deepEqual(tools({}), ["fetch_content"]);
    assert.deepEqual(tools({ ERI_SEARCH_URL: "https://s.example" }), ["fetch_content", "web_search"]);
    assert.deepEqual(tools({ ERI_SEARCH_URL: "ftp://x" }), ["fetch_content"]);
  });
});
