// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Mail (SPEC §941), the transport: the read routes of brain-assist under `/v1/mail/…`, as the person.
 *
 * No browser global is read at import time and the transport is injected, so the node tests drive it with a fake. In the
 * page `createClient()` is called with no arguments and uses `assist()` of the chat client (same-origin, the identity
 * comes from the proxy: no token lives in the browser). Slices 2-5 add the person's copy (mode, backfill, export), organise
 * with undo, compose (a card of the card store), rules and the writing assistant: every one is the person's own session.
 * Every call is `space: false`: mail is the person's own, never a work space's archive.
 */
const enc = encodeURIComponent;
const PREFIX = '/v1/mail';

function qs(params = {}) {
  const p = Object.entries(params).filter(([, v]) => v !== undefined && v !== null && v !== '' && v !== false);
  return p.length ? '?' + p.map(([k, v]) => `${enc(k)}=${enc(v === true ? 'true' : v)}`).join('&') : '';
}

/** The URL of an attachment's preview or download (same-origin; the browser sends the session cookie). */
export function attachmentUrl(mailbox, mid, aid, kind, { confirm = false, base = '/assist' } = {}) {
  const k = kind === 'preview' ? 'preview' : 'download';
  return `${base}${PREFIX}/mailboxes/${enc(mailbox)}/messages/${enc(mid)}/attachments/${enc(aid)}/${k}${qs({ confirm })}`;
}

/** The formatted view of a message, as the document an `<iframe sandbox="" src>` loads (never `srcdoc`). */
export function htmlUrl(mailbox, mid, { base = '/assist' } = {}) {
  return `${base}${PREFIX}/mailboxes/${enc(mailbox)}/messages/${enc(mid)}/html`;
}

