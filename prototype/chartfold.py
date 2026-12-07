#!/usr/bin/env python3
"""chartfold — fewer pages: a chart that plays the same music twice
prints it once.

A demo-made chart reads straight down: every chorus written out, the
out head written again after the solos. The books don't do that. Two
choruses that differ only in their last bars are one chorus with a
repeat and two endings; an out head that is the head again is a D.S.
al Coda. This module finds those places in a built chart and writes
them back into the .chart text, so the pages, the braille, the listen
and the read-alouds all walk the same road map.

Nothing is guessed. Two bars count as the same only when EVERY part
prints the same bar: the same notes, kicks, slashes, chord symbols and
words (a rehearsal letter and a section's label excepted, those are
the fold's own). After writing the fold, the folded chart is built and
walked, repeats and D.S. included, and every part must play exactly
the bars it played before, in the same order; if not, nothing is
written.

    chart song.chart fold           # says what it would fold
    chart song.chart fold --write   # writes it (the old chart is kept)
"""
import os
import re
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

MIN_BODY = 4          # bars two choruses must share before a repeat pays
MAX_ENDING = 8        # an ending longer than this is a different chorus
MIN_DS = 8            # bars a D.S. must save before it beats writing out
AL_FINE = False       # see plan(): the listen doesn't end at a Fine yet
_PLAIN_HEADER = ('label',)


class FoldError(Exception):
    pass


# ------------------------------------------------------------ the text

def split_top(text):
    """Commas outside quotes and parentheses."""
    out, depth, q, cur = [], 0, False, ''
    for ch in text:
        if ch == '"':
            q = not q
        elif not q and ch == '(':
            depth += 1
        elif not q and ch == ')':
            depth -= 1
        if ch == ',' and not q and depth == 0:
            out.append(cur.strip())
            cur = ''
            continue
        cur += ch
    if cur.strip():
        out.append(cur.strip())
    return out


def chord_bars(text):
    """'Bb7, Dmaj9 x2' -> ['Bb7', 'Dmaj9', 'Dmaj9']: one item a bar."""
    bars = []
    for item in split_top(text):
        if '(' in item:
            raise FoldError("a parenthesized chord group")
        m = re.fullmatch(r'(.+?)\s+x(\d+)', item)
        if m:
            bars += [m.group(1)] * int(m.group(2))
        else:
            bars.append(item)
    return bars


def join_bars(bars):
    """The other way, with runs said 'x2' the way the writer would."""
    out, i = [], 0
    while i < len(bars):
        j = i
        while j + 1 < len(bars) and bars[j + 1] == bars[i]:
            j += 1
        n = j - i + 1
        out.append(bars[i] if n == 1 else f"{bars[i]} x{n}")
        i = j + 1
    return ", ".join(out)


def pieces_of(instr):
    """A directive line's pieces, the way the compiler reads them: commas
    outside quotes, a hits beat list kept with its hits."""
    raw = [p.strip() for p in re.split(r',(?=(?:[^"]*"[^"]*")*[^"]*$)',
                                       instr)]
    out = []
    for p in raw:
        if out and out[-1].startswith('hits') and re.fullmatch(
                r'(?:[\d.+]+|and-of-\d+)(?: push(?:ed)?| stop| break'
                r'| cut)?', p):
            out[-1] += ', ' + p
        else:
            out.append(p)
    return [p for p in out if p]


def piece_bars(p):
    """(first bar, last bar) a piece writes on, None for the whole
    section; FoldError for a piece naming bars in a way not read here."""
    m = re.fullmatch(r'hits bar (\d+) on .+', p)
    if m:
        return int(m.group(1)), int(m.group(1))
    m = re.fullmatch(r'from demo bars (\d+)(?:-(\d+))? at bar (\d+)', p)
    if m:
        lo, hi = int(m.group(1)), int(m.group(2) or m.group(1))
        at = int(m.group(3))
        return at, at + hi - lo
    m = re.fullmatch(r'text "[^"]*" at bar (\d+)', p)
    if m:
        return int(m.group(1)), int(m.group(1))
    if re.search(r'\bbars? \d', p):
        raise FoldError(f"'{p}' names bars")
    return None


