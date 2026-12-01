// SPDX-License-Identifier: AGPL-3.0-only
// Note editor: the pure formatting transforms (js/tabs/note-format.js, SPEC §216).
// Notation: «|» is a caret, «‹…›» a selection.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import * as F from '../js/tabs/note-format.js';
import * as NM from '../js/tabs/note-model.js';
import { renderMarkdown } from '../js/chat/markdown.js';

const parse = str => {
  let s = str.indexOf('‹'), e;
  if (s >= 0) { e = str.indexOf('›') - 1; return { text: str.replace('‹', '').replace('›', ''), s, e }; }
  s = str.indexOf('|');
  return { text: str.replace('|', ''), s, e: s };
};
const show = r => {
  if (!r) return null;
  const { text, start, end } = r;
  if (start === end) return text.slice(0, start) + '|' + text.slice(start);
  return text.slice(0, start) + '‹' + text.slice(start, end) + '›' + text.slice(end);
};
const run = (fn, input, ...args) => { const p = parse(input); return show(fn(p.text, p.s, p.e, ...args)); };
const inline = kind => (t, s, e) => F.toggleInline(t, s, e, kind);

test('bold: selection wrapped, selection stays on the text; again = off', () => {
  assert.equal(run(inline('bold'), 'a ‹bc› d'), 'a **‹bc›** d');
  assert.equal(run(inline('bold'), 'a **‹bc›** d'), 'a ‹bc› d');
});
test('bold: caret puts the marks around it (the app)', () => {
  assert.equal(run(inline('bold'), 'ab|cd'), 'ab****|cd'.replace('****|', '**|**'));
  assert.equal(run(inline('bold'), 'ab**|**cd'), 'ab|cd');
});
test('bold: marks inside the selection are taken away too', () => {
  assert.equal(run(inline('bold'), 'a ‹**bc**› d'), 'a ‹bc› d');
});
test('bold: whitespace at the selection edges stays outside the marks', () => {
  assert.equal(run(inline('bold'), 'a‹ bc ›d'), 'a‹ **bc** ›d');
});
test('bold: a whitespace-only selection does nothing', () => {
  assert.equal(run(inline('bold'), 'a‹ ›b'), null);
});
test('italic / strike / code', () => {
  assert.equal(run(inline('italic'), 'a ‹bc› d'), 'a *‹bc›* d');
  assert.equal(run(inline('italic'), 'a *‹bc›* d'), 'a ‹bc› d');
  assert.equal(run(inline('strike'), 'a ‹bc› d'), 'a ~~‹bc›~~ d');
  assert.equal(run(inline('strike'), 'a ~~‹bc›~~ d'), 'a ‹bc› d');
  assert.equal(run(inline('code'), 'a ‹bc› d'), 'a `‹bc›` d');
  assert.equal(run(inline('code'), 'a `‹bc›` d'), 'a ‹bc› d');
  assert.equal(run(inline('code'), 'a|b'), 'a`|`b');
});
test('italic and bold share the asterisk without eating each other', () => {
  assert.equal(run(inline('italic'), 'a **‹bc›** d'), 'a ***‹bc›*** d');
  assert.equal(run(inline('bold'), 'a *‹bc›* d'), 'a ***‹bc›*** d');
  assert.equal(run(inline('italic'), 'a ***‹bc›*** d'), 'a **‹bc›** d');
  assert.equal(run(inline('bold'), 'a ***‹bc›*** d'), 'a *‹bc›* d');
  assert.equal(run(inline('italic'), 'a ‹**bc**› d'), 'a *‹**bc**›* d');
});
test('inline marks on a multi-line selection: line by line, blank lines left alone', () => {
  const r = F.toggleInline('one\n\ntwo', 0, 8, 'bold');
  assert.equal(r.text, '**one**\n\n**two**');
  const back = F.toggleInline(r.text, r.start, r.end, 'bold');
  assert.equal(back.text, 'one\n\ntwo');
  assert.deepEqual([back.start, back.end], [0, 8]);
});
test('inline marks: UTF-16 offsets with emoji and combining characters', () => {
  const t = 'a😀b éx';
  const r = F.toggleInline(t, 1, 4, 'bold');   // «😀b» is 3 code units
  assert.equal(r.text, 'a**😀b** éx');
  assert.deepEqual([r.start, r.end], [3, 6]);
  const u = F.toggleInline('é', 0, 2, 'italic');
  assert.equal(u.text, '*é*');
});
test('inline marks: idempotent round trip', () => {
  for (const k of ['bold', 'italic', 'strike', 'code']) {
    const a = F.toggleInline('hello world', 6, 11, k);
    const b = F.toggleInline(a.text, a.start, a.end, k);
    assert.equal(b.text, 'hello world', k);
    assert.deepEqual([b.start, b.end], [6, 11], k);
  }
});

