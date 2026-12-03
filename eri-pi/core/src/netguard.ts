// SPDX-License-Identifier: AGPL-3.0-only
/**
 * The shared SSRF guard for anything in the CLI that fetches a URL the model (or a page it read) chose:
 *
 *  - `isPrivateAddress`: this machine, private, link-local, CGNAT, documentation, reserved, multicast, in IPv4 and IPv6,
 *    including every way IPv6 can carry an IPv4 address (IPv4-mapped in dotted OR hex form, IPv4-compatible, NAT64
 *    64:ff9b::/96, 6to4 2002::/16, Teredo 2001::/32): the embedded address is judged, not the wrapper.
 *  - `guardedLookup`: a `dns.lookup` replacement for `http.request({ lookup })` that refuses a private answer AT CONNECT
 *    TIME. The address it validates is the address the socket connects to: no second resolution, so a DNS-rebinding
 *    host (public on the first answer, 127.0.0.1 on the second) cannot slip between the check and the connection.
 *  - `safeFetch`: a `fetch`-shaped GET over node:http(s) that uses that lookup, never follows a redirect (the caller
 *    validates every hop) and stops reading at `maxBytes`.
 */
import { lookup as dnsLookup } from "node:dns";
import http from "node:http";
import https from "node:https";
import { isIP, isIPv6 } from "node:net";

function privateV4(a: number, b: number, c: number): boolean {
  return (
    a === 0 || a === 10 || a === 127 || a >= 224 ||
    (a === 100 && b >= 64 && b <= 127) ||
    (a === 169 && b === 254) ||
    (a === 172 && b >= 16 && b <= 31) ||
    (a === 192 && b === 168) ||
    (a === 192 && b === 0 && (c === 0 || c === 2)) || // IETF protocol assignments, TEST-NET-1
    (a === 192 && b === 88 && c === 99) || // 6to4 relay anycast
    (a === 198 && (b === 18 || b === 19)) || // benchmarking
    (a === 198 && b === 51 && c === 100) || // TEST-NET-2
    (a === 203 && b === 0 && c === 113) // TEST-NET-3
  );
}

/** The 16 bytes of an IPv6 address (`::` expanded, an embedded dotted IPv4 folded in), or null. */
export function ipv6Bytes(ip: string): number[] | null {
  if (!isIPv6(ip)) return null;
  let s = ip;
  const dotted = /^(.*:)(\d+)\.(\d+)\.(\d+)\.(\d+)$/.exec(s);
  if (dotted) {
    const q = [dotted[2], dotted[3], dotted[4], dotted[5]].map(Number);
    s = `${dotted[1]}${((q[0] << 8) | q[1]).toString(16)}:${((q[2] << 8) | q[3]).toString(16)}`;
  }
  const halves = s.split("::");
  if (halves.length > 2) return null;
  const head = halves[0] ? halves[0].split(":") : [];
  const tail = halves.length === 2 && halves[1] ? halves[1].split(":") : [];
  const fill = halves.length === 2 ? 8 - head.length - tail.length : 0;
  if (fill < 0 || (halves.length === 1 && head.length !== 8)) return null;
  const groups = [...head, ...Array(fill).fill("0"), ...tail].map((g) => Number.parseInt(g, 16));
  if (groups.length !== 8 || groups.some((g) => !Number.isFinite(g) || g < 0 || g > 0xffff)) return null;
  return groups.flatMap((g) => [g >> 8, g & 0xff]);
}

