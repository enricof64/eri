# SPDX-License-Identifier: MPL-2.0
"""Format extractors. They run ONLY inside the sandbox (or in tests): they parse hostile bytes.

Each one takes the bytes and the limits and returns `(text, images, stats, truncated)` or raises `Refuse(reason)`.
Nothing here executes, imports or evaluates content, and nothing returns a re-serialised structure: data files
are validated by the parser and handed on as cleaned text.
"""
from __future__ import annotations

import base64
import csv
import io
import json
import re
import warnings
from typing import Any, Dict, List, Tuple

from .policy import FORMATS, OFFICE_KINDS, Limits
from .textclean import TextError, clean_text, decode_utf8

Result = Tuple[str, List[Dict[str, Any]], Dict[str, int], bool]


class Refuse(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


# -- text ----------------------------------------------------------------------

def _text_in(data: bytes, limits: Limits) -> str:
    try:
        return decode_utf8(data)
    except TextError as e:
        raise Refuse(e.reason) from None


def _finish_text(text: str, limits: Limits, extra: Dict[str, int] = None) -> Result:
    text, removed = clean_text(text)
    truncated = len(text) > limits.max_text_chars
    stats = {"chars": len(text), "removed_chars": removed, **(extra or {})}
    return text[:limits.max_text_chars], [], stats, truncated


def extract_text(data: bytes, kind: str, limits: Limits) -> Result:
    text = _text_in(data, limits)
    if text.startswith("#!"):
        raise Refuse("script_with_shebang")
    return _finish_text(text, limits)


# -- data formats (validated, handed on as TEXT) ------------------------------

def _scan_depth(text: str, limit: int) -> int:
    """Max nesting of [ { outside JSON strings, iteratively (a parser would recurse on it)."""
    depth = best = 0
    in_str = esc = False
    for ch in text:
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch in "[{":
            depth += 1
            if depth > best:
                best = depth
                if best > limit:
                    return best
        elif ch in "]}":
            depth = max(0, depth - 1)
    return best


def _count_nodes(root: Any, limits: Limits) -> None:
    stack, n = [(root, 1)], 0
    while stack:
        node, d = stack.pop()
        n += 1
        if n > limits.max_data_nodes:
            raise Refuse("data_too_many_nodes")
        if d > limits.max_data_depth:
            raise Refuse("data_too_deep")
        if isinstance(node, dict):
            stack.extend((v, d + 1) for v in node.values())
            n += len(node)
        elif isinstance(node, (list, tuple)):
            stack.extend((v, d + 1) for v in node)


def extract_json(data: bytes, kind: str, limits: Limits) -> Result:
    text = _text_in(data, limits)
    if _scan_depth(text, limits.max_data_depth) > limits.max_data_depth:
        raise Refuse("data_too_deep")
    try:
        docs = [json.loads(ln) for ln in text.splitlines() if ln.strip()] if _is_lines(text) else [json.loads(text)]
    except (ValueError, RecursionError, MemoryError):
        raise Refuse("data_parse_error") from None
    for d in docs:
        _count_nodes(d, limits)
    return _finish_text(text, limits, {"documents": len(docs)})


def _is_lines(text: str) -> bool:
    # jsonl/ndjson, or a plain .json whose whole text is not one document
    try:
        json.loads(text)
        return False
    except (ValueError, RecursionError):
        lines = [ln for ln in text.splitlines() if ln.strip()]
        return len(lines) > 1


def extract_yaml(data: bytes, kind: str, limits: Limits) -> Result:
    import yaml  # PyYAML, MIT

    text = _text_in(data, limits)
    events = depth = 0
    try:
        for ev in yaml.parse(text, Loader=yaml.SafeLoader):
            events += 1
            if events > limits.max_data_nodes:
                raise Refuse("data_too_many_nodes")
            if isinstance(ev, yaml.AliasEvent):
                raise Refuse("yaml_alias")            # alias bombs: no references at all
            if getattr(ev, "anchor", None):
                raise Refuse("yaml_anchor")
            if getattr(ev, "tag", None):
                raise Refuse("yaml_tag")              # !!python/object, !!binary, custom tags: none allowed
            if isinstance(ev, (yaml.MappingStartEvent, yaml.SequenceStartEvent)):
                depth += 1
                if depth > limits.max_data_depth:
                    raise Refuse("data_too_deep")
            elif isinstance(ev, (yaml.MappingEndEvent, yaml.SequenceEndEvent)):
                depth -= 1
        # Validated: no tags, no aliases, bounded size. safe_load is now cheap and cannot construct objects.
        list(yaml.safe_load_all(text))
    except Refuse:
        raise
    except (yaml.YAMLError, RecursionError, MemoryError, ValueError):
        raise Refuse("data_parse_error") from None
    return _finish_text(text, limits, {"events": events})


def extract_toml(data: bytes, kind: str, limits: Limits) -> Result:
    import tomllib

    text = _text_in(data, limits)
    if _scan_depth(text, limits.max_data_depth * 2) > limits.max_data_depth:
        raise Refuse("data_too_deep")
    try:
        doc = tomllib.loads(text)
    except (tomllib.TOMLDecodeError, RecursionError, MemoryError, ValueError):
        raise Refuse("data_parse_error") from None
    _count_nodes(doc, limits)
    return _finish_text(text, limits)


def extract_csv(data: bytes, kind: str, limits: Limits) -> Result:
    text = _text_in(data, limits)
    csv.field_size_limit(64 * 1024)
    rows = 0
    try:
        sample = text[:4096]
        delim = "\t" if sample.count("\t") > sample.count(",") else ","
        for row in csv.reader(io.StringIO(text), delimiter=delim, strict=True):
            rows += 1
            if rows > limits.max_csv_rows:
                raise Refuse("data_too_many_nodes")
            if len(row) > limits.max_csv_cols:
                raise Refuse("data_too_many_nodes")
    except csv.Error:
        raise Refuse("data_parse_error") from None
    return _finish_text(text, limits, {"rows": rows})


# -- images -------------------------------------------------------------------

def extract_image(data: bytes, kind: str, limits: Limits) -> Result:
    from PIL import Image, ImageOps  # Pillow, HPND

    Image.MAX_IMAGE_PIXELS = limits.max_image_pixels
    warnings.simplefilter("error", Image.DecompressionBombWarning)
    fmt = {"png": "PNG", "jpeg": "JPEG", "webp": "WEBP", "gif": "GIF"}[kind]
    try:
        # formats=[...]: Pillow may not pick another decoder than the one the magic bytes named.
        im = Image.open(io.BytesIO(data), formats=[fmt])
        w, h = im.size                       # header only: nothing decoded yet
        if w < 1 or h < 1 or w > limits.max_image_side or h > limits.max_image_side or w * h > limits.max_image_pixels:
            raise Refuse("image_too_large")
        if kind in ("gif", "webp"):
            im.seek(0)                       # first frame only
        im.load()
        im = ImageOps.exif_transpose(im) if kind == "jpeg" else im
        has_alpha = im.mode in ("RGBA", "LA", "P") and "transparency" in im.info or im.mode in ("RGBA", "LA")
        im = im.convert("RGBA" if has_alpha else "RGB")
        im.thumbnail((limits.out_image_side, limits.out_image_side))
        # A brand new image from the pixels only: EXIF, ICC, text chunks, comments, XMP are not carried over.
        clean = Image.frombytes(im.mode, im.size, im.tobytes())
        buf = io.BytesIO()
        clean.save(buf, format="PNG", optimize=False)
    except Refuse:
        raise
    except (Image.DecompressionBombError, Image.DecompressionBombWarning):
        raise Refuse("image_too_large") from None
    except (OSError, ValueError, SyntaxError, EOFError, MemoryError, Image.UnidentifiedImageError):
        raise Refuse("image_parse_error") from None
    png = buf.getvalue()
    return "", [{"mime": "image/png", "width": clean.size[0], "height": clean.size[1],
                 "b64": base64.b64encode(png).decode("ascii")}], {"src_width": w, "src_height": h}, False


# -- pdf ----------------------------------------------------------------------

#: Names whose presence means active or embedded content (compared AFTER decoding #xx escapes).
PDF_FORBIDDEN = frozenset(("JavaScript", "JS", "Launch", "EmbeddedFile", "EmbeddedFiles", "XFA", "RichMedia",
                           "SubmitForm", "ImportData", "GoToR", "GoToE", "Encrypt", "Movie",
                           "Sound", "Rendition", "FileAttachment"))
_NAME = re.compile(rb"/([^\s/\\<>\[\](){}%]+)")
_HEX = re.compile(rb"#([0-9A-Fa-f]{2})")


def _pdf_names_raw(data: bytes) -> set:
    out = set()
    for m in _NAME.finditer(data):
        tok = _HEX.sub(lambda h: bytes([int(h.group(1), 16)]), m.group(1))
        out.add(tok.decode("latin-1"))
    return out


def extract_pdf(data: bytes, kind: str, limits: Limits) -> Result:
    import pypdf  # BSD-3, >=7 (the Configuration API is where its decompression ceilings live)

    cfg = pypdf._configuration
    cur = cfg.get_configuration()
    cap = limits.max_pdf_decompressed
    cfg.overwrite_configuration(**{k: min(getattr(cur, k), v) for k, v in {
        "maximum_declared_stream_length": cap, "zlib_maximum_output_length": cap,
        "lzw_maximum_output_length": cap, "run_length_maximum_output_length": cap,
        "array_based_stream_maximum_output_length": cap, "brotli_maximum_output_length": cap,
        "image_maximum_buffer_size": cap, "stream_decoding_work_maximum_length": 4 * cap,
        "stream_parsing_work_maximum_count": 500_000, "embedded_files_maximum_output_length": cap,
        "page_tree_maximum_entries": 10_000, "page_tree_maximum_page_entries": 50_000,
        "annotations_maximum_per_page": 5_000,
    }.items()})

    bad = _pdf_names_raw(data) & PDF_FORBIDDEN
    if bad:
        # Encrypt is reported as such; the rest as active content
        raise Refuse("pdf_encrypted" if "Encrypt" in bad else "pdf_active_content")
    try:
        reader = pypdf.PdfReader(io.BytesIO(data), strict=False)
        if reader.is_encrypted:
            raise Refuse("pdf_encrypted")
        _walk_pdf_objects(reader, limits)
        n = len(reader.pages)
        if n > limits.max_pdf_pages:
            raise Refuse("pdf_too_many_pages")
        parts: List[str] = []
        total = 0
        for page in reader.pages:
            t = page.extract_text() or ""
            parts.append(t)
            total += len(t)
            if total > limits.max_text_chars * 4:
                break
    except Refuse:
        raise
    except RecursionError:
        raise Refuse("pdf_parse_error") from None
    except Exception:  # pypdf raises a zoo of exception types on hostile input; all mean "refuse"
        raise Refuse("pdf_parse_error") from None
    return _finish_text("\n\n".join(parts), limits, {"pages": n})


def _walk_pdf_objects(reader: Any, limits: Limits) -> None:
    """Resolve every object, including those inside compressed /ObjStm streams (invisible to a byte scan), and
    look for forbidden names in dictionary keys and name values."""
    from pypdf.generic import ArrayObject, DictionaryObject, IndirectObject, NameObject, StreamObject

    nums = set(reader.xref.get(0, {}).keys()) if hasattr(reader, "xref") else set()
    nums |= set(getattr(reader, "xref_objStm", {}).keys())
    if len(nums) > limits.max_pdf_objects:
        raise Refuse("pdf_too_many_objects")
    seen = 0
    stack: List[Any] = [reader.trailer]
    stack += [IndirectObject(n, 0, reader) for n in nums]
    while stack:
        obj = stack.pop()
        if isinstance(obj, IndirectObject):
            try:
                obj = obj.get_object()
            except Exception:
                continue
        seen += 1
        if seen > limits.max_pdf_objects * 4:
            raise Refuse("pdf_too_many_objects")
        if isinstance(obj, NameObject):
            if str(obj).lstrip("/") in PDF_FORBIDDEN:
                raise Refuse("pdf_active_content")
        elif isinstance(obj, (DictionaryObject, StreamObject)):
            for k, v in obj.items():
                if str(k).lstrip("/") in PDF_FORBIDDEN:
                    raise Refuse("pdf_active_content")
                if not isinstance(v, IndirectObject):
                    stack.append(v)
        elif isinstance(obj, ArrayObject):
            stack.extend(v for v in obj if not isinstance(v, IndirectObject))


# -- dispatch -----------------------------------------------------------------

def extract(kind: str, data: bytes, limits: Limits = Limits()) -> Result:
    if kind in OFFICE_KINDS:
        if not limits.allow_office:
            raise Refuse("office_document")
        from . import office
        text, cut, stats = office.extract_office(kind, data, limits)
        out, imgs, st, trunc = _finish_text(text, limits, stats)
        return out, imgs, st, trunc or cut
    fmt = FORMATS.get(kind)
    if fmt is None:
        raise Refuse("unsupported_type")
    if fmt.family == "image":
        return extract_image(data, kind, limits)
    if fmt.family == "pdf":
        return extract_pdf(data, kind, limits)
    if kind == "json":
        return extract_json(data, kind, limits)
    if kind == "yaml":
        return extract_yaml(data, kind, limits)
    if kind == "toml":
        return extract_toml(data, kind, limits)
    if kind == "csv":
        return extract_csv(data, kind, limits)
    return extract_text(data, kind, limits)