test('heading: level, switch level, same level reverts, 0 = Normale', () => {
  assert.equal(run(F.setHeading, 'ab|c', 1), '# ab|c');
  assert.equal(run(F.setHeading, '|abc', 2), '## |abc');
  assert.equal(run(F.setHeading, '# a|bc', 3), '### a|bc');
  assert.equal(run(F.setHeading, '## a|bc', 2), 'a|bc');
  assert.equal(run(F.setHeading, '### a|bc', 0), 'a|bc');
  assert.equal(run(F.setHeading, 'plain|', 0), 'plain|');
});
test('heading: a caret in the prefix lands after it; selection keeps its text', () => {
  assert.equal(run(F.setHeading, '|abc', 1), '# |abc');
  assert.equal(run(F.setHeading, '‹ab›c', 1), '# ‹ab›c');
});
test('heading: only the cursor line; multi-line applies to all non-blank lines', () => {
  assert.equal(run(F.setHeading, 'one\nt|wo\nthree', 2), 'one\n## t|wo\nthree'.replace('t|wo', 't|wo'));
  assert.equal(run(F.setHeading, '‹one\n\ntwo›', 1), '# ‹one\n\n# two›');
  assert.equal(run(F.setHeading, '‹# one\n# two›', 1), '‹one\ntwo›');
  assert.equal(run(F.setHeading, '‹# one\ntwo›', 1), '‹# one\n# two›');
});
test('heading: the cycle H1 → H2 → H3 → H3 again = plain', () => {
  let t = 'title', r;
  r = F.setHeading(t, 2, 2, 1); assert.equal(r.text, '# title');
  r = F.setHeading(r.text, r.start, r.end, 2); assert.equal(r.text, '## title');
  r = F.setHeading(r.text, r.start, r.end, 3); assert.equal(r.text, '### title');
  r = F.setHeading(r.text, r.start, r.end, 3); assert.equal(r.text, 'title');
});

test('bullet: the app cycle plain → bullet → plain, checklist item → bullet', () => {
  assert.equal(run(F.toggleBullet, 'ab|c'), '- ab|c'.replace('- ab|c', '- ab|c'));
  assert.equal(run(F.toggleBullet, '- ab|c'), 'ab|c');
  assert.equal(run(F.toggleBullet, '- [ ] ab|c'), '- ab|c');
  assert.equal(run(F.toggleBullet, '  - [x] ab|c'), '  - ab|c');
  assert.equal(run(F.toggleBullet, '1. ab|c'), '- ab|c');
  assert.equal(run(F.toggleBullet, '|'), '- |');
});
test('bullet: indentation is kept; selection and caret move with the text', () => {
  assert.equal(run(F.toggleBullet, '  a|b'), '  - a|b');
  assert.equal(run(F.toggleBullet, '‹ab›'), '- ‹ab›');
});
test('checklist: the app cycle plain → item → plain, bullet → item with the same marker', () => {
  assert.equal(run(F.toggleChecklist, 'ab|c'), '- [ ] ab|c');
  assert.equal(run(F.toggleChecklist, '- [ ] ab|c'), 'ab|c');
  assert.equal(run(F.toggleChecklist, '- [x] ab|c'), 'ab|c');
  assert.equal(run(F.toggleChecklist, '* ab|c'), '* [ ] ab|c');
  assert.equal(run(F.toggleChecklist, '  + ab|c'), '  + [ ] ab|c');
  assert.equal(run(F.toggleChecklist, '1. ab|c'), '- [ ] ab|c');
});
test('lists on several lines: all converted, blank lines skipped; all already → removed', () => {
  assert.equal(run(F.toggleBullet, '‹a\n\nb›'), '- ‹a\n\n- b›');
  assert.equal(run(F.toggleBullet, '‹- a\n- b›'), '‹a\nb›');
  assert.equal(run(F.toggleBullet, '‹- a\nb›'), '‹- a\n- b›');
  assert.equal(run(F.toggleChecklist, '‹a\n- b›'), '- [ ] ‹a\n- [ ] b›'.replace('- [ ] b', '- [ ] b'));
  assert.equal(run(F.toggleChecklist, '‹- [ ] a\n- [x] b›'), '‹a\nb›');
});
test('numbered: 1. 2. 3., continues the list above, off again, CRLF kept', () => {
  assert.equal(run(F.toggleNumbered, '‹a\nb\nc›'), '1. ‹a\n2. b\n3. c›');
  assert.equal(run(F.toggleNumbered, '‹1. a\n2. b›'), '‹a\nb›');
  assert.equal(run(F.toggleNumbered, '3. a\nb|'), '3. a\n4. b|');
  assert.equal(run(F.toggleNumbered, '- a|'), '1. a|');
  assert.equal(F.toggleNumbered('a\r\nb', 0, 4).text, '1. a\r\n2. b');
});
test('quote: on, off, several lines, keeps indent', () => {
  assert.equal(run(F.toggleQuote, 'a|b'), '> a|b');
  assert.equal(run(F.toggleQuote, '> a|b'), 'a|b');
  assert.equal(run(F.toggleQuote, '>a|b'), 'a|b');
  assert.equal(run(F.toggleQuote, '‹a\nb›'), '> ‹a\n> b›');
  assert.equal(run(F.toggleQuote, '‹> a\n> b›'), '‹a\nb›');
});
test('line toggles: selection ending right at a line start leaves that line out', () => {
  assert.equal(run(F.toggleBullet, '‹a\n›b'), '- ‹a\n›b');
});