def move_piece(p, keep, shift):
    """The piece moved by `shift` bars, keeping only its bars in
    `keep` (lo, hi), or None when none of it is left."""
    span = piece_bars(p)
    lo_k, hi_k = keep
    if span is None:
        return p
    a, b = span
    if b < lo_k or a > hi_k:
        return None
    m = re.fullmatch(r'from demo bars (\d+)(?:-(\d+))? at bar (\d+)', p)
    if m:
        d_lo, d_hi = int(m.group(1)), int(m.group(2) or m.group(1))
        at = int(m.group(3))
        cut_lo = max(0, lo_k - at)
        cut_hi = max(0, (at + d_hi - d_lo) - hi_k)
        d_lo, d_hi = d_lo + cut_lo, d_hi - cut_hi
        at = at + cut_lo + shift
        rng = f"{d_lo}-{d_hi}" if d_hi != d_lo else f"{d_lo}"
        return f"from demo bars {rng} at bar {at}"
    m = re.fullmatch(r'hits bar (\d+) (on .+)', p)
    if m:
        return f"hits bar {int(m.group(1)) + shift} {m.group(2)}"
    m = re.fullmatch(r'(text "[^"]*" at bar )(\d+)', p)
    return f"{m.group(1)}{int(m.group(2)) + shift}"


class Section:
    def __init__(self, header, lines):
        self.header = header
        m = re.match(r'section ([\w .-]+?)((?:,.*)?)$', header)
        self.name = m.group(1).strip()
        tail = m.group(2)
        lab = re.search(r',\s*label "([^"]*)"', tail)
        self.label = lab.group(1) if lab else None
        if lab:
            tail = tail[:lab.start()] + tail[lab.end():]
        bits = [b.strip() for b in tail.split(',') if b.strip()]
        self.bars = None
        self.extra = []
        for b in bits:
            mm = re.fullmatch(r'(\d+) bars?', b)
            if mm:
                self.bars = int(mm.group(1))
            else:
                self.extra.append(b)
        self.plain = not self.extra
        self.chords = None
        self.parts = []          # (target, [pieces])
        self.events = []         # (bar, text after the colon)
        self.other = []          # lines kept as they are
        self.indent = '  '
        for ln in lines:
            s = ln.strip()
            if not s:
                continue
            self.indent = ln[:len(ln) - len(ln.lstrip())] or '  '
            m = re.match(r'chords:\s*(.+)$', s)
            if m:
                self.chords = m.group(1)
                continue
            m = re.match(r'at bar (\d+):\s*(.+)$', s)
            if m:
                self.events.append((int(m.group(1)), m.group(2)))
                continue
            self.other.append(s)

    def read_parts(self, targets):
        """Directive lines to parts; any line not a part's directive
        (a feel, an ending, a build) leaves the section unfoldable."""
        keep = []
        for s in self.other:
            m = re.match(r'([\w ]+?):\s*(.+)$', s)
            if m and m.group(1) in targets:
                self.parts.append((m.group(1), pieces_of(m.group(2))))
            else:
                keep.append(s)
                if not s.startswith('ending:'):
                    self.plain = False
        self.other = keep
        # the page prints every ending: bars as printed, for lining the
        # build's bars up with the sections (a 12-bar section with a
        # 2-bar and a 2-bar ending prints 14)
        ends = [int(m.group(1)) for m in
                (re.match(r'ending [\d ,&and-]+,\s*(\d+) bars?:', o)
                 for o in self.other) if m]
        self.printed = (self.bars or 0) + sum(ends[1:])

    def text(self):
        head = f"section {self.name}, {self.bars} bars"
        for b in self.extra:
            head += f", {b}"
        if self.label:
            head += f', label "{self.label}"'
        out = [head]
        ind = self.indent
        if getattr(self, 'endings', None):
            out.append(f"{ind}chords: {join_bars(self.body)}")
            for k, e in enumerate(self.endings, 1):
                out.append(f"{ind}ending {k}, {len(e)} bars: chords: "
                           f"{join_bars(e)}")
        elif self.chords is not None:
            out.append(f"{ind}chords: {self.chords}")
        for t, ps in self.parts:
            if ps:
                out.append(f"{ind}{t}: {', '.join(ps)}")
        for s in self.other:
            out.append(f"{ind}{s}")
        for bar, ev in sorted(self.events, key=lambda e: e[0]):
            out.append(f"{ind}at bar {bar}: {ev}")
        return out


