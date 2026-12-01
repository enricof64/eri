#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Bound nightly Graphify work without modifying the installed dependency.

The supported adapter is Graphify 0.9.92. Cache keys include the exact source
fragment, extraction prompt, model and policy. Failed fragments never become
successful cache entries or get published as a completed graph.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import time

POLICY = 'graphify-guard-v1'
# 2026-11-04: the cache key no longer contains the hash of this file nor the
# budget knobs. It did, so every edit of the guard and every budget change threw
# away the whole fragment cache (and the next night re-extracted everything). The
# key is now only what determines the answer: fragment text, prompt, model,
# slicing. Bump KEY_POLICY on purpose when a change must invalidate results.
KEY_POLICY = 'graphify-guard-key-v2'
# Entries written before 2026-11-04 were keyed with these exact values; they are
# looked up once and migrated to the v2 key, so no successful work is lost.
LEGACY_GUARD_SHA = '06f43643a4e4603f591311b370c45ce30ae7be56c7c6547082327da5b3068fd5'
LEGACY_CONFIG = {'failure_limit': 2, 'consecutive_limit': 5, 'calls': 120, 'tokens': 300000,
                 'seconds': 1800, 'output_tokens': 2048, 'slice_chars': 6000}
# Exit codes understood by update-graphs.sh.
EXIT_BREAKER = 75   # model looks broken: stop the whole job
EXIT_PARTIAL = 76   # budget spent / fragments suspended: keep going tomorrow
SHRINK_REFUSED = 'Refusing to overwrite a complete graph with a partial one'


def atomic_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(value, ensure_ascii=False))
    tmp.replace(path)


def read_json(path, default):
    try:
        return json.loads(path.read_text())
    except FileNotFoundError:
        return default


class ExtractionError(ValueError):
    """An extraction failure with a safe, fixed diagnostic message."""


class BudgetExceeded(SystemExit):
    """Bypass Graphify's catch-and-continue on ordinary extraction errors."""
    def __init__(self, reason):
        print(f'[graphify-guard] STOP: {reason}', file=sys.stderr, flush=True)
        super().__init__(EXIT_BREAKER)