test('indent / outdent: list lines and multi-line selections only', () => {
  assert.equal(run(F.indent, '- a|b'), '  - a|b');
  assert.equal(run(F.indent, '  - a|b', true), '- a|b');
  assert.equal(run(F.indent, '- a|b', true), '- a|b');
  assert.equal(run(F.indent, '1. a|b'), '  1. a|b');
  assert.equal(run(F.indent, 'plain|'), null);
  assert.equal(run(F.indent, 'plain|', true), null);
  assert.equal(run(F.indent, '‹a\n\nb›'), '  ‹a\n\n  b›');
  assert.equal(run(F.indent, '‹  a\n  b›', true), '‹a\nb›');
  assert.equal(run(F.indent, '\t- a|', true), '- a|');
  assert.equal(run(F.indent, '    - a|', true), '  - a|');
});

test('code block: caret → after the line, caret on the empty line (the app); empty text', () => {
  assert.equal(run(F.codeBlock, 'ab|c\nz'), 'abc\n```\n|\n```\nz');
  assert.equal(run(F.codeBlock, '|'), '```\n|\n```');
  assert.equal(F.codeBlock('a\r\nb', 1, 1).text, 'a\r\n```\r\n\r\n```\r\nb');
});
test('code block: a selection is wrapped, again = unwrapped', () => {
  assert.equal(run(F.codeBlock, 'x\n‹a\nb›\ny'), 'x\n```\n‹a\nb›\n```\ny');
  assert.equal(run(F.codeBlock, 'x\n```\n‹a\nb›\n```\ny'), 'x\n‹a\nb›\ny');
  assert.equal(run(F.codeBlock, '‹a›'), '```\n‹a›\n```');
  assert.equal(run(F.codeBlock, 'x\n```\n‹a›\n```'), 'x\n‹a›');
});

test('link: selection → [sel](url) with url selected; a URL → [](url) caret in brackets; caret → [](url)', () => {
  assert.equal(run(F.link, 'see ‹the docs› now'), 'see [the docs](‹url›) now');
  assert.equal(run(F.link, 'see ‹https://x.org/a?b=1› now'), 'see [|](https://x.org/a?b=1) now');
  assert.equal(run(F.link, 'see | now'), 'see [|](url) now');
  const r = F.link('😀 hi', 3, 5);
  assert.equal(r.text, '😀 [hi](url)');
  assert.equal(r.text.slice(r.start, r.end), 'url');
});

test('rule: after the cursor line with a blank line before it, never a setext heading', () => {
  assert.equal(run(F.rule, 'ab|c\nz'), 'abc\n\n---\n|z');
  assert.equal(run(F.rule, '|\nz'), '---\n|z');
  assert.equal(run(F.rule, 'abc|'), 'abc\n\n---\n|');
  assert.equal(F.rule('a\r\nb', 0, 0).text, 'a\r\n\r\n---\r\nb');
});

