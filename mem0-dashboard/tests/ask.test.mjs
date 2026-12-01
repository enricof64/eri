// SPDX-License-Identifier: AGPL-3.0-only
// Unit tests of the question cards and the side panel helpers:
// `node --test mem0-dashboard/tests/`. Fictional data only.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { cleanAsk, answerable, answeredBy, AskDraft, answerText } from '../js/chat/ask.js';
import {
  convKind, parseSeen, serializeSeen, markSeen, isUnread, initials, modelOptions, modelKey, newChatAgent, newChatStartAgent, ICONS,
  parseReasonPrefs, rememberReason, reasonForConversation,
} from '../js/chat/layout.js';

const ASK = {
  id: 'ask_demo',
  questions: [
    { title: 'Pace', question: 'Which pace?', options: [{ label: 'Relaxed', description: 'few stops' }, { label: 'Busy' }],
      allow_other: false, multi: false },
    { title: 'Interests', question: 'What to see?', options: [{ label: 'Museums' }, { label: 'Food' }, { label: 'Views' }],
      allow_other: true, multi: true },
  ],
};

test('cleanAsk keeps valid questions and normalises flags', () => {
  const a = cleanAsk(ASK);
  assert.equal(a.questions.length, 2);
  assert.equal(a.questions[0].allowOther, false);
  assert.equal(a.questions[1].multi, true);
  assert.equal(cleanAsk({ id: 'x', questions: [{ question: '' }] }), null);
  assert.equal(cleanAsk(null), null);
  assert.equal(cleanAsk({ questions: ASK.questions }), null);           // no id
  assert.equal(cleanAsk({ id: 'x', questions: [{ question: 'q?' }] }).questions[0].allowOther, true);
});

test('answerable only for the last assistant message, writable, idle', () => {
  const msgs = [{ id: 'u1', role: 'user', content: 'plan' }, { id: 'a1', role: 'assistant', content: '', ask: ASK }];
  assert.equal(answerable(msgs).id, 'a1');
  assert.equal(answerable(msgs, { busy: true }), null);
  assert.equal(answerable(msgs, { readOnly: true }), null);
  const later = msgs.concat([{ id: 'u2', role: 'user', content: 'Pace: Busy', ask_answer: { ask_id: 'ask_demo' } }]);
  assert.equal(answerable(later), null);                                  // answered: stale
  assert.equal(answeredBy(later, 'ask_demo').id, 'u2');
  assert.equal(answerable([{ id: 'a', role: 'assistant', content: 'hi' }]), null);
  assert.equal(answerable([]), null);
});

test('radio picks one; checkbox several; Other replaces a radio pick', () => {
  const d = new AskDraft(cleanAsk(ASK));
  assert.ok(d.toggle(0, 'Relaxed'));
  assert.ok(d.toggle(0, 'Busy'));
  assert.deepEqual([...d.picks[0]], ['Busy']);
  assert.equal(d.toggleOther(0), false);                                  // not allowed on q0
  assert.equal(d.toggle(0, 'Nope'), false);
  d.toggle(1, 'Views'); d.toggle(1, 'Museums');
  d.setOther(1, '  street art ');
  assert.equal(d.otherOn[1], true);                                       // typing turns Other on
  assert.ok(d.hasAnswer(0) && d.hasAnswer(1));
  assert.deepEqual(d.answer(), {
    ask_id: 'ask_demo',
    answers: [{ title: 'Pace', selected: ['Busy'], other: '' },
      { title: 'Interests', selected: ['Museums', 'Views'], other: 'street art' }],     // options' order
  });
});

test('pager: next/prev stay within bounds', () => {
  const d = new AskDraft(cleanAsk(ASK));
  assert.ok(d.isFirst && !d.isLast);
  assert.equal(d.prev(), false);
  assert.ok(d.next());
  assert.ok(d.isLast);
  assert.equal(d.question.title, 'Interests');
  assert.equal(d.next(), false);
  assert.ok(d.prev());
  assert.equal(d.page, 0);
});

test('answerText matches the server format', () => {
  assert.equal(answerText({ ask_id: 'x', answers: [
    { title: 'Format', selected: ['PDF'], other: '' },
    { title: 'Sections', selected: ['Summary', 'Charts'], other: 'an appendix' },
    { title: 'Tone', selected: [], other: '' }] }),
  'Format: PDF\nSections: Summary, Charts, an appendix\nTone: —');
  assert.equal(answerText({ ask_id: 'x', answers: [], cancelled: true }), '(I skipped your questions.)');
  assert.equal(answerText(null), '');
});

test('convKind picks the row icon', () => {
  assert.equal(convKind({ category: 'chat' }), 'chat');
  assert.equal(convKind({ category: 'chat', project_id: 'p1' }), 'project');
  assert.equal(convKind({ category: 'whatsapp' }), 'whatsapp');
  assert.equal(convKind({ category: 'imported' }), 'imported');
  assert.equal(convKind({ channel: 'code' }), 'code');
  for (const k of ['chat', 'project', 'code', 'whatsapp', 'assistant', 'imported', 'secretary', 'api'])
    assert.ok(ICONS[k].startsWith('<span class="ms chat-ico"'), k);
});

