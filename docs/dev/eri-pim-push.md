# ERI PIM: WebDAV Push, the design for a later phase

Status: **design only, nothing is built, and the service does not announce any push capability.** Phones keep polling with
`sync-collection`, which is correct without push: push only shortens the wait. This page fixes the requirements first, because
a push endpoint is the one place where the service makes an outbound request to an address a client chose.

References: the WebDAV Push draft (the `transports`, `topic` and `supported-triggers` properties, the `push-register` request),
RFC 8030 (Web Push), RFC 8291 (message encryption, `aes128gcm`), RFC 8292 (VAPID), RFC 6578 (what a client does after a notice).

## What push does here

1. A client reads three properties of a collection: the transports the server offers (Web Push, with the server's VAPID public
   key), a topic for the collection, and the triggers it can be told about (content changes; property changes).
2. The client registers by sending the address of its push service (for example a self-hosted UnifiedPush endpoint) and its own
   public key and auth secret. The server answers with the registration's address and an expiry.
3. When the collection changes, the server queues a notice. A worker sends the notices a moment later, encrypted, with the new
   sync token and nothing else (no names, no summaries, no object paths): the client then runs `sync-collection`.

## Requirements

**R1. Announce only what is sent.** The properties appear only when push is enabled, only for a caller who may use them, and the
triggers listed are exactly the ones the worker sends. A `property-update` that is announced and never sent is a bug the first
client will find. Until property changes are sent, they are not advertised.

**R2. Registration is idempotent.** One registration per (collection, push address, person). Registering again (clients do, at every
sync) updates the keys and the expiry and returns the same registration address; it never makes a second row and therefore never a
second notification. A cap on registrations per person and per collection; the oldest is replaced.

**R3. Registrations belong to a person.** Creating, renewing and deleting require the authenticated device and only the owner of the
registration may touch it; anything else is a 404 (not a 403: it must not say that the registration exists). Deleting is
authenticated like everything else.

**R4. Expiry has a ceiling.** `expires` is honoured up to a maximum (default 30 days) and the answer says what was granted. A
registration past its expiry is removed by a periodic job and is not sent to.

**R5. The push address is not trusted.** The address is chosen by the client, so the worker must be safe against being aimed at
the inside of the network:
- only `https`; no credentials in the URL; the port is limited to the usual ones unless configured;
- the name is resolved by the worker and the **resolved** address is checked and then connected to (so the name cannot change
  between the check and the connection): no loopback, link-local (including the cloud metadata address), private, unique-local,
  multicast or unspecified ranges, for IPv4 and IPv6, including IPv4 written inside IPv6;
- redirects are not followed;
- an operator allow-list of push hosts (a self-hosted push service on a private address is a legitimate case, and it is a decision
  made in configuration, not by a client);
- a short connect and read timeout, a total limit, and a limit on the response size read.
The same checks run at registration (to refuse early) and again at every send (the name may resolve elsewhere tomorrow).

**R6. The worker never blocks a write and never stops on one failure.** A write puts an event on a queue and returns. Events are
coalesced per collection (a burst is one notice with the latest token) except that a property event is never absorbed by a content
event. One bad registration (a timeout, a 404 or 410 from the push service, a TLS error) is logged with the collection and the
registration id and the worker moves on to the next. A registration is removed only after a push service says gone (404 or 410) or
after repeated failures over time, not after one.

**R7. Honour the sender's wish not to be notified.** A client that writes can say it does not want a notice for its own change
(`Push-Dont-Notify`); the registration it names is skipped for that change, which stops the echo to the phone that wrote.

**R8. Message hygiene.** The payload carries the topic and the new sync token only. Headers: `TTL`, `Urgency`, a `Topic` that
lets the push service replace an undelivered notice with a newer one (derived from the collection, not secret), and
`Content-Encoding: aes128gcm`. VAPID: a key pair generated once and kept in the database, a `sub` that is a real contact configured by
the operator (never a placeholder), the audience taken from the push address, a short-lived token, and a rotation procedure that
announces the new key through the property-update trigger.

**R9. Push never replaces polling.** Clients keep their poll interval; a lost notice costs a delay, not data. The worker may drop
events when it restarts. Nothing in push is a source of truth.

**R10. Logs.** Registration and send lines carry a route template, the registration id, the collection id, a status class and a
duration. Never the push address, the keys, the sync token's content beyond the collection id, or any header value.

## Tests to write with the implementation

- Registering twice gives one row and one notice; the answer repeats the registration address.
- Another person's registration cannot be read, renewed or deleted, and the answer is the same 404 as for an unknown one.
- `expires` far in the future is cut to the ceiling and the answer says so.
- Addresses refused at registration and at send: `127.0.0.1`, `10.0.0.1`, `192.168.1.1`, `169.254.169.254`, `[::1]`, `[fd00::1]`, <!-- privacy-guard: allow -->
  `::ffff:127.0.0.1`, a name that resolves to one of those, a name whose answer changes between two lookups, an `http` URL, a URL
  with credentials, a redirect to an internal address.
- An expired registration and one that answers 410 do not stop the others in the same batch.
- A burst of writes is one notice with the last token; a property event is not absorbed.
- A write by a client that sent `Push-Dont-Notify` does not notify the registration it named, and notifies the others.
- A round trip against a local HTTPS receiver with a test CA: the test decrypts the message (RFC 8291) and finds the topic and the
  token, and finds the `TTL`, `Urgency`, `Topic` and `Content-Encoding` headers. (A client that cannot make TLS connections fails
  silently in production, so this cannot be mocked away.)
- A crash between queueing and sending loses at most a notice; the next poll still finds the change.
- The log canary of `tests/log_redaction.rs` covers the push routes.

## Where it goes

A `push` module in the service, behind its own flag (off), with the registration table in a new migration and the worker as one
task next to the mirror writer. The scheduling code and the push code share nothing; both are reachable only from the service
binary. It is a separate phase because it adds an outbound request path of its own, and the lint that keeps every transport out of
the PIM crates must be extended with the one place that is allowed to open a connection.