class Guard:
    def __init__(self, directory, config, call, source, prompt, clock=time.monotonic, wall=time.time):
        self.directory = Path(directory)
        self.config = config
        self.call = call
        self.source = source
        self.prompt = prompt
        self.clock = clock
        self.wall = wall
        self.started = clock()
        self.errors = 0          # fragments that failed THIS run (after retries)
        self.hits = 0
        self.migrated = 0
        self.suspended = 0       # fragments skipped: failed on earlier nights
        self.deferred = 0        # fragments skipped: tonight's share is spent
        self.calls = 0
        self.file_calls = {}
        self.defer_reasons = set()
        self.consecutive = 0
        self.run_id = os.environ.get('GRAPHIFY_RUN_ID', str(time.time_ns()))
        self.budget_path = self.directory / 'run-budget.json'

    def empty(self, path):
        return {'nodes': [], 'edges': [], 'hyperedges': [], 'input_tokens': 0,
                'output_tokens': 0, 'finish_reason': 'stop', '_partial_files': [str(path)]}

    def keys(self, backend, model, deep_mode, root, path, payload):
        common = [backend, model, deep_mode, str(root), str(path), self.prompt(deep_mode), payload,
                  os.environ.get('OLLAMA_MODEL'), os.environ.get('OLLAMA_BASE_URL')]
        new = [KEY_POLICY, self.config['slice_chars']] + common
        old = [POLICY, LEGACY_GUARD_SHA, LEGACY_CONFIG] + common
        digest = lambda sig: hashlib.sha256(json.dumps(sig, sort_keys=True).encode()).hexdigest()
        return digest(new), digest(old)

    def lookup(self, key, legacy):
        target = self.directory / 'fragments' / f'{key}.json'
        entry = read_json(target, {})
        if not entry:
            # Only successes are migrated: the old failures were mostly output
            # truncated at 2048 tokens, which the new limit fixes.
            old = read_json(self.directory / 'fragments' / f'{legacy}.json', {})
            if 'result' in old:
                atomic_json(target, old)
                self.migrated += 1
                entry = old
        if (entry.get('failures', 0) >= self.config['failure_limit']
                and self.wall() - entry.get('failed_at', 0) > self.config['suspend_days'] * 86400):
            # A suspended fragment gets one more attempt every suspend_days.
            entry = dict(entry, failures=self.config['failure_limit'] - 1)
        return target, entry

    def extract(self, units, backend=None, api_key=None, model=None, root=Path('.'), *, deep_mode=False):
        root = Path(root).resolve()
        merged = {'nodes': [], 'edges': [], 'hyperedges': [], 'input_tokens': 0,
                  'output_tokens': 0, 'finish_reason': 'stop', '_partial_files': []}
        for unit in units:
            path, payload = self.source(unit, root)
            key, legacy = self.keys(backend, model, deep_mode, root, path, payload)
            target, entry = self.lookup(key, legacy)
            if 'result' in entry:
                result = copy.deepcopy(entry['result'])
                result['input_tokens'] = result['output_tokens'] = 0
                self.hits += 1
            elif entry.get('failures', 0) >= self.config['failure_limit']:
                self.suspended += 1
                result = self.empty(path)
            elif not self.reserve_call(path):
                # Not an error: the fragment stays uncached and the file is not
                # stamped in Graphify's manifest, so tomorrow resumes from here.
                self.deferred += 1
                result = self.empty(path)
            else:
                result = self.empty(path)
                out_tokens = self.config['output_tokens']
                first = True
                # A malformed response can be retried once. Permanent API errors
                # are not retried; transient errors receive bounded backoff.
                while entry.get('failures', 0) < self.config['failure_limit']:
                    if not first and not self.reserve_call(path):
                        break
                    first = False
                    os.environ['GRAPHIFY_MAX_OUTPUT_TOKENS'] = str(out_tokens)
                    finish = None
                    try:
                        result = self.call([unit], backend=backend, api_key=api_key,
                                           model=model, root=root, deep_mode=deep_mode)
                        finish = result.get('finish_reason')
                        self.charge_tokens(result)
                        self.validate(result, path, root)
                    except BudgetExceeded:
                        raise
                    except Exception as exc:
                        status = getattr(exc, 'status_code', None)
                        entry = {'failures': entry.get('failures', 0) + 1,
                                 'error_type': type(exc).__name__,
                                 'reason': str(exc) if isinstance(exc, ExtractionError) else type(exc).__name__,
                                 'finish_reason': finish, 'output_tokens': out_tokens,
                                 'failed_at': int(self.wall()), 'source_file': str(path)}
                        # Store only the error class: exception strings may contain
                        # HTTP request bodies or credentials.
                        atomic_json(target, entry)
                        print(f'[graphify-guard] failed {path.name}: {entry["reason"]} '
                              f'(finish={finish}, max_out={out_tokens}; '
                              f'{entry["failures"]}/{self.config["failure_limit"]}; fragment={key[:12]})',
                              file=sys.stderr, flush=True)
                        result = self.empty(path)
                        if status is not None and status not in (408, 429) and status < 500:
                            entry['failures'] = self.config['failure_limit']
                            atomic_json(target, entry)
                            break
                        if finish == 'length':
                            # Truncated JSON: the same limit would truncate again.
                            out_tokens = min(out_tokens * 2, self.config['retry_output_tokens'])
                        elif entry['failures'] < self.config['failure_limit']:
                            time.sleep(2)
                        continue
                    atomic_json(target, {'result': result})
                    break
                os.environ['GRAPHIFY_MAX_OUTPUT_TOKENS'] = str(self.config['output_tokens'])
                if result.get('_partial_files'):
                    if entry.get('failures'):
                        self.errors += 1
                        self.consecutive += 1
                        if self.consecutive >= self.config['consecutive_limit']:
                            raise BudgetExceeded('consecutive failed fragments')
                    else:
                        self.deferred += 1   # retry skipped because the budget ran out
                else:
                    self.consecutive = 0
            for field in ('nodes', 'edges', 'hyperedges', '_partial_files'):
                merged[field].extend(result.get(field, []))
            for field in ('input_tokens', 'output_tokens'):
                merged[field] += result.get(field, 0) or 0
        return merged

    def validate(self, result, path, root):
        if result.get('finish_reason') in ('length', 'hollow') or result.get('_partial_files'):
            raise ExtractionError('incomplete extraction')
        for field in ('nodes', 'edges', 'hyperedges'):
            if not isinstance(result.get(field), list):
                raise ExtractionError('invalid result schema')
            for item in result[field]:
                if not isinstance(item, dict) or not isinstance(item.get('source_file'), str):
                    raise ExtractionError('missing source provenance')
                source = Path(item['source_file'])
                source = (root / source).resolve() if not source.is_absolute() else source.resolve()
                # One source per call: never attribute a result to an invented
                # path or a referenced file, and never poison the upstream cache.
                if source != path:
                    raise ExtractionError('incorrect source provenance')
                item['source_file'] = str(path)
        if not result['nodes'] and not result['hyperedges']:
            raise ExtractionError('no extracted entities')

    def defer(self, reason):
        if reason not in self.defer_reasons:
            self.defer_reasons.add(reason)
            print(f'[graphify-guard] DEFER: {reason}; remaining fragments wait for the next run',
                  file=sys.stderr, flush=True)
        return False

    def reserve_call(self, path):
        """Book one model call, or return False when tonight's share is spent.

        Budgets bound the cost; running out of one is the normal way a large
        backlog is worked off over several nights, not a failure.
        """
        # ThreadPoolExecutor can drain queued tasks while propagating a
        # SystemExit from an earlier future. Keep the breaker latched so
        # those queued tasks cannot make further model calls.
        if self.consecutive >= self.config['consecutive_limit']:
            raise BudgetExceeded('consecutive failed fragments')
        if self.clock() - self.started >= self.config['seconds']:
            return self.defer('repository duration share spent')
        if self.config.get('deadline') and self.wall() >= self.config['deadline']:
            return self.defer('nightly job deadline reached')
        if self.calls >= self.config['repo_calls']:
            return self.defer('repository call share spent')
        if self.file_calls.get(str(path), 0) >= self.config['file_calls']:
            return self.defer(f'call share of {path.name} spent')
        budget = read_json(self.budget_path, {})
        if budget.get('run_id') != self.run_id:
            budget = {'run_id': self.run_id, 'calls': 0, 'tokens': 0}
        if budget['calls'] >= self.config['calls'] or budget['tokens'] >= self.config['tokens']:
            return self.defer('nightly call/token budget spent')
        budget['calls'] += 1
        atomic_json(self.budget_path, budget)
        self.calls += 1
        self.file_calls[str(path)] = self.file_calls.get(str(path), 0) + 1
        return True

    def charge_tokens(self, result):
        budget = read_json(self.budget_path, {})
        budget['tokens'] = budget.get('tokens', 0) + sum(
            result.get(k, 0) or 0 for k in ('input_tokens', 'output_tokens'))
        atomic_json(self.budget_path, budget)

    def exit_code(self, code, shrink_refused=False):
        """0 complete, EXIT_PARTIAL degraded but healthy, anything else an error."""
        incomplete = self.deferred or self.suspended or self.errors
        if code == EXIT_BREAKER:
            return code
        if code:
            # Graphify refuses to replace a bigger graph with a partial one while
            # a backlog is being worked off: the published graph is retained.
            return EXIT_PARTIAL if (shrink_refused and incomplete) else code
        # Fresh failures are an error only when they look systematic.
        if self.errors >= max(self.config['error_floor'], self.calls * self.config['error_ratio'] / 100):
            return 1
        return EXIT_PARTIAL if incomplete else 0