test('Enter in a checklist: splits, new item unchecked with the same lead', () => {
  assert.equal(run(F.enter, '- [ ] ab|cd'), '- [ ] ab\n- [ ] |cd');
  assert.equal(run(F.enter, '- [x] abcd|'), '- [x] abcd\n- [ ] |');
  assert.equal(run(F.enter, '  * [X] a|'), '  * [X] a\n  * [ ] |');
  assert.equal(run(F.enter, 'x\n- [ ] a|\ny'), 'x\n- [ ] a\n- [ ] |\ny');
});
test('Enter on an empty item ends the list: the whole line goes (the app)', () => {
  assert.equal(run(F.enter, '- [ ] a\n- [ ] |'), '- [ ] a\n|');
  assert.equal(run(F.enter, '- [ ]|'), '|');
  assert.equal(run(F.enter, '  - [ ] |'), '|');
  assert.equal(run(F.enter, '- |'), '|');
  assert.equal(run(F.enter, '> |'), '|');
  assert.equal(run(F.enter, '3. |'), '|');
});
test('Enter: bullets, numbered lists (n+1) and quotes continue; plain text / marker / selection → browser', () => {
  assert.equal(run(F.enter, '- ab|'), '- ab\n- |');
  assert.equal(run(F.enter, '  + ab|cd'), '  + ab\n  + |cd');
  assert.equal(run(F.enter, '9. ab|'), '9. ab\n10. |');
  assert.equal(run(F.enter, '2) ab|'), '2) ab\n3) |');
  assert.equal(run(F.enter, '> ab|'), '> ab\n> |');
  assert.equal(run(F.enter, 'plain|'), null);
  assert.equal(run(F.enter, '- |ab'), '- \n- |ab');   // the app: the text moves to the new item
  assert.equal(run(F.enter, '|- ab'), null);
  assert.equal(run(F.enter, '- ‹a›b'), null);
  assert.equal(run(F.enter, '**bold**|'), null);
  assert.equal(run(F.enter, '---|'), null);
});
test('Enter keeps the text\'s CRLF', () => {
  assert.equal(F.enter('- a\r\nb', 3, 3).text, '- a\r\n- \r\nb');
  assert.equal(F.enter('- a\r\n- ', 7, 7).text, '- a\r\n');
});
test('Enter with emoji before the caret (UTF-16 offsets)', () => {
  assert.equal(run(F.enter, '- 😀|b'), '- 😀\n- |b');
});

test('Backspace right after a marker: the item becomes plain text (the app), elsewhere → browser', () => {
  assert.equal(run(F.backspace, '- [ ] |ab'), '|ab');
  assert.equal(run(F.backspace, '  - [x] |ab'), '|ab');
  assert.equal(run(F.backspace, '- |ab'), '|ab');
  assert.equal(run(F.backspace, '1. |ab'), '|ab');
  assert.equal(run(F.backspace, '> |ab'), '|ab');
  assert.equal(run(F.backspace, '- [ ] a|b'), null);
  assert.equal(run(F.backspace, '|- ab'), null);
  assert.equal(run(F.backspace, 'ab|'), null);
  assert.equal(run(F.backspace, '- ‹a›b'), null);
  assert.equal(run(F.backspace, 'x\n- [ ] |a'), 'x\n|a');
});

test('empty text and out-of-range selections never throw', () => {
  for (const f of [F.setHeading, (t, s, e) => F.toggleInline(t, s, e, 'bold'), F.toggleBullet, F.toggleChecklist, F.toggleNumbered, F.toggleQuote, F.indent, F.codeBlock, F.link, F.rule, F.enter, F.backspace]) {
    assert.doesNotThrow(() => f('', 0, 0, 1));
    assert.doesNotThrow(() => f('ab', -5, 99, 1));
    assert.doesNotThrow(() => f('ab', 2, 0, 1));
  }
  assert.equal(F.toggleBullet('', 0, 0).text, '- ');
});
test('a reversed selection (end before start) behaves like the forward one', () => {
  assert.deepEqual(F.toggleInline('abcd', 3, 1, 'bold'), F.toggleInline('abcd', 1, 3, 'bold'));
});