def read_text(text, targets):
    """(lines before the first section, [Section], lines after)."""
    lines = text.split('\n')
    pre, secs, cur, tail = [], [], None, []
    for ln in lines:
        if ln.startswith('section '):
            cur = [ln, []]
            secs.append(cur)
            continue
        if cur is not None and (ln[:1] in (' ', '\t') or not ln.strip()):
            cur[1].append(ln)
            continue
        if cur is not None and ln.strip():
            # a top-level line after the sections: kept after them
            tail.append(ln)
            cur = None
            continue
        (tail if secs else pre).append(ln)
    out = []
    for h, ls in secs:
        s = Section(h, ls)
        s.read_parts(targets)
        out.append(s)
    return pre, out, tail


# ------------------------------------------------------------ the bars

def _norm(m, first):
    """A printed bar as the comparison sees it: no layout, no bar
    number, no sound-only directions; a section's first bar without its
    rehearsal letter and its words (a label), which the fold rewrites."""
    m = re.sub(r'<print\b[^>]*/>|<print\b.*?</print>', '', m, flags=re.S)
    m = re.sub(r'<direction>\s*<sound [^>]*/>\s*</direction>', '', m)
    m = re.sub(r'<barline location="right">.*?</barline>', '', m,
               flags=re.S)
    m = re.sub(r'<barline location="left">.*?</barline>', '', m,
               flags=re.S)
    m = re.sub(r'<attributes>.*?</attributes>', '', m, flags=re.S)
    if first:
        m = re.sub(r'<direction placement="above"><direction-type>'
                   r'<(?:rehearsal|words)>[^<]*</(?:rehearsal|words)>'
                   r'</direction-type></direction>', '', m)
    return re.sub(r'\s+', ' ', m).strip()


def part_bars(xml):
    """Every printed bar of a part: (number, body, fifths, time) with the
    key and meter in force carried along."""
    out = []
    fifths, time = None, None
    for num, body in re.findall(r'<measure [^>]*?number="([^"]+)"[^>]*>'
                                r'(.*?)</measure>', xml, re.S):
        f = re.search(r'<fifths>(-?\d+)</fifths>', body)
        if f:
            fifths = int(f.group(1))
        t = re.search(r'<beats>(\d+)</beats>\s*<beat-type>(\d+)', body)
        if t:
            time = (int(t.group(1)), int(t.group(2)))
        out.append((num, body, fifths, time))
    return out


def built_parts(build_dir):
    import glob
    parts = {}
    for f in sorted(glob.glob(os.path.join(build_dir, '*.musicxml'))):
        b = os.path.basename(f)
        if b.endswith(('score.musicxml', 'for listening.musicxml')):
            continue
        parts[b] = open(f, encoding='utf-8').read()
    return parts


def build(chart_path, outdir):
    """Pages-free build to outdir: the part documents are all the fold
    reads. Quiet; a failure is the chart's own sentence."""
    import io
    import contextlib
    import chartc
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        try:
            chartc.compile_chart(chart_path, outdir)
        except SystemExit as e:
            raise FoldError(f"the chart doesn't build: {e}") from None
    return built_parts(outdir)


# ------------------------------------------------------------ the plan

def bar_table(parts, secs):
    """sig[s][i]: the bar i (0-based) of section s, every part at once;
    None when the build's bars don't line up with the sections."""
    names = sorted(parts)
    per = {n: [b for b in part_bars(parts[n]) if b[0] != '0']
           for n in names}
    total = sum(s.printed for s in secs)
    if any(len(v) != total for v in per.values()):
        return None
    sig, at = [], 0
    for s in secs:
        rows = []
        for i in range(s.printed):
            rows.append(tuple(
                (_norm(per[n][at + i][1], i == 0), per[n][at + i][2],
                 per[n][at + i][3]) for n in names))
        sig.append(rows)
        at += s.printed
    return sig


def _labels_join(a, b):
    if a and b and a != b:
        return f"{a} 1x, {b[:1].lower() + b[1:]} 2x"
    return a or b