def markdown_ranges(text, cap, top_level=2, min_chars=1500):
    """Contiguous [start, end) fragments of a Markdown text, each <= cap chars.

    2026-11-04: fragments used to start at EVERY heading, so a 15k-line spec
    became 809 fragments, many of them a bare heading the model can only answer
    with an empty graph (a "hollow" failure, retried and then suspended). Now:
    a fragment is a top-level section (heading level <= top_level) with its
    subsections; sections shorter than min_chars join the following one; a
    section above cap is packed by sub-heading, then by paragraph. Boundaries
    depend only on the section itself (and a tiny predecessor), so appending a
    section or editing one leaves every other fragment byte-identical and its
    cache entry valid.
    """
    heads = []
    fence = None
    offset = 0
    for line in text.splitlines(keepends=True):
        match = re.match(r'^ {0,3}(`{3,}|~{3,})', line)
        if match:
            marker = match.group(1)
            if fence is None:
                fence = marker
            elif marker[0] == fence[0] and len(marker) >= len(fence):
                fence = None
        elif fence is None and offset:
            h = re.match(r'^(#{1,6})\s', line)
            if h:
                heads.append((offset, len(h.group(1))))
        offset += len(line)
    n = len(text)
    tops = [o for o, level in heads if level <= top_level] + [n]
    subs = [o for o, level in heads if level > top_level]
    start = 0
    for boundary in tops:
        if boundary - start < min_chars and boundary != n:
            continue          # tiny section: it travels with the next one
        if boundary > start:
            yield from _pack(text, start, boundary, [o for o in subs if start < o < boundary], cap)
        start = boundary


