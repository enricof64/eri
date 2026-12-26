// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Mail M9, slice 2: the sender card in the reading pane. It says what the person's OWN address book knows about the address
 * (name, company, last contact, how many notes) and nothing else: no link to the CRM is made from here, and nothing is created in it.
 * Asked once per address, only when the server has it on; a failure just means no card. `cards[addr]` = the server's answer.
 */
import { escHtml } from '../finance/esc.js';
import { icon } from '../icons.js';
import { cleanText } from '../mail/safe-text.js';

export const keyOf = addr => String(addr || '').trim().toLowerCase();

export function senderCardHtml(h, card) {
  if (!card || card.known === null || card.known === undefined) return '';
  if (!card.known) return `<p class="ma-sendercard ma-muted" data-sender-card="unknown">${icon('person')}<span>${escHtml(h.t('mail.app.sender.unknown'))}</span></p>`;
  const c = card.contact || {};
  const bits = [c.job, c.company].filter(Boolean).join(', ');
  const facts = [bits, c.last_interaction ? h.t('mail.app.sender.last', { date: c.last_interaction }) : '', c.notes ? h.t('mail.app.sender.notes', { n: c.notes }) : ''].filter(Boolean);
  const factsHtml = facts.length ? `<span class="ma-muted"> · ${escHtml(facts.join(' · '))}</span>` : '';
  return `<p class="ma-sendercard" data-sender-card="known">${icon('person')}<span><b>${escHtml(cleanText(c.name || card.address))}</b>${factsHtml}</span></p>`;
}

export function createCards({ source, repaint }) {
  const cards = {};
  const asked = new Set();
  return {
    cards,
    /** Ask for the senders of the open messages of a thread (once each). */
    load(th, enabled) {
      if (!enabled || !source.senderCard) return;
      for (const m of th.messages || []) {
        const k = keyOf(m.from && m.from.addr);
        if (!k || asked.has(k) || !/^[^\s@]+@[^\s@]+$/.test(k)) continue;
        asked.add(k);
        Promise.resolve(source.senderCard(k)).then(c => { cards[k] = c || null; repaint(); }).catch(() => { asked.delete(k); /* no card, asked again next time */ });
      }
    },
  };
}