test('unread: baseline on first run, marks per conversation', () => {
  const seen = parseSeen('', 1000);
  assert.ok(seen.fresh);
  assert.equal(isUnread({ id: 'c1', updated_at: 900 }, seen), false);    // older than the baseline
  assert.equal(isUnread({ id: 'c1', updated_at: 1500 }, seen), true);
  assert.equal(isUnread({ id: 'c1', updated_at: 1500 }, seen, 'c1'), false);   // the open one
  markSeen(seen, 'c1', 1500);
  assert.equal(isUnread({ id: 'c1', updated_at: 1500 }, seen), false);
  const again = parseSeen(serializeSeen(seen), 5000);
  assert.equal(again.fresh, false);
  assert.equal(again.b, 1000);
  assert.equal(again.m.c1, 1500);
  assert.ok(parseSeen('{broken', 7).fresh);
});

test('initials', () => {
  assert.equal(initials('Alex Rivera'), 'AR');
  assert.equal(initials('alex'), 'A');
  assert.equal(initials('  '), '?');
});

test('model menu options and keys', () => {
  const agents = [{ id: 'a1', name: 'Planner' }];
  // one ERI only: reasoning is the composer's toggle, not a menu entry
  assert.deepEqual(modelOptions({ agents, reasoning: true }).map(o => o.key), ['eri', 'agent:a1']);
  assert.deepEqual(modelOptions({ agents }).map(o => o.key), ['eri', 'agent:a1']);
  assert.equal(modelKey(null), 'eri');
  assert.equal(modelKey(null, true), 'eri');
  assert.equal(modelKey('a1'), 'agent:a1');
});

test('«Reason» toggle: per conversation, off for a new chat', () => {
  const deep = 'model-deep';
  assert.equal(reasonForConversation(null, {}, deep), false);
  let prefs = rememberReason({}, 'c1', true);
  assert.equal(reasonForConversation({ id: 'c1' }, prefs, deep), true);
  assert.equal(reasonForConversation({ id: 'c2' }, prefs, deep), false);
  prefs = rememberReason(prefs, 'c1', false);
  assert.equal(reasonForConversation({ id: 'c1', model: deep }, prefs, deep), false, 'the stored choice wins');
  assert.equal(reasonForConversation({ id: 'c1' }, { c1: true }, ''), true, 'SPEC §123: the stored choice holds; the model caps decide if it applies');
  assert.equal(reasonForConversation({ id: 'c1' }, { c1: 'low' }, ''), 'low', 'a level is kept');
});

test('a chat of the old «ERI · Reason» entry opens as ERI with the toggle on', () => {
  const deep = 'model-deep';
  assert.equal(reasonForConversation({ id: 'old', model: deep, agent_id: null }, {}, deep), true);
  assert.equal(reasonForConversation({ id: 'ag', model: deep, agent_id: 'a1' }, {}, deep), false);
  assert.equal(reasonForConversation({ id: 'fast', model: 'model-fast' }, {}, deep), false);
});

test('stored «Reason» choices: parsed defensively and capped', () => {
  assert.deepEqual(parseReasonPrefs(''), {});
  assert.deepEqual(parseReasonPrefs('not json'), {});
  assert.deepEqual(parseReasonPrefs('[1]'), {});
  assert.deepEqual(parseReasonPrefs('{"a":true,"b":"x","c":false,"d":"Bad level!","e":"off","f":3}'), { a: true, b: 'x', c: false }, 'SPEC §123: a level name is kept');
  let p = {};
  for (let i = 0; i < 305; i++) p = rememberReason(p, 'c' + i, i % 2 === 0);
  assert.equal(Object.keys(p).length, 300);
  assert.equal('c0' in p, false, 'the oldest are dropped');
  assert.equal(p.c304, true);
  p = rememberReason(p, 'c5', true);                 // touched again: becomes the most recent
  assert.equal(Object.keys(p).at(-1), 'c5');
  assert.deepEqual(rememberReason({ a: true }, '', false), { a: true });
});

test('agent of a new chat in a project with a default agent', () => {
  assert.equal(newChatAgent('a1', { default_agent_id: 'a2' }), 'a1');
  assert.equal(newChatAgent('', { default_agent_id: 'a2' }), 'none');    // ERI chosen explicitly
  assert.equal(newChatAgent('', { default_agent_id: null }), null);
  assert.equal(newChatAgent('', null), null);
});

test('a new chat starts with plain ERI, never the previous chat\'s agent', () => {
  const agents = [{ id: 'chef' }, { id: 'planner' }];
  // after a chat with «chef»: «Nuova chat» (no project) is the plain assistant
  assert.equal(newChatStartAgent(null, agents), '');
  // in a project, its default agent (if it still exists)
  assert.equal(newChatStartAgent({ default_agent_id: 'planner' }, agents), 'planner');
  assert.equal(newChatStartAgent({ default_agent_id: 'gone' }, agents), '');
  assert.equal(newChatStartAgent({ default_agent_id: null }, agents), '');
  assert.equal(newChatStartAgent({ default_agent_id: 'planner' }, null), '');
});

test('cleanAsk keeps up to 8 questions and offers «Altro» by default', () => {
  const qs = Array.from({ length: 9 }, (_, i) => ({ question: `q${i}`, options: [{ label: 'a' }, { label: 'b' }] }));
  const a = cleanAsk({ id: 'x', questions: qs });
  assert.equal(a.questions.length, 8);
  assert.ok(a.questions.every((q) => q.allowOther));
});