/** True for an address that is this machine or a private/link-local/reserved network (IPv4, IPv6, any embedded IPv4). */
export function isPrivateAddress(ip: string): boolean {
  const v = ip.trim().toLowerCase().replace(/^\[|\]$/g, "");
  if (v.includes("%")) return true; // a zone id: link-local by construction
  if (isIP(v) === 4) {
    const [a, b, c] = v.split(".").map(Number);
    return privateV4(a, b, c);
  }
  const x = ipv6Bytes(v);
  if (!x) return true; // not an address at all
  const g = (i: number) => (x[i] << 8) | x[i + 1];
  if (x.slice(0, 10).every((b) => b === 0) && g(10) === 0xffff) return privateV4(x[12], x[13], x[14]); // ::ffff:a.b.c.d (any spelling)
  if (g(0) === 0x64 && g(2) === 0xff9b) return g(4) !== 0 || g(6) !== 0 || g(8) !== 0 || g(10) !== 0 || privateV4(x[12], x[13], x[14]); // NAT64 64:ff9b::/96 judged by its embedded IPv4; 64:ff9b:1::/48 (local-use) is refused
  if (x[0] === 0) return true; // ::, ::1, IPv4-compatible ::a.b.c.d and the rest of ::/8
  if (g(0) === 0x2002) return privateV4(x[2], x[3], x[4]); // 6to4: the embedded IPv4
  if (g(0) === 0x2001 && g(2) === 0) return true; // Teredo 2001::/32 (server and client IPv4 are inside)
  if (g(0) === 0x2001 && (g(2) === 0xdb8 || (g(2) & 0xfff0) === 0x10)) return true; // documentation, ORCHID
  if (g(0) === 0x100 && g(2) === 0 && g(4) === 0 && g(6) === 0) return true; // discard-only 100::/64
  if ((g(0) & 0xfff0) === 0x3ff0) return true; // 3fff::/20 documentation
  if ((x[0] & 0xfe) === 0xfc) return true; // fc00::/7 unique local
  if (x[0] === 0xfe && (x[1] & 0xc0) >= 0x80) return true; // fe80::/10 link-local and fec0::/10 site-local
  if (x[0] === 0xff) return true; // multicast
  return false;
}

type LookupCb = (err: NodeJS.ErrnoException | null, address?: string | Array<{ address: string; family: number }>, family?: number) => void;

/** A `lookup` for `http.request` that fails the connection when the host resolves to a private address. */
export function guardedLookup(hostname: string, options: unknown, cb: LookupCb): void {
  const o = (typeof options === "object" && options ? options : {}) as { all?: boolean; family?: number; hints?: number };
  dnsLookup(hostname, { all: true, family: o.family, hints: o.hints }, (err, addrs) => {
    if (err) return cb(err);
    const list = addrs as Array<{ address: string; family: number }>;
    if (!list.length || list.some((a) => isPrivateAddress(a.address))) {
      const e: NodeJS.ErrnoException = new Error(`refused: ${hostname} resolves to a private or local address`);
      e.code = "ERI_PRIVATE_ADDRESS";
      return cb(e);
    }
    if (o.all) return cb(null, list);
    cb(null, list[0].address, list[0].family);
  });
}

export interface SafeFetchInit {
  headers?: Record<string, string>;
  signal?: AbortSignal;
  maxBytes?: number;
  /** Test seam only: the default (guardedLookup) is what keeps the guard. */
  lookup?: typeof guardedLookup;
}

/**
 * GET `url` over node:http(s) with the guarded lookup. No redirect is followed (3xx comes back as is), no
 * `accept-encoding` is sent (a compressed bomb cannot arrive) and the body is cut at `maxBytes`.
 */
export function safeFetch(url: string, init: SafeFetchInit = {}): Promise<Response> {
  return new Promise((resolve, reject) => {
    let u: URL;
    try {
      u = new URL(url);
    } catch (e) {
      return reject(e);
    }
    if (u.protocol !== "http:" && u.protocol !== "https:") return reject(new Error("only http and https"));
    const host = u.hostname.replace(/^\[|\]$/g, "");
    if (isIP(host) && isPrivateAddress(host) && !init.lookup) return reject(new Error("refused: a private or local address"));
    const max = init.maxBytes ?? 2 * 1024 * 1024 + 1;
    const mod = u.protocol === "https:" ? https : http;
    const req = mod.request(
      {
        host,
        port: u.port || (u.protocol === "https:" ? 443 : 80),
        path: `${u.pathname}${u.search}`,
        method: "GET",
        headers: { ...init.headers, host: u.host },
        lookup: (init.lookup ?? guardedLookup) as never,
        servername: isIP(host) ? undefined : host,
        signal: init.signal,
      },
      (res) => {
        const chunks: Buffer[] = [];
        let n = 0;
        const finish = () => {
          const headers = new Headers();
          for (const [k, v] of Object.entries(res.headers)) if (v !== undefined) headers.set(k, Array.isArray(v) ? v.join(", ") : v);
          const status = res.statusCode ?? 502;
          const nullBody = status === 204 || status === 205 || status === 304;
          resolve(new Response(nullBody ? null : Buffer.concat(chunks), { status, headers }));
        };
        res.on("data", (c: Buffer) => {
          n += c.length;
          chunks.push(c);
          if (n >= max) {
            res.destroy();
            finish();
          }
        });
        res.on("end", finish);
        res.on("error", (e) => (n >= max ? finish() : reject(e)));
        res.on("close", finish);
      },
    );
    req.on("error", reject);
    req.end();
  });
}