def plan(secs, sig):
    """[('repeat', i, k)] for section i folding into i+1 with a k-bar
    body, and at most one ('ds', i, j, L): section j's first L bars are
    section i's, taken by a D.S. al Coda."""
    folds, used = [], set()
    i = 0
    while i + 1 < len(secs):
        x, y = secs[i], secs[i + 1]
        if not (x.plain and y.plain and not x.other and not y.other):
            i += 1
            continue
        k = 0
        n = min(x.bars, y.bars)
        while k < n and sig[i][k] == sig[i + 1][k]:
            k += 1
        ex, ey = x.bars - k, y.bars - k
        whole = k == x.bars == y.bars
        if k >= MIN_BODY and (whole or (0 < ex <= MAX_ENDING
                                        and 0 < ey <= MAX_ENDING)):
            folds.append(('repeat', i, k))
            used |= {i, i + 1}
            i += 2
            continue
        i += 1
    best = None
    for i in range(len(secs)):
        if i in used or not secs[i].plain:
            continue
        for j in range(i + 1, len(secs)):
            if j in used or not secs[j].plain:
                continue
            # the run: section by section, as long as each pair plays
            # the same bars all the way through, then into the last pair
            # as far as it agrees (an out head of A and B is one D.S.)
            pairs, ii, jj = [], i, j
            while (ii < j and jj < len(secs) and ii not in used
                   and jj not in used and secs[ii].plain
                   and secs[jj].plain):
                L = 0
                while (L < min(secs[ii].bars, secs[jj].bars)
                       and sig[ii][L] == sig[jj][L]):
                    L += 1
                if L == 0 or (pairs and L < MIN_BODY):
                    # a run carried on into the next section only for a
                    # bar or two is a To Coda nobody would write
                    break
                pairs.append((ii, jj, L))
                if not (L == secs[ii].bars == secs[jj].bars):
                    break
                ii, jj = ii + 1, jj + 1
            total = sum(p_[2] for p_ in pairs)
            if total < MIN_DS:
                continue
            ie, je, Le = pairs[-1]
            gone = {f[1] + 1 for f in folds if f[0] == 'repeat'}
            rest_after = Le < secs[je].bars or any(
                q not in gone for q in range(je + 1, len(secs)))
            if rest_after:
                mode = 'coda'
            else:
                # the chart ends on music already played: D.S. al Fine,
                # unless a section dropped carries words only it can
                # (the band's ending). Held back for now: the listen
                # plays the band's ending after the last printed bar,
                # not at the Fine, so the folded chart would end
                # differently by ear (2026-12-07, Night Story)
                if not AL_FINE or any(secs[q].other
                                      for _a, q, _l in pairs):
                    continue
                mode = 'fine'
            if best is None or total > best[4]:
                best = ('ds', i, j, pairs, total, mode)
    if best:
        folds.append(best)
    return folds


def _events_ok(x, y, k):
    """y's events in the shared bars must be x's own (a key change, a
    text) — a word on y's first bar that x lacks would be lost."""
    xs = {(b, e) for b, e in x.events if b <= k}
    return all((b, e) in xs for b, e in y.events if b <= k)


