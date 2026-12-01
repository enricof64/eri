#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Move ERI Brain's Android strings into the shared Compose resources (SPEC 520).

    python3 androidApp/tools/move_strings_to_shared.py            # apply
    python3 androidApp/tools/move_strings_to_shared.py --dry-run  # only print the counts

Re-runnable (after a rebase it moves what is movable now). Same rules as app-chat/tools/move_strings_to_chatui.py:
a key MOVES only if every use is a Compose call (stringResource / pluralStringResource), it has an English and an
Italian text, and Compose Resources would show exactly the Android text. Keys read with `AppText.s`, `context.getString`,
`@StringRes`, from the manifest / XML, or from tests stay in res/.

Where a key goes (the module that will own the screens):
  * used by a file under ui/today/  -> :core:today   (composeResources/.../today_strings*.xml, package ...today.resources)
  * everything else                 -> :core:brainshell (brain_strings*.xml, package ...brainshell.resources)

`--also REGEX` (SPEC 562): keys whose name matches REGEX move to :core:brainshell even when no Kotlin file of androidApp reads them any
more (the screen that read them is now common code and names them as `Res.string.x`), as long as nothing else in androidApp does.
A key that already exists in the target module with the SAME text in both languages is not copied (the Android copy is deleted
and the call sites read the shared one). A key whose text DIFFERS is left alone, in res/, and listed: which wording wins is a
product decision, not a refactor.
"""
import glob, os, re, sys
import xml.etree.ElementTree as ET

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
RES = ROOT + '/androidApp/src/main/res'
TARGETS = {
    'bs': dict(dir=ROOT + '/core/brainshell/src/commonMain/composeResources', pkg='io.github.enricof64.eri.brainshell.resources', prefix='brain_', alias=None),
    'td': dict(dir=ROOT + '/core/today/src/commonMain/composeResources', pkg='io.github.enricof64.eri.today.resources', prefix='today_', alias='TodayRes'),
}
KT_DIRS = [ROOT + '/androidApp/src/main/kotlin']
OTHER_DIRS = [ROOT + '/androidApp/src/test', ROOT + '/androidApp/src/testDebug', ROOT + '/androidApp/src/androidTest']
LANGS = ('values', 'values-it')
ALSO = None
TODAY_FILES = '/ui/today/'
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
    """`%%` -> `%` (Compose Resources does not collapse it) and bare `%d` / `%s` -> positional `%1$d` ... (SPEC 513)."""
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


def owner_of_files(files):
    return 'td' if any(TODAY_FILES in f for f in files) else 'bs'


def shared_of(t):
    return {l: load(TARGETS[t]['dir'] + '/' + l) for l in LANGS}


def classify():
    A = {l: load(RES + '/' + l, lambda n: n.startswith('strings')) for l in LANGS}
    S = {t: shared_of(t) for t in TARGETS}
    uses, files = {}, {}
    for f in kt_files(KT_DIRS):
        t = open(f).read()
        for m in REF.finditer(t):
            k = uses.setdefault(m.group(2), [0, 0])
            k[0 if COMPOSE_CALL.search(t[:m.start()][-90:]) else 1] += 1
            files.setdefault(m.group(2), set()).add(f)
    for f in kt_files(OTHER_DIRS):
        for m in REF.finditer(open(f).read()):
            uses.setdefault(m.group(2), [0, 0])[1] += 1
    for f in glob.glob(ROOT + '/androidApp/src/**/*.xml', recursive=True):
        if '/res/values' in f:
            continue
        for m in re.finditer(r'@(?:string|plurals|array)/(\w+)', open(f).read()):
            uses.setdefault(m.group(1), [0, 0])[1] += 1
    move, drop, differ = {}, {}, []   # key -> target
    for k, (e, _) in sorted(A['values'].items()):
        c, o = uses.get(k, [0, 0])
        wanted = ALSO is not None and ALSO.search(k) is not None
        if (not c and not wanted) or o or e.tag == 'string-array':
            continue
        if any(k not in A[l] or A[l][k][0].tag != e.tag or 'formatted' in A[l][k][0].attrib
               or A[l][k][0].get('translatable') == 'false' or not movable_text(A[l][k][0]) for l in LANGS):
            continue
        t = owner_of_files(files.get(k, ()))
        # a key that already lives in the OTHER module is read from there when the text is the same
        found = [x for x in TARGETS if k in S[x]['values']]
        if found:
            x = t if t in found else found[0]
            if all(k in S[x][l] and cmp_value(S[x][l][k][0]) == norm(A[l][k][0]) for l in LANGS):
                drop[k] = x
            else:
                differ.append(k)
            continue
        move[k] = t
    return A, move, drop, differ


def write_shared(A, move):
    for l in LANGS:
        for t, tg in TARGETS.items():
            by_file = {}
            for k, tt in move.items():
                if tt != t:
                    continue
                e, f = A[l][k]
                by_file.setdefault(f, []).append(e)
            for f, els in by_file.items():
                lines = []
                for e in els:
                    if e.tag == 'string':
                        lines.append(f'    <string name="{e.get("name")}">{cmp_encode(android_decode(e.text or ""))}</string>')
                    else:
                        lines.append(f'    <plurals name="{e.get("name")}">')
                        for q, x in text_of(e):
                            lines.append(f'        <item quantity="{q}">{cmp_encode(android_decode(x))}</item>')
                        lines.append('    </plurals>')
                p = f'{tg["dir"]}/{l}/{tg["prefix"]}{f}'
                add = '\n'.join(lines)
                if os.path.exists(p):
                    cur = open(p).read()   # read first: open(p, 'w') truncates (found with the second run, SPEC 562)
                    open(p, 'w').write(cur.replace('</resources>', add + '\n</resources>', 1))
                else:
                    open(p, 'w').write('<?xml version="1.0" encoding="utf-8"?>\n<resources>\n' + add + '\n</resources>\n')


def strip_res(keys):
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


def shared_owner():
    """key -> 'bs' | 'td' for every key now in the shared resources (by name; the two modules never share a name here)."""
    out = {}
    for t in TARGETS:
        for l in LANGS:
            for k in load(f'{TARGETS[t]["dir"]}/{l}'):
                out.setdefault(k, t)
    return out


def rewrite_kotlin(owner, moved):
    touched = 0
    for f in kt_files(KT_DIRS):
        t = open(f).read()
        used = set()

        def sub(m):
            kind, k = m.group(1), m.group(2)
            if k not in moved or kind == 'array' or not COMPOSE_CALL.search(t[:m.start()][-90:]):
                return m.group(0)
            tg = owner[k]
            used.add(tg)
            return f'{TARGETS[tg]["alias"] or "Res"}.{kind}.{k}'
        t2 = REF.sub(sub, t)
        if not used:
            continue
        # the Android overload only takes Int ids: the call now has to be Compose Resources'
        t2 = re.sub(r'androidx\.compose\.ui\.res\.(stringResource|pluralStringResource)\((\s*)(\w*Res)\.', r'org.jetbrains.compose.resources.\1(\2\3.', t2)
        imports = []
        for fn in ('stringResource', 'pluralStringResource'):
            if re.search(r'(?<![\w.])' + fn + r'\(\s*\w*Res\.', t2):
                imports.append(f'import org.jetbrains.compose.resources.{fn}')
        for tg in sorted(used):
            g = TARGETS[tg]
            if g['alias']:
                imports.append(f'import {g["pkg"]}.Res as {g["alias"]}')
            else:
                imports.append(f'import {g["pkg"]}.Res')
            imports.append(f'import {g["pkg"]}.*')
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
    if '--also' in sys.argv:
        ALSO = re.compile(sys.argv[sys.argv.index('--also') + 1])
    A, move, drop, differ = classify()
    print(f'move {len(move)} (bs {sum(1 for v in move.values() if v == "bs")}, td {sum(1 for v in move.values() if v == "td")})  drop-duplicate {len(drop)}  differ {len(differ)}')
    print('differ (text differs from the shared one, left in res/):', ' '.join(differ))
    if '--dry-run' in sys.argv:
        sys.exit(0)
    write_shared(A, move)
    strip_res(list(move) + list(drop))
    owner = shared_owner()
    n = rewrite_kotlin(owner, set(move) | set(drop))
    print(f'rewrote {n} Kotlin files')
