#!/usr/bin/env python3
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
        super().__init__(75)


class Guard:
    def __init__(self, directory, config, call, source, prompt, clock=time.monotonic):
        self.directory = Path(directory)
        self.config = config
        self.call = call
        self.source = source
        self.prompt = prompt
        self.clock = clock
        self.started = clock()
        self.errors = 0
        self.hits = 0
        self.suspended = 0
        self.consecutive = 0
        self.run_id = os.environ.get('GRAPHIFY_RUN_ID', str(time.time_ns()))
        self.budget_path = self.directory / 'run-budget.json'

    def empty(self, path):
        return {'nodes': [], 'edges': [], 'hyperedges': [], 'input_tokens': 0,
                'output_tokens': 0, 'finish_reason': 'stop', '_partial_files': [str(path)]}

    def extract(self, units, backend=None, api_key=None, model=None, root=Path('.'), *, deep_mode=False):
        root = Path(root).resolve()
        merged = {'nodes': [], 'edges': [], 'hyperedges': [], 'input_tokens': 0,
                  'output_tokens': 0, 'finish_reason': 'stop', '_partial_files': []}
        for unit in units:
            path, payload = self.source(unit, root)
            signature = [POLICY, hashlib.sha256(Path(__file__).read_bytes()).hexdigest(), self.config, backend, model, deep_mode,
                         str(root), str(path), self.prompt(deep_mode), payload,
                         os.environ.get('OLLAMA_MODEL'), os.environ.get('OLLAMA_BASE_URL')]
            key = hashlib.sha256(json.dumps(signature, sort_keys=True).encode()).hexdigest()
            target = self.directory / 'fragments' / f'{key}.json'
            entry = read_json(target, {})
            if 'result' in entry:
                result = copy.deepcopy(entry['result'])
                result['input_tokens'] = result['output_tokens'] = 0
                self.hits += 1
            elif entry.get('failures', 0) >= self.config['failure_limit']:
                self.suspended += 1
                self.errors += 1
                result = self.empty(path)
            else:
                result = self.empty(path)
                # A malformed response can be retried once. Permanent API errors
                # are not retried; transient errors receive bounded backoff.
                while entry.get('failures', 0) < self.config['failure_limit']:
                    self.reserve_call()
                    try:
                        result = self.call([unit], backend=backend, api_key=api_key,
                                           model=model, root=root, deep_mode=deep_mode)
                        self.charge_tokens(result)
                        self.validate(result, path, root)
                    except BudgetExceeded:
                        raise
                    except Exception as exc:
                        status = getattr(exc, 'status_code', None)
                        entry = {'failures': entry.get('failures', 0) + 1,
                                 'error_type': type(exc).__name__,
                                 'reason': str(exc) if isinstance(exc, ExtractionError) else type(exc).__name__,
                                 'source_file': str(path)}
                        # Store only the error class: exception strings may contain
                        # HTTP request bodies or credentials.
                        atomic_json(target, entry)
                        print(f'[graphify-guard] failed {path.name}: {entry["reason"]} '
                              f'({entry["failures"]}/{self.config["failure_limit"]}; fragment={key[:12]})',
                              file=sys.stderr, flush=True)
                        result = self.empty(path)
                        if status is not None and status not in (408, 429) and status < 500:
                            entry['failures'] = self.config['failure_limit']
                            atomic_json(target, entry)
                            break
                        if entry['failures'] < self.config['failure_limit']:
                            time.sleep(2)
                        continue
                    atomic_json(target, {'result': result})
                    break
                if result.get('_partial_files'):
                    self.errors += 1
                    self.consecutive += 1
                    if self.consecutive >= self.config['consecutive_limit']:
                        raise BudgetExceeded('consecutive failed fragments')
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

    def reserve_call(self):
        # ThreadPoolExecutor can drain queued tasks while propagating a
        # SystemExit from an earlier future. Keep the breaker latched so
        # those queued tasks cannot make further model calls.
        if self.consecutive >= self.config['consecutive_limit']:
            raise BudgetExceeded('consecutive failed fragments')
        if self.clock() - self.started >= self.config['seconds']:
            raise BudgetExceeded('repository duration exceeded')
        budget = read_json(self.budget_path, {})
        if budget.get('run_id') != self.run_id:
            budget = {'run_id': self.run_id, 'calls': 0, 'tokens': 0}
        if budget['calls'] >= self.config['calls'] or budget['tokens'] >= self.config['tokens']:
            raise BudgetExceeded('nightly call/token budget exceeded')
        budget['calls'] += 1
        atomic_json(self.budget_path, budget)

    def charge_tokens(self, result):
        budget = read_json(self.budget_path, {})
        budget['tokens'] = budget.get('tokens', 0) + sum(
            result.get(k, 0) or 0 for k in ('input_tokens', 'output_tokens'))
        atomic_json(self.budget_path, budget)


def markdown_ranges(text, cap):
    """Split at headings outside fences, then paragraphs, preserving all text."""
    sections = [0]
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
        elif fence is None and re.match(r'^#{1,6}\s', line) and offset:
            sections.append(offset)
        offset += len(line)
    sections.append(len(text))
    for start, end in zip(sections, sections[1:]):
        while end - start > cap:
            cut = text.rfind('\n\n', start + cap // 2, start + cap)
            cut = cut + 2 if cut >= 0 else start + cap
            yield start, cut
            start = cut
        if end > start:
            yield start, end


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
        ('tokens', 'GRAPHIFY_TOKEN_BUDGET', 300000),
        ('seconds', 'GRAPHIFY_REPO_SECONDS', 1800),
        ('output_tokens', 'GRAPHIFY_MAX_OUTPUT_TOKENS', 2048),
        ('slice_chars', 'GRAPHIFY_SLICE_CHARS', 6000),
    )}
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
    code = 0
    try:
        dispatch_command(sys.argv[1])
    except SystemExit as exc:
        code = exc.code or 0
    print(f'[graphify-guard] cache_hits={guard.hits} suspended={guard.suspended} '
          f'failed={guard.errors}', flush=True)
    raise SystemExit(code or (1 if guard.errors else 0))


if __name__ == '__main__':
    main()