test('classify', () => {
  assert.equal(F.classify('- [x] a').kind, 'check');
  assert.equal(F.classify('- [x] a').checked, true);
  assert.equal(F.classify('  - a').kind, 'bullet');
  assert.equal(F.classify('12. a').kind, 'numbered');
  assert.equal(F.classify('> a').kind, 'quote');
  assert.equal(F.classify('   ').kind, 'blank');
  assert.equal(F.classify('**a**').kind, 'plain');
  assert.equal(F.classify('# a').kind, 'plain');
  assert.equal(F.classify('- [ ] a').lead, 6);
});

test('diffEdit: the smallest replacement, never inside a surrogate pair', () => {
  assert.deepEqual(F.diffEdit('abcd', 'ab**cd'), { at: 2, remove: 0, insert: '**' });
  assert.deepEqual(F.diffEdit('ab**cd', 'abcd'), { at: 2, remove: 2, insert: '' });
  assert.deepEqual(F.diffEdit('same', 'same'), { at: 4, remove: 0, insert: '' });
  assert.deepEqual(F.diffEdit('', 'x'), { at: 0, remove: 0, insert: 'x' });
  for (const [a, b] of [['😀', '😁'], ['x😀', 'x😁'], ['😀y', '😁y'], ['a😀b', 'a😁b'], ['\u{1F600}', 'x\u{1F600}'], ['aaa', 'aa'], ['a', 'aa']]) {
    const d = F.diffEdit(a, b);
    assert.equal(a.slice(0, d.at) + d.insert + a.slice(d.at + d.remove), b, `${a} → ${b}`);
    const hi = c => c >= 0xd800 && c <= 0xdbff, lo = c => c >= 0xdc00 && c <= 0xdfff;
    assert.ok(!(d.at > 0 && hi(a.charCodeAt(d.at - 1)) && lo(a.charCodeAt(d.at))), `split at ${d.at}: ${a}`);
    const end = d.at + d.remove;
    assert.ok(!(end > 0 && end < a.length && hi(a.charCodeAt(end - 1)) && lo(a.charCodeAt(end))), `split at end: ${a}`);
  }
});
test('diffEdit rebuilds every transform\'s output', () => {
  const cases = [['a ‹bc› d', t => F.toggleInline(t.text, t.s, t.e, 'bold')], ['x|', t => F.toggleChecklist(t.text, t.s, t.e)], ['😀 ‹é›', t => F.toggleInline(t.text, t.s, t.e, 'italic')]];
  for (const [inp, fn] of cases) {
    const p = parse(inp), r = fn(p);
    const d = F.diffEdit(p.text, r.text);
    assert.equal(p.text.slice(0, d.at) + d.insert + p.text.slice(d.at + d.remove), r.text);
  }
});

test('toggleTask: the app\'s Checklists.toggle', () => {
  assert.equal(F.toggleTask('- [ ] a\n- [x] b', 0), '- [x] a\n- [x] b');
  assert.equal(F.toggleTask('- [ ] a\n- [x] b', 1), '- [ ] a\n- [ ] b');
  assert.equal(F.toggleTask('  * [X]  a  ', 0), '  * [ ]  a');
  assert.equal(F.toggleTask('1. [ ] a', 0), '1. [x] a');
  assert.equal(F.toggleTask('plain', 0), 'plain');
  assert.equal(F.toggleTask('- [ ] a', 5), '- [ ] a');
  assert.equal(F.toggleTask('- [ ] a\r\n- [ ] b\r\n', 1), '- [ ] a\n- [x] b\n');
  assert.equal(F.toggleTask('x\r- [ ] a', 1), 'x\n- [x] a');
});