def _pack(text, start, end, cuts, cap):
    cur, last = start, None
    for point in cuts + [end]:
        if point - cur > cap and last is not None and last > cur:
            yield cur, last
            cur = last
        while point - cur > cap:   # one subsection alone is too big: by paragraph
            cut = text.rfind('\n\n', cur + cap // 2, cur + cap)
            cut = cut + 2 if cut >= 0 else cur + cap
            yield cur, cut
            cur = cut
        last = point
    if end > cur:
        yield cur, end


def main():
    from importlib.metadata import version
    if version('graphifyy') != '0.9.92':
        raise BudgetExceeded('unsupported Graphify version; review adapter before upgrading')
    import graphify.llm as llm
    import graphify.file_slice as slices

    def positive(name, default):
        value = int(os.environ.get(name, default))
        if value <= 0:
            raise ValueError(f'{name} must be positive')
        return value

    config = {key: positive(name, default) for key, name, default in (
        ('failure_limit', 'GRAPHIFY_FAILURE_LIMIT', 2),
        ('consecutive_limit', 'GRAPHIFY_CONSECUTIVE_LIMIT', 5),
        ('calls', 'GRAPHIFY_CALL_BUDGET', 120),
        ('tokens', 'GRAPHIFY_TOKEN_BUDGET', 600000),
        ('seconds', 'GRAPHIFY_REPO_SECONDS', 3000),
        ('output_tokens', 'GRAPHIFY_MAX_OUTPUT_TOKENS', 4096),
        ('slice_chars', 'GRAPHIFY_SLICE_CHARS', 6000),
        ('retry_output_tokens', 'GRAPHIFY_RETRY_OUTPUT_TOKENS', 8192),
        ('repo_calls', 'GRAPHIFY_REPO_CALL_SHARE', 80),
        ('file_calls', 'GRAPHIFY_FILE_CALL_SHARE', 60),
        ('suspend_days', 'GRAPHIFY_SUSPEND_DAYS', 14),
        ('error_floor', 'GRAPHIFY_ERROR_FLOOR', 5),
        ('error_ratio', 'GRAPHIFY_ERROR_PERCENT', 25),
    )}
    config['deadline'] = int(os.environ.get('GRAPHIFY_DEADLINE', '0') or 0)
    # SDK retries and Graphify adaptive recursion would bypass our persistent
    # failure counter. All retries belong to this guard.
    os.environ['GRAPHIFY_MAX_RETRY_DEPTH'] = '0'
    os.environ['GRAPHIFY_MAX_RETRIES'] = '0'
    os.environ['GRAPHIFY_MAX_OUTPUT_TOKENS'] = str(config['output_tokens'])
    os.environ.setdefault('GRAPHIFY_API_TIMEOUT', '90')
    original_system = llm._extraction_system

    def compact_system(*, deep=False):
        return original_system(deep=deep) + (
            '\nReturn one JSON object with nodes, edges and hyperedges arrays. '
            'Extract at most 8 important entities and 12 relationships. '
            'Use compact fields. Copy source_file exactly from the source path. '
            'Do not include commentary or reasoning in the answer.')
    llm._extraction_system = compact_system
    original_call = llm._call_openai_compat

    def structured_call(*args, **kwargs):
        extra = dict(kwargs.get('extra_body') or {})
        extra.update({'response_format': {'type': 'json_object'},
                      'chat_template_kwargs': {'enable_thinking': False}})
        kwargs['extra_body'] = extra
        return original_call(*args, **kwargs)
    llm._call_openai_compat = structured_call
    original_expand = llm.expand_oversized_files

    def expand(files, max_chars):
        expanded = []
        for item in files:
            path = Path(item)
            if path.suffix.lower() in ('.md', '.mdx', '.markdown'):
                text = slices.unit_source_text(path)
                bounds = list(markdown_ranges(text, config['slice_chars']))
                expanded.extend(slices.FileSlice(path, a, b, i, len(bounds))
                                for i, (a, b) in enumerate(bounds))
            else:
                expanded.extend(original_expand([path], min(max_chars, config['slice_chars'])))
        return expanded
    llm.expand_oversized_files = expand

    def source(unit, root):
        path = slices.unit_path(unit).resolve()
        if not path.is_relative_to(root):
            raise ValueError('source outside corpus')
        if llm._is_vision_image(path):
            payload = hashlib.sha256(path.read_bytes()).hexdigest()
        else:
            payload = llm._read_files([unit], root)
        return path, payload

    guard = Guard(os.environ['GRAPHIFY_GUARD_STATE'], config,
                  llm.extract_files_direct, source,
                  lambda deep: llm._extraction_system(deep=deep))
    llm.extract_files_direct = guard.extract
    # Graphify's public entry point re-execs itself to pin the hash seed,
    # which would discard this adapter. Dispatch in-process instead; the
    # container launches Python with PYTHONHASHSEED=0.
    from graphify.__main__ import dispatch_command
    # Resolve symlinks before the CLI derives root and source_file identities.
    if len(sys.argv) > 2 and sys.argv[1] == 'extract':
        sys.argv[2] = str(Path(sys.argv[2]).resolve())
    class Watch:
        # Graphify prints its shrink-guard refusal to stderr; remember it.
        def __init__(self, stream):
            self.stream, self.seen = stream, False
        def write(self, text):
            self.seen = self.seen or SHRINK_REFUSED in text
            return self.stream.write(text)
        def __getattr__(self, name):
            return getattr(self.stream, name)
    watch = Watch(sys.stderr)
    sys.stderr = watch
    code = 0
    try:
        dispatch_command(sys.argv[1])
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else (1 if exc.code else 0)
    finally:
        sys.stderr = watch.stream
    final = guard.exit_code(code, watch.seen)
    status = {0: 'complete', EXIT_PARTIAL: 'partial', EXIT_BREAKER: 'stopped'}.get(final, 'error')
    print(f'[graphify-guard] cache_hits={guard.hits} migrated={guard.migrated} calls={guard.calls} '
          f'failed={guard.errors} suspended={guard.suspended} deferred={guard.deferred} '
          f'status={status} graphify_exit={code}', flush=True)
    raise SystemExit(final)


if __name__ == '__main__':
    main()