def apply(secs, folds, labels_of):
    """The folds written into the sections; returns the new list and
    the sentences that say what changed."""
    said = []
    drop = set()
    ds = next((f for f in folds if f[0] == 'ds'), None)
    repeats = [f for f in folds if f[0] == 'repeat']
    for _kind, i, k in repeats:
        x, y = secs[i], secs[i + 1]
        if not _events_ok(x, y, k):
            raise FoldError(f"{y.name} has a word in its first bars "
                            f"that {x.name} doesn't")
        xb, yb = chord_bars(x.chords), chord_bars(y.chords)
        if len(xb) != x.bars or len(yb) != y.bars:
            raise FoldError(f"{x.name}'s chords don't count its bars")
        ex = x.bars - k
        whole = ex == 0
        x.label = _labels_join(x.label, y.label)
        if whole:
            x.extra = ['repeat 2x']
        else:
            x.extra = ['repeat 2x']
            x.body, x.endings = xb[:k], [xb[k:], yb[k:]]
            # y's own bars after the body land in ending 2
            shift = ex
            yparts = dict(y.parts)
            new_parts = []
            for t, ps in x.parts:
                wide_x = [p for p in ps if piece_bars(p) is None]
                wide_y = [p for p in yparts.get(t, []) if
                          piece_bars(p) is None]
                if set(wide_x) != set(wide_y) and not _wide_same(
                        wide_x, wide_y):
                    raise FoldError(f"{t} reads {', '.join(wide_x)} in "
                                    f"{x.name} but {', '.join(wide_y)} "
                                    f"in {y.name}")
                moved = [q for q in (move_piece(p, (k + 1, y.bars), shift)
                                     for p in yparts.get(t, [])
                                     if piece_bars(p) is not None)
                         if q]
                new_parts.append((t, ps + moved))
            missing = set(yparts) - {t for t, _ in x.parts}
            if missing:
                raise FoldError(f"{y.name} names {', '.join(missing)}, "
                                f"{x.name} doesn't")
            x.parts = new_parts
            x.events = x.events + [(b + shift, e) for b, e in y.events
                                   if b > k]
            x.bars = k + ex
        drop.add(i + 1)
        said.append(
            f"{x.name} and "
            + (f"the {y.name} after it" if y.name == x.name else y.name)
            + f" were the same for {_bars(k)}: now "
            + (f"{x.name}, played twice" if whole else
               f"{x.name} with a repeat, ending 1 its own last "
               f"{_bars(ex)} and ending 2 {y.name}'s last "
               f"{_bars(y.bars - k)}")
            + f" ({_bars(y.bars if whole else k)} fewer)")
    if ds:
        _kind, i, j, pairs, total, mode = ds
        si = secs[i]
        # the jump leaves from the last bar before the run, after any fold
        before = j - 1
        while before in drop:
            before -= 1
        if before < 0:
            raise FoldError("the D.S. has nowhere to leave from")
        jumper = secs[before]
        last = (len(jumper.body) + sum(len(e) for e in jumper.endings)
                if getattr(jumper, 'endings', None) else jumper.bars)
        ie, je, Le = pairs[-1]
        se, sj = secs[ie], secs[je]
        jumper.events.append((last, f'd.s. al {mode}'))
        si.events.append((1, 'segno'))
        se.events.append((Le, 'to coda' if mode == 'coda' else 'fine'))
        for _a, q, _l in pairs[:-1]:
            drop.add(q)
        if Le == sj.bars:
            drop.add(je)
            if mode == 'coda':
                nxt = je + 1
                while nxt in drop:
                    nxt += 1
                secs[nxt].events.append((1, 'coda'))
        else:
            sb = chord_bars(sj.chords)
            sj.chords = join_bars(sb[Le:])
            sj.parts = [(t, [q for q in (move_piece(p, (Le + 1, sj.bars),
                                                    -Le) for p in ps) if q])
                        for t, ps in sj.parts]
            sj.events = [(b - Le, e) for b, e in sj.events if b > Le]
            sj.bars -= Le
            sj.events.append((1, 'coda'))
        names = [secs[q].name for _a, q, _l in pairs]
        firsts = [secs[q].name for q, _b, _l in pairs]
        said.append(
            f"{' and '.join(names)} played {' and '.join(firsts)} again"
            + ("" if Le == secs[je].bars else
               f" ({secs[je].name} for its first {_bars(Le)})")
            + f": now a D.S. al {mode.capitalize()} at the end of "
            f"{jumper.name}, the sign at {si.name}, "
            + (f"To Coda at {se.name} bar {Le}" if mode == 'coda'
               else f"Fine at the end of {se.name}"
               + ("" if Le == se.bars else f" bar {Le}"))
            + f" ({_bars(total)} fewer)")
    return [s for n, s in enumerate(secs) if n not in drop], said


def _bars(n):
    return f"{n} bar" if n == 1 else f"{n} bars"


def _wide_same(a, b):
    """Whole-section words that print the same slashes: a soloist's
    'solo' over the changes is the band's 'groove' with a word, and the
    label carries the word."""
    canon = lambda ps: sorted('groove' if p in ('solo', 'groove') else p
                              for p in ps)
    return canon(a) == canon(b)


# ------------------------------------------------------------ the proof

