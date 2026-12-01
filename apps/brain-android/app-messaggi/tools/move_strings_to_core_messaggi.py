#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Move ERI Messaggi's Android strings into the shared Compose resources (SPEC 530).

    python3 app-messaggi/tools/move_strings_to_core_messaggi.py            # apply
    python3 app-messaggi/tools/move_strings_to_core_messaggi.py --dry-run  # only print the counts

Re-runnable: after a rebase, run it again and it moves what is movable now and rewrites the
`R.string.x` of keys that already live in :core:messaggi (the new files `messaggi_*.xml`).

A key MOVES (app-messaggi/src/main/res -> core/messaggi/src/commonMain/composeResources) only if
  * every use is a Compose call: stringResource / pluralStringResource(R.string.x ...), and
  * it has an English and an Italian text, no `formatted="false"`, no `translatable="false"`,
  * it has no `%` that is not a positional `%N$s` / `%N$d` (Compose Resources does not collapse `%%`
    nor fill a bare `%d`), is not wrapped in "quotes", and is not a string-array.
A key that already exists in :core:messaggi with the SAME text in both languages is not copied: the
Android copy is deleted and the call sites read the shared one.  A key whose text DIFFERS from the
shared one is left alone (which wording wins is a product decision, not a refactor).
What stays in res/: keys read with context.getString / @StringRes / a `when` returning R.string.x,
from XML (@string/), from tests, or by the manifest.  The call sites of moved keys change from
`R.string.x` to `Res.string.x` (one `import ...messaggi.resources.*` per file).
"""
import glob, os, re, sys
import xml.etree.ElementTree as ET

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
RES = ROOT + '/app-messaggi/src/main/res'
SHARED = ROOT + '/core/messaggi/src/commonMain/composeResources'
KT_DIRS = [ROOT + '/app-messaggi/src/main/kotlin']
OTHER_DIRS = [ROOT + '/app-messaggi/src/test', ROOT + '/app-messaggi/src/androidTest', ROOT + '/app-messaggi/src/testDebug']
LANGS = ('values', 'values-it')
RES_PKG = 'io.github.enricof64.eri.messaggi.resources'
NEW_PREFIX = 'messaggi_'  # shared files written by this script: messaggi_strings.xml, messaggi_strings_studio.xml, ...
KINDS = {'string': 'string', 'plurals': 'plurals', 'array': 'string-array'}


def load(d, only=None):
    out = {}
    for f in sorted(glob.glob(d + '/*.xml')):
        if only and not only(os.path.basename(f)):
            continue
        for e in ET.parse(f).getroot():
            if e.tag in ('string', 'plurals', 'string-array'):
                out[e.get('name')] = (e, os.path.basename(f))
    return out


def text_of(e):
    if e.tag == 'string':
        return e.text or ''
    return [(i.get('quantity'), i.text or '') for i in e]


def android_decode(s):
    """What aapt2 shows for the raw XML text of a <string>."""
    s = re.sub(r'\s+', ' ', s.strip())
    out, i = [], 0
    while i < len(s):
        c = s[i]
        if c == '\\' and i + 1 < len(s):
            n = s[i + 1]
            out.append({'n': '\n', 't': '\t'}.get(n, n))
            i += 2
        else:
            out.append(c)
            i += 1
    return ''.join(out)


def cmp_encode(s):
    s = s.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')
    return s.replace('\\', '\\\\').replace('\n', '\\n').replace('\t', '\\t')


def norm(e):
    t = text_of(e)
    return [(q, android_decode(x)) for q, x in t] if e.tag == 'plurals' else android_decode(t)


def cmp_value(e):
    """What Compose Resources shows for a shared <string>/<plurals>: raw text, only `\\n` and `\\t` are unescaped.
    None when the text holds another backslash (e.g. `\\'`): it would be shown as is, so it is NOT the Android text."""
    def one(t):
        if re.search(r'\\[^nt]', t):
            return None
        return t.replace('\\n', '\n').replace('\\t', '\t')
    t = text_of(e)
    return [(q, one(x)) for q, x in t] if e.tag == 'plurals' else one(t)


def movable_text(e):
    """True when Compose Resources would show exactly what Android shows."""
    raw = text_of(e)
    items = [t for _, t in raw] if e.tag == 'plurals' else [raw]
    for t in items:
        if t.strip().startswith('"') or re.search(r'%(?!\d+\$[sd])', t) or '\\u' in t or '@string' in t:
            return False
        if re.search(r'\\[^nt\'"@?\\]', t):
            return False
    return True


def kt_files(dirs):
    out = []
    for d in dirs:
        out += glob.glob(d + '/**/*.kt', recursive=True)
    return out


COMPOSE_CALL = re.compile(r'(?:androidx\.compose\.ui\.res\.)?(stringResource|pluralStringResource)\(\s*$')
REF = re.compile(r'\bR\.(string|plurals|array)\.(\w+)')
CALL_OPEN = re.compile(r'(?:androidx\.compose\.ui\.res\.)?(?:stringResource|pluralStringResource)\(')


def in_comment(t, pos):
    """True when `pos` sits on a `//`, `/*` or KDoc ` * ` line (a mention, not a use)."""
    line = t[t.rfind('\n', 0, pos) + 1:pos].lstrip()
    return line.startswith(('//', '/*', '*'))


def in_compose_call(t, pos):
    """True when the reference at `pos` is inside the parentheses of a stringResource( / pluralStringResource( call
    (directly after it, or in `if (c) R.string.a else R.string.b` branches of its first argument)."""
    start = max(0, pos - 240)
    best = None
    for m in CALL_OPEN.finditer(t, start, pos):
        best = m
    if best is None:
        return False
    depth = 1
    seg = t[best.end():pos]
    if '\n\n' in seg:
        return False
    for ch in seg:
        if ch == '(':
            depth += 1
        elif ch == ')':
            depth -= 1
            if depth == 0:
                return False
    # only an `if (...)` / `else` ladder may sit between the call and the reference
    return bool(re.fullmatch(r'\s*(?:if\s*\([^()]*(?:\([^()]*\)[^()]*)*\)\s*|else\s+)*(?:[\w.]*\.)?(?:R(?:es)?\.\w+\.\w+\s+else\s+)*', seg)) or bool(re.fullmatch(r'\s*(?:if\s*\(.*\)\s*)?(?:R(?:es)?\.\w+\.\w+\s+else\s+)?', seg, re.S))


def classify():
    A = {l: load(RES + '/' + l, lambda n: n.startswith('strings')) for l in LANGS}
    S = {l: load(SHARED + '/' + l) for l in LANGS}
    uses = {}
    for f in kt_files(KT_DIRS):
        t = open(f).read()
        for m in REF.finditer(t):
            if in_comment(t, m.start()):
                continue
            k = uses.setdefault(m.group(2), [0, 0])
            k[0 if in_compose_call(t, m.start()) else 1] += 1
        # already `Res.string.x` (hand-converted `when -> R.string.x` mappings): a Compose use
        for m in re.finditer(r'\bRes\.(?:string|plurals)\.(\w+)', t):
            uses.setdefault(m.group(1), [0, 0])[0] += 1
    for f in kt_files(OTHER_DIRS):
        for m in REF.finditer(open(f).read()):
            uses.setdefault(m.group(2), [0, 0])[1] += 1
    for f in glob.glob(ROOT + '/app-messaggi/src/main/**/*.xml', recursive=True):
        if '/res/values' in f:
            continue
        for m in re.finditer(r'@(?:string|plurals|array)/(\w+)', open(f).read()):
            uses.setdefault(m.group(1), [0, 0])[1] += 1
    move, drop, copy = [], [], []
    for k, (e, _) in sorted(A['values'].items()):
        c, o = uses.get(k, [0, 0])
        if not c or e.tag == 'string-array':
            continue
        if o and k in S['values']:
            continue
        if any(k not in A[l] or A[l][k][0].tag != e.tag or 'formatted' in A[l][k][0].attrib
               or A[l][k][0].get('translatable') == 'false' or not movable_text(A[l][k][0]) for l in LANGS):
            continue
        if k in S['values']:
            if all(k in S[l] and cmp_value(S[l][k][0]) == norm(A[l][k][0]) for l in LANGS):
                drop.append(k)
            continue
        # also read by Android-only code (notification, Toast, view model): the Android copy stays, the
        # Compose uses read the shared one (a unit test keeps the two texts equal)
        (copy if o else move).append(k)
    return A, move, drop, copy


def new_file_for(src):  # strings.xml -> messaggi_strings.xml ; strings_x.xml -> messaggi_strings_x.xml
    return NEW_PREFIX + src


def write_shared(A, move):
    for l in LANGS:
        by_file = {}
        for k in move:
            e, f = A[l][k]
            by_file.setdefault(f, []).append(e)
        for f, els in by_file.items():
            lines = ['<?xml version="1.0" encoding="utf-8"?>', '<resources>']
            for e in els:
                if e.tag == 'string':
                    lines.append(f'    <string name="{e.get("name")}">{cmp_encode(android_decode(e.text or ""))}</string>')
                else:
                    lines.append(f'    <plurals name="{e.get("name")}">')
                    for q, t in text_of(e):
                        lines.append(f'        <item quantity="{q}">{cmp_encode(android_decode(t))}</item>')
                    lines.append('    </plurals>')
            lines += ['</resources>', '']
            p = f'{SHARED}/{l}/{new_file_for(f)}'
            open(p, 'w').write('\n'.join(lines))


def strip_res(A, keys):
    keys = set(keys)
    elem = re.compile(r'[ \t]*<(string|plurals)\s+name="(\w+)"[^>]*?(?:/>|>.*?</\1>)[ \t]*\n?', re.S)
    for l in LANGS:
        for f in sorted(glob.glob(f'{RES}/{l}/strings*.xml')):
            t = open(f).read()
            t2 = elem.sub(lambda m: '' if m.group(2) in keys else m.group(0), t)
            if t2 == t:
                continue
            if re.search(r'<(string|plurals|string-array)\b', t2):
                open(f, 'w').write(t2)
            else:
                os.remove(f)


def moved_keys_now():
    keys = set()
    for l in LANGS:
        for k, (e, f) in load(f'{SHARED}/{l}').items():
            keys.add((e.tag, k))
    return keys


def rewrite_kotlin(moved):
    names = {k for _, k in moved}
    touched = 0
    for f in kt_files(KT_DIRS):
        t = open(f).read()
        used = {}

        def sub(m):
            kind, k = m.group(1), m.group(2)
            if k in names and kind != 'array' and in_comment(t, m.start()):
                return f'Res.{kind}.{k}'  # a KDoc / comment mention follows the key
            if k not in names or kind == 'array' or not in_compose_call(t, m.start()):
                return m.group(0)
            used[k] = kind
            return f'Res.{kind}.{k}'
        t2 = REF.sub(sub, t)
        if not used:
            continue
        used = {m.group(2): m.group(1) for m in re.finditer(r'\bRes\.(string|plurals)\.(\w+)', t2)}
        # the Android overload only takes Int ids: the call now has to be Compose Resources'
        t2 = re.sub(r'androidx\.compose\.ui\.res\.(stringResource|pluralStringResource)\((\s*)Res\.', r'org.jetbrains.compose.resources.\1(\2Res.', t2)
        imports = []
        need_fn = set()
        for m in re.finditer(r'\bRes\.(string|plurals)\.\w+', t2):
            if in_compose_call(t2, m.start()):
                need_fn.add('stringResource' if m.group(1) == 'string' else 'pluralStringResource')
        for fn in sorted(need_fn):
            imports.append(f'import org.jetbrains.compose.resources.{fn}')
        imports.append(f'import {RES_PKG}.*')
        have = set(re.findall(r'^import .*$', t2, re.M))
        imports = [i for i in imports if i not in have]
        if imports:
            last = list(re.finditer(r'^import .*$', t2, re.M))
            if last:
                pos = last[-1].end()
                t2 = t2[:pos] + '\n' + '\n'.join(imports) + t2[pos:]
            else:
                m = re.search(r'^package .*$', t2, re.M)
                t2 = t2[:m.end()] + '\n\n' + '\n'.join(imports) + t2[m.end():]
        open(f, 'w').write(t2)
        touched += 1
    return touched


if __name__ == '__main__':
    A, move, drop, copy = classify()
    print(f'move {len(move)}  drop-duplicate {len(drop)}  copy (kept in res too) {len(copy)}')
    if '--dry-run' in sys.argv:
        sys.exit(0)
    write_shared(A, move + copy)
    strip_res(A, move + drop)
    n = rewrite_kotlin(moved_keys_now())
    print(f'rewrote {n} Kotlin files')