const FIXTURES = [
  '- [ ] a\n- [x] b\n- plain',
  '- [ ] a\r\n- [x] b\r\n',
  '# T\n\n- [ ] one\n  - [x] nested\n* [ ] star\n+ [X] plus\n1. [ ] ordered\n2) [x] paren',
  '```\n- [ ] in fence\n```\n- [ ] after',
  '~~~\n- [ ] in tilde\n~~~\n- [x] after',
  '- [ ]\n- [ ] \n- [ ]x\n-[ ] a\n- [] a\n- [ ] ok',
  '> - [ ] quoted\n- [ ] free',
  '\t- [ ] tab\n  - [ ] two',
  'text [ ] not a list\n- not [ ] a task',
  '- [ ] a\n\n\n- [x] b',
  '```js\ncode\n```\n```\n- [ ] x\n```',
  '    - [ ] four spaces',
];
test('taskLines: the same count the renderer draws as checkboxes', () => {
  for (const md of FIXTURES) {
    const drawn = (renderMarkdown(md.replace(/\r\n|\r/g, '\n')).match(/class="md-task"/g) || []).length;
    assert.equal(F.taskLines(md).length, drawn, JSON.stringify(md));
  }
});
test('taskLines: order and line numbers', () => {
  assert.deepEqual(F.taskLines('# T\n- [ ] a\ntext\n- [x] b\r\n- c'), [1, 3]);
  assert.deepEqual(F.taskLines('```\n- [ ] x\n```\n- [ ] y'), [3]);
  assert.deepEqual(F.taskLines(''), []);
});

// Title derivation: NoteTitles.kt (apps/brain-android/app-notes/.../sync/NoteTitles.kt)
test('title: same as the app\'s NoteTitles.fromContent', () => {
  const T = NM.titleFromContent;
  assert.equal(T('# Hello'), 'Hello');
  assert.equal(T('###### Deep'), 'Deep');
  assert.equal(T('####### seven'), '####### seven');   // 7 hashes: no heading lead
  assert.equal(T('- [x] done'), 'done');
  assert.equal(T('- [ ] todo'), 'todo');
  assert.equal(T('* item'), 'item');
  assert.equal(T('> quote'), 'quote');
  assert.equal(T('>quote'), 'quote');
  assert.equal(T('1. first'), 'first');
  assert.equal(T('2) second'), 'second');
  assert.equal(T('**bold** _it_ `c` ~~s~~'), 'bold it c s');
  assert.equal(T('a/b\\c'), 'a-b-c');
  assert.equal(T('\n\n  \n  second line  \nthird'), 'second line');
  assert.equal(T(''), '');
  assert.equal(T('   \n\t\n'), '');
  assert.equal(T('a\rb'), 'a');            // lineSequence() splits a lone CR
  assert.equal(T('\r\n\r\nz'), 'z');
  assert.equal(T('x'.repeat(100)), 'x'.repeat(100));
  assert.equal(T('x'.repeat(101)), 'x'.repeat(100) + '…');
  assert.equal(T('x'.repeat(99) + ' y z'), 'x'.repeat(99) + '…');   // cut at 100, then trimEnd
  // an emoji across the cut is split the same way on both sides (take(100) counts UTF-16 units)
  assert.equal(T('x'.repeat(99) + '😀😀'), 'x'.repeat(99) + '\ud83d' + '…');
});
test('title: the Kotlin source still has the regex and the limit this port mirrors', () => {
  let kt;
  try { kt = readFileSync(new URL('../../apps/brain-android/core/notes/src/commonMain/kotlin/io/github/enricof64/eri/notes/sync/NoteTitles.kt', import.meta.url), 'utf8'); } catch { return; }   // the image build has no apps/ (a wrong path used to land here silently: see SPEC 702)
  assert.match(kt, /const val MAX = 100/);
  assert.ok(kt.includes('#{1,6}\\s+|[-*+]\\s+\\[[ xX]]\\s+|[-*+]\\s+|>\\s*|\\d+[.)]\\s+'));
  assert.ok(kt.includes('[*_`~]+') && kt.includes("replace('/', '-').replace('\\\\', '-')"));
});

test('the toolbar only uses icons the self-hosted font has', () => {
  const names = new Set(readFileSync(new URL('../fonts/material-symbols.txt', import.meta.url), 'utf8')
    .split(/\r?\n/).map(l => l.replace(/#.*/, '').trim()).filter(Boolean));
  const src = readFileSync(new URL('../js/tabs/note.js', import.meta.url), 'utf8');
  const used = [...src.matchAll(/icon:\s*'([a-z0-9_]+)'/g)].map(m => m[1]);
  assert.ok(used.length >= 15, 'the toolbar table is there');
  for (const n of used) assert.ok(names.has(n), `${n} is not in fonts/material-symbols.txt`);
});
test('inline marks: two spans on one line are not one wrapped selection', () => {
  assert.equal(run(inline('bold'), '‹**a** and **b**›'), '**‹**a** and **b**›**');
  assert.equal(run(inline('italic'), '‹*a* and *b*›'), '*‹*a* and *b*›*');
});