def walk(parts):
    """Every part's bars in the order a player plays them, repeats and
    D.S. included, as the comparison sees them."""
    import chartaudio
    out = {}
    for name, xml in parts.items():
        xml = re.sub(r'\s+/>', '/>', xml)
        body = re.search(r'<part id="[^"]+">(.*?)</part>', xml, re.S)
        ms = chartaudio._measures(body.group(1))
        seq = chartaudio.expand_roadmap(ms)
        bars, held = [], None
        for _n, m in seq:
            m = _proof_norm(m)
            # a chord restated where a bar is reached by a jump (an
            # ending, a coda) is the engraver being kind: the chord in
            # force is the same, so the music is
            hs = re.findall(r'<harmony>.*?</harmony>', m)
            if hs and '<offset>' not in hs[0] and hs[0] == held:
                m = re.sub(r'\s+', ' ', m.replace(hs[0], '', 1)).strip()
            if hs:
                held = hs[-1] if '<offset>' not in hs[-1] else \
                    re.sub(r'\s*<offset>.*?</offset>', '', hs[-1])
            bars.append(m)
        out[name] = bars
    return out


def _proof_norm(m):
    m = re.sub(r'<(?:segno|coda)\b[^>]*/>', '', m)
    m = re.sub(r'<direction[^>]*>\s*<direction-type>\s*</direction-type>'
               r'(?:\s*<sound [^>]*/>)?\s*</direction>', '', m)
    m = re.sub(r'<sound [^>]*(?:segno|coda|tocoda|dalsegno|dacapo|fine)'
               r'=[^>]*/>', '', m)
    m = re.sub(r'<direction[^>]*>(?:(?!</direction>).)*?(?:<segno|<coda|'
               r'D\.S\.|D\.C\.|To Coda|Coda|>Fine<)'
               r'(?:(?!</direction>).)*</direction>', '', m, flags=re.S)
    m = re.sub(r'<ending\b[^>]*/>', '', m)
    m = re.sub(r'<repeat\b[^>]*/>', '', m)
    m = re.sub(r'<direction placement="above"><direction-type>'
               r'<(?:rehearsal|words)>[^<]*</(?:rehearsal|words)>'
               r'</direction-type></direction>', '', m)
    m = re.sub(r'<direction>\s*<sound [^>]*/>\s*</direction>', '', m)
    m = re.sub(r'<print\b[^>]*/>|<print\b.*?</print>', '', m, flags=re.S)
    m = re.sub(r'<barline\b.*?</barline>', '', m, flags=re.S)
    m = re.sub(r'<attributes>.*?</attributes>', '', m, flags=re.S)
    return re.sub(r'\s+', ' ', m).strip()


def same_walk(before, after):
    """None when every part walks the same bars; else a sentence."""
    for name in before:
        a, b = before[name], after.get(name)
        if b is None:
            return f"{name} is missing after the fold"
        if len(a) != len(b):
            return (f"{name} walks {len(a)} bars before and {len(b)} "
                    "after")
        for n, (x, y) in enumerate(zip(a, b), 1):
            if x != y:
                return f"{name} plays a different bar at its {n}th bar"
    return None


# ------------------------------------------------------------ the door

