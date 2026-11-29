#2026 UKPGBlend - ADDON DEVELOPED BY XYLON THE PROTOGEN - OFFICIAL V 1.3.55

# UPKGBlend - minimal reader for Unity's text-serialized YAML (.mat .prefab .anim .meta ...)
# Pure python (no bpy, no PyYAML) so it can be tested outside Blender.

import re

_DOC_RE = re.compile(r'^--- !u!(\d+) &(-?\d+)')
_KV_RE = re.compile(r'^(.+?):(?: (.*))?$')
_ITEM_KV_RE = re.compile(r'^[^\s{\["\'#][^{}\[\]]*?:(?: |$)')
_INT_RE = re.compile(r'^[-+]?\d+$')
_FLOAT_RE = re.compile(r'^[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?$')
_UESC_RE = re.compile(r'\\u([0-9a-fA-F]{4})')
_SPECIAL_FLOATS = {
    'infinity': float('inf'), '+infinity': float('inf'), '-infinity': float('-inf'),
    '.inf': float('inf'), '-.inf': float('-inf'), 'nan': float('nan'), '.nan': float('nan'),
}


class Doc:
    __slots__ = ("class_id", "file_id", "type", "body")

    def __init__(self, class_id, file_id, type_, body):
        self.class_id = class_id
        self.file_id = file_id
        self.type = type_
        self.body = body

    def __repr__(self):
        return "<Doc %s &%s %s>" % (self.class_id, self.file_id, self.type)


def _scalar(s, key=None):
    s = s.strip()
    if s == '':
        return None
    if s[0] in '"\'':
        q = s[0]
        inner = s[1:-1] if len(s) >= 2 and s.endswith(q) else s[1:]
        if q == '"':
            inner = _UESC_RE.sub(lambda m: chr(int(m.group(1), 16)), inner)
            inner = inner.replace('\\"', '"').replace('\\\\', '\\')
        else:
            inner = inner.replace("''", "'")
        return inner
    if key == 'guid':
        return s
    if _INT_RE.match(s):
        return int(s)
    if _FLOAT_RE.match(s):
        return float(s)
    low = s.lower()
    if low in _SPECIAL_FLOATS:
        return _SPECIAL_FLOATS[low]
    return s


def _skip_ws(s, i):
    while i < len(s) and s[i] in ' \t':
        i += 1
    return i


def _flow_scalar(s, i, key=None):
    n = len(s)
    if i < n and s[i] in '"\'':
        q = s[i]
        j = i + 1
        while j < n and not (s[j] == q and s[j - 1] != '\\'):
            j += 1
        return _scalar(s[i:j + 1], key), j + 1
    j = i
    while j < n and s[j] not in ',}]':
        j += 1
    return _scalar(s[i:j], key), j


def _flow(s, i=0):
    i = _skip_ws(s, i)
    if s[i] == '{':
        i += 1
        d = {}
        while True:
            i = _skip_ws(s, i)
            if s[i] == '}':
                return d, i + 1
            j = s.index(':', i)
            key = s[i:j].strip()
            i = _skip_ws(s, j + 1)
            if s[i] in '{[':
                val, i = _flow(s, i)
            else:
                val, i = _flow_scalar(s, i, key)
            d[key] = val
            i = _skip_ws(s, i)
            if s[i] == ',':
                i += 1
    if s[i] == '[':
        i += 1
        out = []
        while True:
            i = _skip_ws(s, i)
            if s[i] == ']':
                return out, i + 1
            if s[i] in '{[':
                val, i = _flow(s, i)
            else:
                val, i = _flow_scalar(s, i)
            out.append(val)
            i = _skip_ws(s, i)
            if s[i] == ',':
                i += 1
    return _flow_scalar(s, i)


def _value(text, key=None):
    text = text.strip()
    if text[:1] in ('{', '['):
        try:
            return _flow(text)[0]
        except (ValueError, IndexError):
            return None
    return _scalar(text, key)


def _prep(lines):
    out = []
    for ln in lines:
        s = ln.rstrip()
        if not s.strip() or s.lstrip().startswith('#'):
            continue
        ind = len(s) - len(s.lstrip(' '))
        out.append((ind, s[ind:]))
    return out


def _is_item(c):
    return c == '-' or c.startswith('- ')


class _Parser:
    def __init__(self, lines):
        self.lines = lines
        self.i = 0

    def _absorb(self, text, ind):
        while self.i < len(self.lines) and self.lines[self.i][0] > ind:
            text += ' ' + self.lines[self.i][1]
            self.i += 1
        return text

    def node(self):
        if self.i >= len(self.lines):
            return None
        ind, c = self.lines[self.i]
        return self.seq(ind) if _is_item(c) else self.map(ind)

    def map(self, ind):
        d = {}
        n = len(self.lines)
        while self.i < n:
            li, c = self.lines[self.i]
            if li != ind or _is_item(c):
                break
            m = _KV_RE.match(c)
            self.i += 1
            if not m:
                continue
            key, rest = m.group(1).strip(), (m.group(2) or '').strip()
            if rest == '':
                if self.i < n:
                    ni, nc = self.lines[self.i]
                    if ni > ind:
                        d[key] = self.node()
                    elif ni == ind and _is_item(nc):
                        d[key] = self.seq(ind)
                    else:
                        d[key] = None
                else:
                    d[key] = None
            else:
                d[key] = _value(self._absorb(rest, ind), key)
        return d

    def seq(self, ind):
        out = []
        n = len(self.lines)
        while self.i < n:
            li, c = self.lines[self.i]
            if li != ind or not _is_item(c):
                break
            rest = c[1:]
            stripped = rest.lstrip(' ')
            if stripped == '':
                self.i += 1
                if self.i < n and self.lines[self.i][0] > ind:
                    out.append(self.node())
                else:
                    out.append(None)
                continue
            if stripped[0] not in '{["\'' and _ITEM_KV_RE.match(stripped):
                offset = ind + 1 + (len(rest) - len(stripped))
                self.lines[self.i] = (offset, stripped)
                out.append(self.map(offset))
            else:
                self.i += 1
                out.append(_value(self._absorb(stripped, ind)))
        return out


def parse_lines(lines):
    p = _Parser(_prep(lines))
    return p.node()


def parse_plain(text):
    """Parse a plain YAML file such as a .meta file. Returns a dict (or {})."""
    try:
        r = parse_lines(text.splitlines())
    except Exception:
        return {}
    return r if isinstance(r, dict) else {}


def parse_unity(text):
    """Parse a multi-document Unity YAML file into a list of Doc objects."""
    docs = []
    cur = None
    for line in text.splitlines():
        m = _DOC_RE.match(line)
        if m:
            cur = (int(m.group(1)), m.group(2), [])
            docs.append(cur)
        elif cur is not None:
            cur[2].append(line)
    out = []
    for class_id, file_id, lines in docs:
        try:
            top = parse_lines(lines)
        except Exception:
            top = None
        type_, body = None, {}
        if isinstance(top, dict) and top:
            type_ = next(iter(top))
            body = top[type_] if isinstance(top[type_], dict) else {}
        out.append(Doc(class_id, file_id, type_, body))
    return out
