#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Move ERI Telefono's Android strings into the shared Compose resources of :core:phone (SPEC 540).

    python3 app-phone/tools/move_strings_to_phone.py            # apply
    python3 app-phone/tools/move_strings_to_phone.py --dry-run  # only print the counts

Re-runnable: after a rebase, run it again and it moves what is movable now and rewrites the
`R.string.x` of keys that already live in :core:phone (the new files `phone_*.xml`).

A key MOVES (app-phone/src/main/res -> core/phone/src/commonMain/composeResources) only if
  * every use is a Compose call: stringResource / pluralStringResource(R.string.x ...), and
  * it has an English and an Italian text, no `formatted="false"`, no `translatable="false"`,
  * it has no `%` that is not a positional `%N$s` / `%N$d` (Compose Resources does not collapse `%%`
    nor fill a bare `%d`), is not wrapped in "quotes", and is not a string-array.
A key that already exists in :core:phone with the SAME text in both languages is not copied: the
Android copy is deleted and the call sites read the shared one.  A key whose text DIFFERS from the
shared one is left alone (which wording wins is a product decision, not a refactor).
What stays in res/: keys read with context.getString / @StringRes / a `when` returning R.string.x,
from XML (@string/), from tests, or by the manifest.  The call sites of moved keys change from
`R.string.x` to `Res.string.x` (one `import ...phone.resources.*` per file).
"""
import glob, os, re, sys
import xml.etree.ElementTree as ET

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
RES = ROOT + '/app-phone/src/main/res'
SHARED = ROOT + '/core/phone/src/commonMain/composeResources'
KT_DIRS = [ROOT + '/app-phone/src/main/kotlin']
OTHER_DIRS = [ROOT + '/app-phone/src/test', ROOT + '/app-phone/src/androidTest', ROOT + '/app-phone/src/testDebug', ROOT + '/app-phone/src/debug/kotlin']
LANGS = ('values', 'values-it')
RES_PKG = 'io.github.enricof64.eri.phone.resources'
NEW_PREFIX = 'phone_'  # shared files written by this script: phone_strings.xml, phone_strings_studio.xml, ...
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
    return percent_to_compose(''.join(out))


def percent_to_compose(t):
    """`%%` -> `%` (Compose Resources does not collapse it) and bare `%d` / `%s` -> positional `%1$d` ... (SPEC 5xx)."""
    n = [0]
    def sub(m):
        if m.group(0) == '%%':
            return '%'
        n[0] += 1
        return '%%%d$%s' % (n[0], m.group(1))
    return re.sub(r'%%|%([sd])', sub, t)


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
        if t.strip().startswith('"') or re.search(r'%(?![sd]|\d+\$[sd])', t.replace('%%', '')) or '\\u' in t or '@string' in t:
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


# Files that have just moved to :core:phone (SPEC 5xx): every `R.string.x` in them counts as a Compose use
# (a `when` / `if` returning R.string.x becomes a StringResource) and is rewritten whatever the call is.
PORTED = [os.path.abspath(a.split('=', 1)[1]) for a in sys.argv if a.startswith('--ported=')]


def classify():
    A = {l: load(RES + '/' + l, lambda n: n.startswith('strings')) for l in LANGS}
    S = {l: load(SHARED + '/' + l) for l in LANGS}
    uses = {}
    for f in kt_files(KT_DIRS) + PORTED:
        t = open(f).read()
        for m in REF.finditer(t):
            k = uses.setdefault(m.group(2), [0, 0])
            k[0 if (f in PORTED or COMPOSE_CALL.search(t[:m.start()][-90:])) else 1] += 1
    for f in kt_files(OTHER_DIRS):
        for m in REF.finditer(open(f).read()):
            uses.setdefault(m.group(2), [0, 0])[1] += 1
    for f in glob.glob(ROOT + '/app-phone/src/main/**/*.xml', recursive=True):
        if '/res/values' in f:
            continue
        for m in re.finditer(r'@(?:string|plurals|array)/(\w+)', open(f).read()):
            uses.setdefault(m.group(1), [0, 0])[1] += 1
    pk = set()
    for f in PORTED:
        for m in REF.finditer(open(f).read()):
            pk.add(m.group(2))
    move, drop, copy, override = [], [], [], []
    for k, (e, _) in sorted(A['values'].items()):
        c, o = uses.get(k, [0, 0])
        ported = k in pk
        if not c or e.tag == 'string-array':
            continue
        if o and not ported:
            continue
        if any(k not in A[l] or A[l][k][0].tag != e.tag or 'formatted' in A[l][k][0].attrib
               or A[l][k][0].get('translatable') == 'false' or not movable_text(A[l][k][0]) for l in LANGS):
            if ported:
                print('PORTED KEY NOT MOVABLE:', k)
            continue
        if k in S['values']:
            if all(k in S[l] and cmp_value(S[l][k][0]) == norm(A[l][k][0]) for l in LANGS):
                (drop if not o else []).append(k)
            elif ported:
                override.append(k)       # the Android wording wins (SPEC 5xx)
                if not o:
                    drop.append(k)
            continue
        (copy if o else move).append(k)
    return A, move, drop, copy, override


def new_file_for(src):  # strings.xml -> phone_strings.xml ; strings_x.xml -> phone_strings_x.xml
    return NEW_PREFIX + src


def override_shared(A, S, keys):
    """Replace the shared text of `keys` by the Android one, in place (the key keeps its shared file)."""
    for l in LANGS:
        for f in sorted(glob.glob(f'{SHARED}/{l}/*.xml')):
            t = open(f).read()
            def sub(m):
                k = m.group(2)
                if k not in keys:
                    return m.group(0)
                e = A[l][k][0]
                if e.tag == 'string':
                    return f'<string name="{k}">{cmp_encode(android_decode(e.text or ""))}</string>'
                items = ''.join(f'\n        <item quantity="{q}">{cmp_encode(android_decode(x))}</item>' for q, x in text_of(e))
                return f'<plurals name="{k}">{items}\n    </plurals>'
            t2 = re.sub(r'<(string|plurals)\s+name="(\w+)"[^>]*?(?:/>|>.*?</\1>)', sub, t, flags=re.S)
            if t2 != t:
                open(f, 'w').write(t2)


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
            p = f'{SHARED}/{l}/{new_file_for(f)}'
            if os.path.exists(p):   # merge into the file an earlier run wrote
                old = open(p).read()
                add = '\n'.join(lines[2:])
                open(p, 'w').write(old.replace('</resources>', add + '\n</resources>', 1))
                continue
            lines += ['</resources>', '']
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
    for f in kt_files(KT_DIRS) + PORTED:
        t = open(f).read()
        used = {}
        ported = f in PORTED

        def sub(m):
            kind, k = m.group(1), m.group(2)
            if k not in names or kind == 'array' or not (ported or COMPOSE_CALL.search(t[:m.start()][-90:])):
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
        for fn in ('stringResource', 'pluralStringResource'):
            if re.search(r'(?<![\w.])' + fn + r'\(\s*Res\.', t2):
                need_fn.add(fn)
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
    A, move, drop, copy, override = classify()
    print(f'move {len(move)}  copy {len(copy)}  drop-duplicate {len(drop)}  override {len(override)}')
    print('override:', ' '.join(override))
    if '--dry-run' in sys.argv:
        sys.exit(0)
    S = {l: load(SHARED + '/' + l) for l in LANGS}
    override_shared(A, S, set(override))
    write_shared(A, move + copy)
    strip_res(A, move + drop)
    n = rewrite_kotlin(moved_keys_now())
    print(f'rewrote {n} Kotlin files')