export function createClient({ transport } = {}) {
  let send = transport;
  async function call(path, opts = {}) {
    if (!send) {
      const m = await import('../chat/client.js');
      send = (p, o) => m.assist(p, o);
    }
    return send(PREFIX + path, { space: false, ...opts });
  }
  const box = id => `/mailboxes/${enc(id)}`;
  return {
    mailboxes: opts => call('/mailboxes', opts),
    folders: (id, opts) => call(`${box(id)}/folders`, opts),
    messages: (id, params, opts) => call(`${box(id)}/messages${qs(params)}`, opts),
    thread: (id, tid, open = [], opts) => call(`${box(id)}/threads/${enc(tid)}${qs({ open: open.join(',') })}`, opts),
    /** `quotes: true` keeps the quoted chain the cleaner folds by default («show quoted text»). */
    features: opts => call('/features', opts),
    /** M9 2-3: what the person's own address book says about an address, and recipient suggestions from it (off unless the server says so). */
    senderCard: (address, opts) => call(`/senders/card${qs({ address })}`, opts),
    suggestContacts: (q, opts) => call(`/contacts/suggest${qs({ q })}`, opts),
    /** M9 4: what the message's own headers offer for leaving the list, and the person's click on one method. */
    unsubOffer: (id, mid, opts) => call(`${box(id)}/messages/${enc(mid)}/unsubscribe`, opts),
    unsubRun: (id, mid, method, opts) => call(`${box(id)}/messages/${enc(mid)}/unsubscribe`, { method: 'POST', body: { method }, ...opts }),
    /** M9 6: the deterministic safety signals of a message (off unless the server says so). */
    signals: (id, mid, opts) => call(`${box(id)}/messages/${enc(mid)}/signals`, opts),
    /** M9 5: reply templates (off unless the server says so): the list, save (create or replace), delete. */
    templates: opts => call('/templates', opts),
    templateSave: (body, id, opts) => (id ? call(`/templates/${enc(id)}`, { method: 'PUT', body, ...opts }) : call('/templates', { method: 'POST', body, ...opts })),
    templateDelete: (id, opts) => call(`/templates/${enc(id)}`, { method: 'DELETE', ...opts }),
    /** M9 5: saved searches (off unless the server says so): the list, save, delete. The text goes in the body, never in a URL. */
    savedSearches: opts => call('/saved-searches', opts),
    savedSearchSave: (body, opts) => call('/saved-searches', { method: 'POST', body, ...opts }),
    savedSearchDelete: (id, opts) => call(`/saved-searches/${enc(id)}`, { method: 'DELETE', ...opts }),
    invite: (id, mid, opts) => call(`${box(id)}/messages/${enc(mid)}/invite`, opts),
    /** M9 1b: a DRAFT card that answers the invitation (accept | decline | tentative). Sends nothing; `cardSend` is the person's click. */
    inviteAnswer: (id, mid, response, opts) => call(`${box(id)}/messages/${enc(mid)}/invite/answer`, { method: 'POST', body: { response }, ...opts }),
    cardSend: (cardId, body, opts) => call(`/cards/${enc(cardId)}/send`, { method: 'POST', body, ...opts }),
    cardUndo: (cardId, nonce, opts) => call(`/cards/${enc(cardId)}/undo`, { method: 'POST', body: { nonce }, ...opts }),
    cardDiscard: (cardId, nonce, opts) => call(`/cards/${enc(cardId)}/discard`, { method: 'POST', body: { nonce }, ...opts }),
    message: (id, mid, params, opts) => call(`${box(id)}/messages/${enc(mid)}${qs(params)}`, opts),
    source: (id, mid, opts) => call(`${box(id)}/messages/${enc(mid)}/source`, opts),
    sync: (id, opts) => call(`${box(id)}/sync`, { method: 'POST', body: { force: true }, ...opts }),
    changes: (id, cursor, opts) => call(`${box(id)}/changes${qs({ cursor })}`, opts),
    usage: (id, opts) => call(`${box(id)}/usage`, opts),
    // slice 2: the copy of a mailbox (SPEC §941.3-§941.4)
    settings: (id, body, opts) => call(box(id), { method: 'PATCH', body, ...opts }),
    estimate: (id, opts) => call(`${box(id)}/estimate`, opts),
    backfill: (id, body, opts) => call(`${box(id)}/backfill`, { method: 'POST', body, ...opts }),
    job: (id, jid, opts) => call(`${box(id)}/jobs/${enc(jid)}`, opts),
    latestJob: (id, opts) => call(`${box(id)}/jobs`, opts),
    jobAction: (id, jid, action, params, opts) => call(`${box(id)}/jobs/${enc(jid)}/${enc(action)}${qs(params)}`, { method: 'POST', ...opts }),
    jobLimits: (id, jid, limits, opts) => call(`${box(id)}/jobs/${enc(jid)}`, { method: 'PATCH', body: { limits }, ...opts }),
    exportCopy: (id, format, opts) => call(`${box(id)}/export`, { method: 'POST', body: { format }, ...opts }),
    deleteData: (id, confirm, opts) => call(`${box(id)}/data`, { method: 'DELETE', body: { confirm }, ...opts }),
    // mail from a file (docs/dev/eri-mail-import.md): a resumable chunked upload, the check (dry run), the confirmation, cancel. Off unless the server says so.
    importOverview: opts => call('/import', opts),
    importCreate: (filename, size, opts) => call('/import/uploads', { method: 'POST', body: { filename, size }, ...opts }),
    importGet: (id, opts) => call(`/import/uploads/${enc(id)}`, opts),
    importChunk: (id, offset, blob, opts) => call(`/import/uploads/${enc(id)}/chunk${qs({ offset: Number(offset) || 0 })}`, { method: 'PUT', body: blob, ...opts }),
    importPlan: (id, body, opts) => call(`/import/uploads/${enc(id)}/plan`, { method: 'POST', body, ...opts }),
    importStart: (id, token, label, opts) => call(`/import/uploads/${enc(id)}/start`, { method: 'POST', body: { confirm_token: token, label: label || '' }, ...opts }),
    importCancel: (id, opts) => call(`/import/uploads/${enc(id)}/cancel`, { method: 'POST', ...opts }),
    importDiscard: (id, opts) => call(`/import/uploads/${enc(id)}`, { method: 'DELETE', ...opts }),
    // slice 3: organise, compose, assist
    actions: (id, ops, key, opts) => call(`${box(id)}/actions`, { method: 'POST', body: { ops, idempotency_key: key || undefined }, ...opts }),
    undo: (id, undoId, opts) => call(`${box(id)}/actions/${enc(undoId)}/undo`, { method: 'POST', ...opts }),
    compose: (id, body, opts) => call(`${box(id)}/compose`, { method: 'POST', body, ...opts }),
    assist: (id, body, opts) => call(`${box(id)}/assist`, { method: 'POST', body, ...opts }),
    // slices 3 and 5: rules
    rules: (id, opts) => call(`${box(id)}/rules`, opts),
    saveRule: (id, rule, rid, opts) => call(rid ? `${box(id)}/rules/${enc(rid)}` : `${box(id)}/rules`, { method: rid ? 'PUT' : 'POST', body: rule, ...opts }),
    deleteRule: (id, rid, opts) => call(`${box(id)}/rules/${enc(rid)}`, { method: 'DELETE', ...opts }),
    ruleAction: (id, rid, action, opts) => call(`${box(id)}/rules/${enc(rid)}/${enc(action)}`, { method: 'POST', ...opts }),
    orderRules: (id, ids, opts) => call(`${box(id)}/rules/order`, { method: 'POST', body: { ids }, ...opts }),
    exportRules: (id, opts) => call(`${box(id)}/rules/export`, opts),
    importRules: (id, body, opts) => call(`${box(id)}/rules/import`, { method: 'POST', body, ...opts }),
    compileRule: (id, rid, dialect, opts) => call(`${box(id)}/rules/${enc(rid)}/compile/${enc(dialect)}`, opts),
    // SPEC §941.5F: the agents' mailboxes, READ ONLY (three GETs). Approving or rejecting a reply draft is the existing owner route.
    agents: opts => call('/agents', opts),
    agentTimeline: (id, params, opts) => call(`/agents/${enc(id)}/timeline${qs(params)}`, opts),
    agentEntry: (id, entryId, opts) => call(`/agents/${enc(id)}/entries/${enc(entryId)}`, opts),
    // what the agent did with each received message of an agent's mailbox (read only; 404 on a server without it)
    agentAuditThread: (mailbox, tid, opts) => call(`${box(mailbox)}/threads/${enc(tid)}/agent-audit`, opts),
    agentAuditList: (mailbox, opts) => call(`${box(mailbox)}/agent-audit`, opts),
    draftAction: (draftId, action, opts) => call(`/profiles-drafts/${enc(draftId)}/${action === 'approve' ? 'approve' : 'reject'}`, { method: 'POST', ...opts }),
    // M6: the agents page and Explain (two switches, off by default on the server). Proposals only: the decisions are the person's own answers, ids only.
    aiFeatures: opts => call('/ai/features', opts),
    aiProposals: (id, opts) => call(`${box(id)}/ai/proposals`, opts),
    aiRefresh: (id, ids, opts) => call(`${box(id)}/ai/proposals/refresh`, { method: 'POST', body: { message_ids: ids }, ...opts }),
    aiDecide: (id, body, opts) => call(`${box(id)}/ai/decisions`, { method: 'POST', body, ...opts }),
    aiAudit: (id, opts) => call(`${box(id)}/ai/audit`, opts),
    aiExplain: (id, body, opts) => call(`${box(id)}/ai/explain`, { method: 'POST', body, ...opts }),
    // SPEC §941.3.7 (attachment text in the search index) and §941.3.8 (file an attachment into ERI Files): the person's own routes
    attText: (id, opts) => call(`${box(id)}/attachment-text`, opts),
    attTextSet: (id, body, opts) => call(`${box(id)}/attachment-text`, { method: 'PUT', body, ...opts }),
    attTextRun: (id, opts) => call(`${box(id)}/attachment-text/run`, { method: 'POST', ...opts }),
    attTextRetry: (id, opts) => call(`${box(id)}/attachment-text/retry`, { method: 'POST', ...opts }),
    filingState: opts => call('/filing', opts),
    filingTree: (refresh, opts) => call(`/filing/tree${qs({ refresh })}`, opts),
    filingHint: (folder, body, opts) => call(`/filing/hints/${enc(folder)}`, { method: 'PUT', body, ...opts }),
    filingRules: opts => call('/filing/rules', opts),
    filingRuleDelete: (rid, opts) => call(`/filing/rules/${enc(rid)}`, { method: 'DELETE', ...opts }),
    filingGet: (id, mid, opts) => call(`${box(id)}/messages/${enc(mid)}/filing`, opts),
    filingPropose: (id, mid, opts) => call(`${box(id)}/messages/${enc(mid)}/filing`, { method: 'POST', ...opts }),
    filingAct: (id, pid, action, body, opts) => call(`${box(id)}/filing/${enc(pid)}/${action === 'approve' ? 'approve' : action === 'undo' ? 'undo' : 'dismiss'}`, { method: 'POST', body, ...opts }),
    providers: opts => call('/providers', opts),
    discover: (address, opts) => call('/discover', { method: 'POST', body: { address }, ...opts }),
  };
}

/** The URL of a finished export (a download for the same session, kept an hour, removed after the download). */
export function exportUrl(mailbox, exportId, { base = '/assist' } = {}) {
  return `${base}${PREFIX}/mailboxes/${enc(mailbox)}/exports/${enc(exportId)}`;
}