def fold(chart_path, write=False, say=print):
    """Find the folds, prove them, and (with write) put them in the
    chart. Returns the number of bars saved (0: nothing to fold)."""
    import chartc
    chart_path = os.path.abspath(chart_path)
    chart = chartc.parse_chart(chart_path)
    targets = {b['label'] for b in chart['band']} | set(
        chart.get('groups') or {}) | {'all', 'rhythm', 'horns', 'band'}
    text = open(chart_path, encoding='utf-8').read()
    if re.search(r'^\s*at bar \d+:\s*(?:segno|sign|coda|to coda|d\.?\s*s|'
                 r'd\.?\s*c|dal segno|da capo|fine)\b', text, re.M | re.I):
        say("This chart already has a road map (a sign, a coda or a "
            "D.S.); fold leaves road maps the writer made alone.")
        return 0
    pre, secs, tail = read_text(text, targets)
    work = tempfile.mkdtemp(prefix='copyist-fold-')
    try:
        before = build(chart_path, os.path.join(work, 'before'))
        sig = bar_table(before, secs)
        if sig is None:
            say("The built bars don't line up with the sections (a "
                "pickup or a repeat already there); nothing folded.")
            return 0
        folds = plan(secs, sig)
        if not folds:
            say("Nothing to fold: no two sections play the same bars "
                "in every part.")
            return 0
        total = sum(s.printed for s in secs)
        try:
            new_secs, said = apply(secs, folds, None)
        except FoldError as e:
            say(f"Not folded: {e}.")
            return 0
        new_text = "\n".join(pre + [ln for s in new_secs
                                    for ln in s.text() + ['']]
                             + tail).rstrip('\n') + '\n'
        new_text = _note_numbering(new_text)
        trial = os.path.join(os.path.dirname(chart_path),
                             '.copyist-fold-trial.chart')
        with open(trial, 'w', encoding='utf-8') as fh:
            fh.write(new_text)
        try:
            after = build(trial, os.path.join(work, 'after'))
        except FoldError as e:
            os.remove(trial)
            say(f"Not folded: the folded chart doesn't build ({e}).")
            return 0
        os.remove(trial)
        why = same_walk(walk(before), walk(after))
        if why:
            say(f"Not folded: {why}, so the fold would change the "
                "music. Nothing written.")
            return 0
        printed = sum(1 for b in part_bars(next(iter(after.values())))
                      if b[0] != '0')
        saved = total - printed
        for s_ in said:
            say(s_ + ".")
        say(f"Every part walks the same {len(next(iter(walk(after).values())))}"
            f" bars as before; the pages print {printed} bars, not "
            f"{total}.")
        if write:
            keep = chart_path[:-len('.chart')] + ' (before fold).chart' \
                if chart_path.endswith('.chart') else chart_path + '.bak'
            shutil.copy2(chart_path, keep)
            with open(chart_path, 'w', encoding='utf-8') as fh:
                fh.write(new_text)
            say(f"Written. The chart as it was is "
                f"{os.path.basename(keep)}, beside it.")
        else:
            say("Nothing written yet: 'chart <file> fold --write' puts "
                "it in the chart.")
        return saved
    finally:
        shutil.rmtree(work, ignore_errors=True)


def hint(chart_path, written):
    """After a build: one sentence when the pages print bars twice
    that a repeat or a D.S. would print once, else None. Reads the part
    documents the build just wrote; builds nothing."""
    import chartc
    text = open(chart_path, encoding='utf-8').read()
    if re.search(r'^\s*at bar \d+:\s*(?:segno|sign|coda|to coda|d\.?\s*s|'
                 r'd\.?\s*c|dal segno|da capo|fine)\b', text, re.M | re.I):
        return None
    chart = chartc.parse_chart(chart_path)
    targets = {b['label'] for b in chart['band']} | set(
        chart.get('groups') or {}) | {'all', 'rhythm', 'horns', 'band'}
    _pre, secs, _tail = read_text(text, targets)
    parts = {os.path.basename(w): open(w, encoding='utf-8').read()
             for w in written if w.endswith('.musicxml')
             and not w.endswith(('score.musicxml',
                                 'for listening.musicxml'))}
    if not parts:
        return None
    sig = bar_table(parts, secs)
    if sig is None:
        return None
    folds = plan(secs, sig)
    if not folds:
        return None
    n = 0
    for f in folds:
        if f[0] == 'repeat':
            i, k = f[1], f[2]
            whole = k == secs[i].bars == secs[i + 1].bars
            n += secs[i + 1].bars if whole else k
        else:
            n += f[4]
    return (f"About {n} bars print twice that a repeat or a D.S. would "
            "print once. 'chart <file> fold' says how; 'fold --write' "
            "puts it in the chart.")


def _note_numbering(text):
    """A header comment promising the DAW's bar numbers is no longer
    true once the page folds: said so in the comment, not left wrong."""
    return re.sub(r'(# .*?)Bars print as the DAW\'s minus\s*\n#\s*one '
                  r'\(the DAW\'s bar 1 is the count-in\)\.',
                  r"\1Bars print as the folded page counts them (repeats"
                  r"\n# and a D.S. took the written-out choruses).",
                  text)


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if not argv:
        print(__doc__.strip().split('\n\n')[-1])
        return 2
    path = argv[0]
    fold(path, write='--write' in argv)
    return 0


if __name__ == '__main__':
    sys.exit(main())
