#!/usr/bin/env python3
"""
Lead sheets from a played chord track, shaped by the demo's markers.

Two jobs, both read from the MIDI the writer already has:

  1. CHORDS. A track of block chords (his left hand on the root, right
     hand voicing) becomes chord symbols placed where they land: on the
     beat, on the and, a push on the and of four.  Only onsets count;
     a voicing struck again unchanged prints nothing new, the way an
     engraver suppresses a repeated symbol.

  2. MARKERS. DAW markers become the chart's form.  A marker's first
     word is the section's name (rehearsal letter, number or word); the
     words after it say what that section does, in plain bandstand
     language ("A intro, hits", "B swing, repeat 2x", "solo open").  A
     marker that is only an instruction ("fermata", "d.s. al coda",
     "a tempo") is an event at its bar inside the section already
     running; on a section's first bar its words join that section.
     Words Copyist does not act on yet print as text on the page and are
     named in the findings, never dropped.

The chart this writes is ordinary chart text — explicit chords, explicit
directives — so everything it decided can be read back and changed.
"""

import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

PC_NAME = {0: "C", 1: "Db", 2: "D", 3: "Eb", 4: "E", 5: "F", 6: "Gb",
           7: "G", 8: "Ab", 9: "A", 10: "Bb", 11: "B"}
PC_SHARP = {0: "C", 1: "C#", 2: "D", 3: "D#", 4: "E", 5: "F", 6: "F#",
            7: "G", 8: "G#", 9: "A", 10: "A#", 11: "B"}

# (symbol suffix, intervals that must sound, intervals that may).  Most
# specific first: a ninth chord is named only when the ninth is there.
# Every suffix is one the chart format already accepts (CHART-FORMAT 3.3).
TEMPLATES = [
    ("13sus", {0, 5, 10, 9}, {2, 7}),
    ("9sus4", {0, 5, 10, 2}, {7}),
    ("7b9sus4", {0, 5, 10, 1}, {7}),
    ("7#9b13", {0, 4, 10, 3, 8}, {7}),
    ("7b9#9", {0, 4, 10, 1, 3}, {7}),
    ("7b9b13", {0, 4, 10, 1, 8}, {7}),
    ("7#9#11", {0, 4, 10, 3, 6}, {7}),
    ("13#11", {0, 4, 10, 9, 6}, {2, 7}),
    ("13b9", {0, 4, 10, 9, 1}, {7}),
    # with the ninth there, the raised eleventh is the name (as in
    # 13#11); the bare 7b5 below has no ninth
    ("9#11", {0, 4, 10, 2, 6}, {7}),
    ("9b13", {0, 4, 10, 2, 8}, {7}),
    ("maj13", {0, 4, 11, 9}, {2, 7}),
    ("m11b5", {0, 3, 6, 10, 5}, {2}),
    ("m9b5", {0, 3, 6, 10, 2}, set()),
    ("maj7#5", {0, 4, 8, 11}, {2}),
    # no fifth: the flat five is the fifth (C E Gb Bb is C7b5); with the
    # fifth there it's the eleventh, below
    ("7b5", {0, 4, 6, 10}, {2}),
    ("13", {0, 4, 10, 9}, {2, 7}),
    ("7#9", {0, 4, 10, 3}, {7}),
    ("7b9", {0, 4, 10, 1}, {7}),
    ("7b13", {0, 4, 10, 8}, {2}),
    ("7#11", {0, 4, 10, 6}, {7, 2}),
    ("9", {0, 4, 10, 2}, {7}),
    ("maj7#11", {0, 4, 11, 6}, {7, 2}),
    ("maj9", {0, 4, 11, 2}, {7}),
    ("m9", {0, 3, 10, 2}, {7}),
    ("m11", {0, 3, 10, 5}, {7, 2}),
    ("7sus4", {0, 5, 10}, {7, 2}),
    ("m7b5", {0, 3, 6, 10}, set()),
    ("dim7", {0, 3, 6, 9}, set()),
    ("7", {0, 4, 10}, {7}),
    ("maj7", {0, 4, 11}, {7}),
    ("m7", {0, 3, 10}, {7}),
    ("mmaj7", {0, 3, 11}, {7}),
    ("69", {0, 4, 9, 2}, {7}),
    # A C# D# F#: the lydian sixth, not D#m7b5 over A (2026-12-02)
    ("6#11", {0, 4, 9, 6}, {7, 2}),
    ("6", {0, 4, 9}, {7}),
    ("m6", {0, 3, 9}, {7}),
    ("add9", {0, 4, 2}, {7}),
    ("madd9", {0, 3, 2}, {7}),
    ("dim", {0, 3, 6}, set()),
    ("aug", {0, 4, 8}, set()),
    ("sus4", {0, 5, 7}, set()),
    ("sus2", {0, 2, 7}, set()),
    ("", {0, 4}, {7}),
    ("m", {0, 3}, {7}),
    ("5", {0, 7}, set()),
]

# Near misses a pianist plays every night, read on the bass only: a
# flat nine with the seventh left out still reads seven-flat-nine; a
# ninth chord with no third (C G Bb D) is C9, not Bb69/C.
NEAR = [("7b9", {0, 4, 1}, {7}), ("7#9", {0, 4, 3}, {7, 10}),
        ("9", {0, 10, 2}, {7}), ("maj9", {0, 11, 2}, {7}),
        ("maj7", {0, 11, 7}, set()), ("7", {0, 10, 7}, set()),
        # the tritone sub's voicing with its third left out: root, b7,
        # 9, #11, 13 is a 13#11, not a maj7#5 over the root, 2026-12-02
        ("13#11", {0, 10, 6, 9}, {2, 7}),
        # the half-diminished ii with its third left out (E Bb D A):
        # the ii of a ii-V, not Bbmaj7#11 over E
        ("m11b5", {0, 6, 10, 5}, set())]

# the bass sits on a chord tone (3rd, 5th, 6th, 7th) rather than a
# tension when two slash readings fit: C# E A B is A(add9)/C#, not
# B9sus4/C#
CHORD_TONE = {3, 4, 6, 7, 8, 9, 10, 11}

LETTER_PC = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}


def spell_over(root_name, qual, bass_pc, fallback):
    """The slash bass spelled from the chord, not the key: D's third
    is F#, never Gb, even in Db. Falls back to the key's name when
    the letter would need a double accidental."""
    root_pc = (LETTER_PC[root_name[0]]
               + {"b": -1, "#": 1}.get(root_name[1:2], 0)) % 12
    iv = (bass_pc - root_pc) % 12
    flat5 = "b5" in qual or qual.startswith("dim")
    sharp5 = "#5" in qual or qual.startswith("aug")
    steps = {0: 0, 1: 1, 2: 1, 3: 2, 4: 2, 5: 3, 6: 4 if flat5 else 3,
             7: 4, 8: 4 if sharp5 else 5, 9: 5, 10: 6, 11: 6}[iv]
    letters = "CDEFGAB"
    letter = letters[(letters.index(root_name[0]) + steps) % 7]
    acc = (bass_pc - LETTER_PC[letter] + 6) % 12 - 6
    if acc not in (-1, 0, 1):
        return fallback
    return letter + {-1: "b", 0: "", 1: "#"}[acc]


def spelling(fifths):
    """Root names for a key: a sharp key sharps only the notes its
    signature sharps (Bb stays Bb in D major); everything else, and every
    flat key, reads from the flat side the way a horn section reads."""
    if fifths is None or fifths <= 0:
        return dict(PC_NAME)
    sharped = "FCGDAEB"[:fifths]
    names = dict(PC_NAME)
    for letter in sharped:
        pc = ({"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9,
               "B": 11}[letter] + 1) % 12
        names[pc] = PC_SHARP[pc] if letter != "E" and letter != "B" \
            else names[pc]
    return names


def name_chord(pitches, flats=True, names=None):
    """Sounding MIDI pitches -> chord symbol, or None.  The lowest note
    is the root when any shape fits on it (his left hand is the bass);
    otherwise the best fit over it, written as a slash chord."""
    if not pitches:
        return None
    pcs = {p % 12 for p in pitches}
    bass = min(pitches) % 12
    names = names or (PC_NAME if flats else PC_SHARP)
    if len(pcs) == 1:
        return None

    def fit(root, templates):
        rel = {(p - root) % 12 for p in pcs}
        for qual, req, opt in templates:
            if req <= rel and rel <= req | opt:
                return qual
        return None
    found = None
    # a plain major triad's quality is "", so test for None, not truth
    q = fit(bass, TEMPLATES)
    if q is None:
        q = fit(bass, NEAR)
    if q is not None:
        found = (q, bass)
    else:
        best = None
        for root in sorted(pcs - {bass}):
            q = fit(root, TEMPLATES)
            if q is None:
                continue
            req = next(r for qq, r, _ in TEMPLATES if qq == q)
            # a chord tone in the bass first, then the richer reading;
            # on a tie a seventh chord beats a sixth (E G A C over E is
            # Am7/E, not C6/E)
            cand = ((bass - root) % 12 in CHORD_TONE, len(req),
                    q not in ("6", "m6", "69", "6#11"), q, root)
            if best is None or cand[:3] > best[:3]:
                best = cand
        if best:
            found = (best[3], best[4])
    if found is None:
        # a rootless voicing (the left hand's 3-7-9, the bass player
        # has the root): read only when nothing with its root in the
        # hand fits, and only with the third and seventh both there
        for qual, req in (("13", {4, 10, 9}), ("9", {4, 10, 2}),
                          ("7#9", {4, 10, 3}), ("7b9", {4, 10, 1}),
                          ("maj9", {4, 11, 2}), ("m9", {3, 10, 2}),
                          ("m11", {3, 10, 5}), ("maj7", {4, 11}),
                          ("m7", {3, 10})):
            for root in range(12):
                if root in pcs:
                    continue
                rel = {(p - root) % 12 for p in pcs}
                if req <= rel and rel <= req | {7, 2, 9}:
                    found = (qual, root, "rootless")
                    break
            if found:
                break
    if found is None:
        return None
    qual, root = found[0], found[1]
    sym = names[root] + qual
    # a rootless voicing's lowest note is a chord tone, not a bass line
    if bass != root and len(found) < 3:
        sym += "/" + spell_over(names[root], qual, bass, names[bass])
    return sym


# ------------------------------------------------------------ the grid

def grid_ticks(division, meter):
    """One step of the placement grid: half a beat in /4 and /2 (the
    and), the eighth itself in /8 (6/8 counts eighths)."""
    num, den = meter
    beat = division * 4 // den
    return beat // 2 if den <= 4 else beat


def beat_text(pos, meter):
    """0-based grid step in the bar -> '2', '2+', or None for the one."""
    num, den = meter
    if pos == 0:
        return None
    if den > 4:
        return str(pos + 1)
    beat, rem = divmod(pos, 2)
    return f"{beat + 1}" + ("+" if rem else "")


def _fifth_of(sym):
    """The fifth a symbol implies but a voicing often leaves out, as a
    pitch-class set (empty when the chord alters it)."""
    head = sym.split("/")[0]
    if len(head) < 1 or head[0] not in LETTER_PC:
        return set()
    acc = {"b": -1, "#": 1}.get(head[1:2], 0)
    qual = head[1 + (head[1:2] in ("b", "#")):]
    if "b5" in qual or "#5" in qual or qual.startswith(("dim", "aug")):
        return set()
    return {(LETTER_PC[head[0]] + acc + 7) % 12}


def _root_of(sym):
    """'Bb13#11/D' -> 'Bb'."""
    m = re.match(r"[A-G][b#]?", sym or "")
    return m.group(0) if m else None


def chord_events(notes, division, meter, barof, first=1, last=None,
                 names=None):
    """Onset clusters on one track -> {bar: [(step, symbol, pitches,
    end_tick)]}.

    Notes starting within a sixteenth of each other are one chord (a
    hand is never perfectly together); the cluster lands on the nearest
    grid step.  Bars are the demo's own numbering."""
    num, den = meter
    grid = grid_ticks(division, meter)
    bar_ticks = division * 4 * num // den
    steps = bar_ticks // grid
    ons = sorted(notes, key=lambda n: n.on)
    clusters = []
    for n in ons:
        if clusters and n.on - clusters[-1][0] <= division // 4:
            clusters[-1][1].append(n)
        else:
            clusters.append([n.on, [n]])
    out = {}
    prev_sym, prev_pcs = None, set()
    low = None            # the left hand's bass note: (pitch, off)
    for start, ns in clusters:
        heard = [n.pitch for n in ns]
        # held a good half beat on, under a cluster a fifth or more
        # above it: a step of a fourth or less is the bass line moving
        if low and low[1] >= start + division // 2 \
                and min(heard) - low[0] >= 7:
            # struck over a bass still held: named over that bass, so a
            # thirteenth's upper voices moving over its held root stay
            # that chord instead of becoming a slash chord, 2026-12-02
            heard = heard + [low[0]]
        lo_n = min(ns, key=lambda n: n.pitch)
        if lo_n.pitch <= 55 and (low is None or lo_n.pitch <= low[0]
                                 or low[1] <= start):
            low = (lo_n.pitch, lo_n.off or lo_n.on)
        q = int(round(start / grid)) * grid
        b = barof(q)
        if b < first or (last is not None and b > last):
            continue
        pos = (q - (b - 1) * bar_ticks) // grid
        pos = max(0, min(pos, steps - 1))
        pcs = {p % 12 for p in heard}
        if len(pcs) <= 2 and prev_sym and pcs <= prev_pcs:
            # a hand moving inside the chord (Bb F under Bb7b9b13, or
            # a melody note in it) is the same chord, not Bb5
            sym = prev_sym
        else:
            sym = name_chord(heard, names=names)
            if (sym and prev_sym and len(heard) > len(ns)
                    and _root_of(sym) == _root_of(prev_sym)
                    and sym.partition("/")[2] == prev_sym.partition("/")[2]):
                # the same root, still held: voices moving, one chord
                sym = prev_sym
        if sym is not None and sym != prev_sym:
            prev_sym, prev_pcs = sym, pcs | _fifth_of(sym)
        elif sym is not None:
            prev_pcs = prev_pcs | pcs
        rings = max((n.off or n.on) for n in ns)
        out.setdefault(b, []).append((pos, sym, [n.pitch for n in ns],
                                      rings))
    return out


def chord_bars(events, first, last, meter, bar_ticks, grid, song_last=None):
    """Per-bar chord text in the bars grammar ('Abm7 Bmaj7@2+ Dbadd9@4+')
    plus each bar's hits, for the bars first..last.  A chord that is the
    one already sounding prints nothing; an empty bar restates the chord
    it holds, which the printer suppresses.

    Hits: a bar's last chord still ringing at the barline, with nothing
    struck on the next bar's one, is a push ('4+ push'); a bar struck
    nowhere that the chord rings through reads 'held' (and 'held push'
    when it rings on past that bar too)."""
    bars, hits, misses = [], [], []
    held = "nc"
    ring_end = 0              # when the last struck chord lets go
    # a push may tie over a section line; only the tune's end stops it
    song_last = song_last or last
    # a chord struck before this section may still be ringing into it
    before = [e for bb, evs in events.items() if bb < first for e in evs]
    if before:
        last_b = max(bb for bb in events if bb < first)
        ring_end = max(events[last_b], key=lambda e: e[0])[3]
        # and its name: a chord pushed on the and of four is the next
        # section's first chord, never a no-chord bar (2026-12-02: every
        # section after a push had opened on 'nc')
        named = [e for bb in sorted(events) if bb < first
                 for e in sorted(events[bb], key=lambda e: e[0])
                 if e[1] is not None]
        if named:
            held = named[-1][1]
    for b in range(first, last + 1):
        evs = sorted(events.get(b, []), key=lambda e: e[0])
        carried = held
        parts, beats = [], []
        for pos, sym, pitches, end in evs:
            beats.append(beat_text(pos, meter) or "1")
            ring_end = end
            if sym is None:
                # a lone note is melody, never an unnamed chord
                if len({p % 12 for p in pitches}) > 1:
                    misses.append(b)
                continue
            if sym == held and (parts or pos != 0):
                continue
            bt = beat_text(pos, meter)
            parts.append(sym + (f"@{bt}" if bt else ""))
            held = sym
        if not parts:
            parts = [carried]
        elif "@" in parts[0]:
            # nothing struck on the one: the bar opens on the chord
            # carried over the barline, said explicitly
            parts.insert(0, carried)
        bars.append(" ".join(parts))
        bar_end = b * bar_ticks
        nxt = sorted(events.get(b + 1, []), key=lambda e: e[0])
        opens_next = bool(nxt) and nxt[0][0] == 0
        rings_over = ring_end >= bar_end + grid // 2
        if not evs:
            bar_start = (b - 1) * bar_ticks
            if ring_end > bar_start + grid // 2:
                beats = ["held"]
                if rings_over and b < song_last and not opens_next:
                    beats[0] += " push"
        elif rings_over and b < song_last and not opens_next:
            beats[-1] += " push"
        hits.append(beats)
    return bars, hits, misses


def bar_prints(notes, division, meter, barof, first, last):
    """Each bar's notes as a comparable print: (grid step, pitch) pairs,
    so two bars match only when the same notes start in the same places.
    A played take never matches itself by accident; a quantized demo
    finds its own repeats exactly."""
    grid = grid_ticks(division, meter)
    bar_ticks = division * 4 * meter[0] // meter[1]
    out = {b: [] for b in range(first, last + 1)}
    for n in notes:
        q = int(round(n.on / grid)) * grid
        b = barof(q)
        if b in out:
            out[b].append(((q - (b - 1) * bar_ticks) // grid, n.pitch))
    return {b: tuple(sorted(v)) for b, v in out.items()}


MIN_REPEAT = 8          # a repeat sign is worth printing from 8 bars up


def find_repeat(prints, lo, hi):
    """The longest stretch inside bars lo..hi that is played again later,
    read as a section with a repeat: (start, body, first ending, second
    ending, after) in demo bars, or None.

    Pass one is the body then its first ending (the bars between the
    body and its return, at most 4 and at most half the body; none for a
    plain repeat). Pass two is the body again, then the second ending:
    what follows, up to the first ending's length. Bars after that are
    the next section."""
    bars = list(range(lo, hi + 1))
    fp = [prints.get(b, ()) for b in bars]
    n = len(fp)
    run = [[0] * (n + 1) for _ in range(n + 1)]
    best = None
    for i in range(n - 1, -1, -1):
        for j in range(n - 1, i, -1):
            if fp[i] == fp[j]:
                run[i][j] = run[i + 1][j + 1] + 1
    for i in range(n):
        for j in range(i + 1, n):
            k = min(run[i][j], j - i)
            if k < MIN_REPEAT:
                continue
            if i and fp[i - 1] == fp[j - 1] and run[i][j] <= j - i:
                continue                 # not where the stretch starts
            if sum(1 for x in fp[i:i + k] if x) * 2 < k:
                continue                 # mostly empty bars: nothing played
            e1 = j - i - k
            if e1 > 4 or e1 * 2 > k:
                continue                 # a different section between
            rest = n - (j + k)
            if e1 and rest < 1:
                continue                 # no second ending to take
            e2 = min(rest, e1) if e1 else 0
            cand = (k, -i, i, j, e1, e2)
            if best is None or cand[:2] > best[:2]:
                best = cand
    if best is None:
        return None
    k, _, i, j, e1, e2 = best
    b0 = bars[i]
    first_end = (b0 + k, b0 + k + e1 - 1) if e1 else None
    second_end = (bars[j] + k, bars[j] + k + e2 - 1) if e2 else None
    after = bars[j] + k + e2
    return dict(start=b0, body=k, first=first_end, second=second_end,
                again=bars[j], after=after if after <= hi else None)


def chordiness(notes, division):
    """Share of onsets that come in clusters of three or more: block
    chords read near 1, a melody near 0."""
    if not notes:
        return 0.0
    ons = sorted(n.on for n in notes)
    groups, cur = [], [ons[0]]
    for t in ons[1:]:
        if t - cur[-1] <= division // 4:
            cur.append(t)
        else:
            groups.append(cur)
            cur = [t]
    groups.append(cur)
    big = sum(len(g) for g in groups if len(g) >= 3)
    return big / len(ons)


# ------------------------------------------------------------ markers

def read_markers(path):
    """[(tick, text)] from marker (FF 06) and cue point (FF 07) events,
    in time order (markers at one tick keep the file's order).  REAPER,
    Logic, Cubase and MuseScore all write 06."""
    import analyze
    mid = analyze.parse_midi(path)
    out = []
    for tr in mid["tracks"]:
        for e in tr:
            if e[1] == "meta" and e[2] in (0x06, 0x07):
                txt = e[3].decode("utf-8", "replace").strip()
                if txt:
                    out.append((e[0], txt))
    out.sort(key=lambda x: x[0])
    return out, mid["division"]


# section-label words: printed beside the rehearsal mark; longest first
# so "head out" is read before "head"
LABEL_WORDS = tuple(sorted((
    "intro", "verse", "pre-chorus", "pre chorus", "prechorus", "chorus",
    "hook", "bridge", "interlude", "outro", "coda", "tag", "vamp",
    "vamp out", "shout", "shout chorus", "head", "head in", "head out",
    "out head", "out chorus", "solo", "solos", "solo section",
    "breakdown", "turnaround", "ending", "refrain", "send off",
    "send-off", "drum solo", "piano solo", "outro vamp", "groove",
    "transition", "modulation", "segue", "outrow"),
    key=len, reverse=True))
_LABEL_RX = "|".join(re.escape(w) for w in LABEL_WORDS)

FEEL_RX = (r"swing|shuffle|bossa(?: nova)?|samba|latin|afro[- ]cuban|"
           r"funk|swung funk|gospel|ballad|rock|reggae|one drop|motown|"
           r"hip hop|second line|waltz|jazz waltz|straight(?: eighths)?|"
           r"half[- ]time(?: \w+)?|double[- ]time(?: \w+)?|even eighths")

# a bare name: a rehearsal letter, a letter and a number, a number
_NAME_RX = r"([a-z]\d{0,2}|\d{1,3})"


def _blank():
    return dict(name=None, label=None, header=[], feel=None, mode=None,
                events=[], unknown=[], chords=None, comp=False)


def _clean(text):
    """Words that go on the page: a double quote would end the chart's
    own quoted text, so it becomes a single one."""
    return text.replace('"', "'").replace("“", "'") \
        .replace("”", "'").strip()


TOP_RX = re.compile(r"^(?:and\s+)?(?:back\s+to|from|take\s+it\s+from|"
                    r"go\s+to)\s+the\s+top\b[\s,.:;-]*", re.I)
# "first solo", "organ solo", "2nd solos": a solo section; its words are
# its label (2026-12-02: "a, organ solo" and "back to the top, first
# solo" printed as loose words)
SOLO_RX = re.compile(r"^(?:(?:the\s+)?(?:\w+|\d+(?:st|nd|rd|th))\s+)?"
                     r"solos?(?:\s+(?:section|chorus|choruses))?$")


def parse_marker(text):
    """One marker's words -> dict(name, label, header, feel, mode,
    events, unknown, chords).  `header` are section-header options,
    `events` timed events, `unknown` words printed as text and
    reported.  Matching reads the lowercase words; what prints keeps
    the writer's own capitals."""
    raw = re.sub(r"\s+", " ", text.strip())
    m_top = TOP_RX.match(raw)
    if m_top:
        # "back to the top": the form starts again, written out (a read-
        # down chart), named after the tune's first section by
        # form_from_markers
        res = parse_marker(raw[m_top.end():]) if raw[m_top.end():] \
            else _blank()
        if res["name"] is None or res.get("solo_name"):
            res["name"] = "__TOP__"
        res["top"] = True
        return res
    low = raw.lower()
    if SOLO_RX.match(low) and not re.fullmatch(_NAME_RX, low):
        res = _blank()
        res["name"] = "Solo"
        res["solo_name"] = True
        res["label"] = raw[:1].upper() + raw[1:]
        res["mode"] = "solo"
        return res
    res = _blank()
    first_word = low.split(" ", 1)[0].strip(":,.-")
    labelish = re.match(r"(?:" + _LABEL_RX + r")\b", low)
    # a marker that is only an instruction ("a tempo", "x4", "fermata")
    # is not a section — unless it is a bare name ("f", "a") or starts
    # with a section word ("Solo")
    if not labelish and (not re.fullmatch(_NAME_RX, low)
                         or re.fullmatch(r"x\d+", low)):
        probe = _blank()
        for p, praw in _pieces(low, raw):
            _apply(p, praw, probe)
        if not probe["unknown"]:
            return probe
    m = re.match(r"^(?:section\s+|letter\s+|rehearsal\s+)?" + _NAME_RX +
                 r"(?=$|[\s:.,\-(])[\s:.,\-]*(.*)$", low)
    if m and not labelish:
        res["name"] = m.group(1).upper()
        start = len(low) - len(m.group(2))
    else:
        m = re.match(r"^((?:" + _LABEL_RX + r")(?: \d+)?)"
                     r"(?=$|[\s:.,\-(])[\s:.,\-]*(.*)$", low)
        if not m:
            if _title_like(raw):
                # 2026-12-02: song titles in a medley's markers mark
                # where each song starts. A capitalized marker
                # of a few plain words is a title, and a title starts a
                # section boxed with its own name, the way a medley book
                # prints them
                res["name"] = re.sub(r"[^\w .-]", "", raw).strip()
                return res
            res["unknown"].append(_clean(raw))
            return res
        word = raw[:len(m.group(1))]
        if m.group(1) == "outrow":
            word = "Outro"           # said the way it sounds, printed right
        res["name"] = re.sub(r"[^\w .-]", "", word.title()).strip()
        res["label"] = word
        start = len(low) - len(m.group(2))
        if m.group(1).split(" ")[0] in ("solo", "solos") or \
                m.group(1).endswith("solo"):
            res["mode"] = "solo"
        if m.group(1) == "coda":
            res["events"].append("coda")
    rest_low, rest_raw = low[start:], raw[start:]
    # "A (intro)" — parentheses are only grouping
    rest_low = rest_low.replace("(", " ").replace(")", " ")
    rest_raw = rest_raw.replace("(", " ").replace(")", " ")
    for p, praw in _pieces(rest_low, rest_raw):
        _apply(p, praw, res)
    return res


def _title_like(raw):
    """A song or section title: one to six words, the first capitalized,
    nothing in it but letters, apostrophes and spaces ("Morning Song",
    "Walk With Me"). Instructions are lowercase words or carry
    numbers, so they stay instructions."""
    words = raw.split()
    return (0 < len(words) <= 6 and raw[:1].isupper()
            and all(re.fullmatch(r"[A-Za-z][A-Za-z'\u2019]*", w)
                    for w in words))


def _pieces(low, raw):
    """Split on commas, semicolons, colons and ' - ' outside quotes; a
    run of words with no separators is split where every word is known
    on its own ('intro hits swing'), and kept whole otherwise."""
    spans = []
    pos = 0
    for m in re.finditer(r'(?:[,;:]+|\s+-\s+)(?=(?:[^"]*"[^"]*")*[^"]*$)',
                         low):
        spans.append((pos, m.start()))
        pos = m.end()
    spans.append((pos, len(low)))
    out = []
    for a, b in spans:
        pl, pr = low[a:b].strip(), raw[a:b].strip()
        if not pl:
            continue
        out.extend(_split_words(pl, pr))
    return out


def _split_words(pl, pr):
    if '"' in pl:
        return [(pl, pr)]
    probe = _blank()
    _apply(pl, pr, probe)
    if not probe["unknown"]:
        return [(pl, pr)]
    wl, wr = pl.split(), pr.split()
    out, i = [], 0
    while i < len(wl):
        for j in range(len(wl), i, -1):
            probe = _blank()
            _apply(" ".join(wl[i:j]), " ".join(wr[i:j]), probe)
            if not probe["unknown"]:
                out.append((" ".join(wl[i:j]), " ".join(wr[i:j])))
                i = j
                break
        else:
            return [(pl, pr)]
    return out


_ROAD = {"segno": "segno", "sign": "segno", "the sign": "segno",
         "coda": "coda", "to coda": "to coda", "to the coda": "to coda",
         "fine": "fine", "d.s.": "d.s.", "ds": "d.s.", "d.s": "d.s.",
         "d.s. al coda": "d.s. al coda", "ds al coda": "d.s. al coda",
         "d.s. al fine": "d.s. al fine", "ds al fine": "d.s. al fine",
         "d.c.": "d.c.", "dc": "d.c.", "d.c": "d.c.",
         "d.c. al coda": "d.c. al coda", "dc al coda": "d.c. al coda",
         "d.c. al fine": "d.c. al fine", "dc al fine": "d.c. al fine",
         "fermata": "fermata", "hold": "fermata",
         "dal segno": "d.s.", "dal segno al coda": "d.s. al coda",
         "da capo": "d.c.", "da capo al fine": "d.c. al fine"}

_TEMPO_WORDS = {"rit": "rit.", "rit.": "rit.", "ritard": "ritard.",
                "ritard.": "ritard.", "rall": "rall.", "rall.": "rall.",
                "rallentando": "rallentando", "accel": "accel.",
                "accel.": "accel.", "a tempo": "a tempo",
                "colla voce": "Colla Voce", "tempo i": "Tempo I",
                "molto rit": "molto rit.", "molto rit.": "molto rit."}


def _apply(p, praw, res):
    """One piece of a marker (lowercase p, the writer's own praw)."""
    p = p.strip()
    praw = praw.strip()
    bare = p.rstrip(".").strip()
    if not p:
        return
    if re.fullmatch(r"(?:" + _LABEL_RX + r")(?: \d+)?", bare):
        res["label"] = praw.rstrip(".")
        if bare.startswith("solo") or re.search(r"\bsolos?$", bare):
            res["mode"] = res["mode"] or "solo"
        return
    if SOLO_RX.match(bare):
        res["label"] = praw[:1].upper() + praw[1:].rstrip(".")
        res["mode"] = res["mode"] or "solo"
        return
    if bare in ("going out", "head out", "last time", "take it out",
                "out chorus", "last time through"):
        # the band's word for the way home: printed, as said
        res["events"].append(f'text "{_clean(praw[:1].upper() + praw[1:])}"')
        return
    if re.fullmatch(r'"[^"]+"', p):
        # quoted words are words to print, as they are
        res["events"].append(f'text "{_clean(praw.strip(chr(34)))}"')
        return
    m = re.fullmatch(r'label "?([^"]+)"?', p)
    if m:
        res["label"] = _clean(praw[len("label"):].strip().strip('"'))
        return
    # how the part prints
    if re.fullmatch(r"(play )?(the )?(hits|kicks|stabs|pushes|rhythm|"
                    r"as played|rhythm as played|rhythmic slashes|"
                    r"play what i played|my rhythm)", bare):
        res["mode"] = "hits"
        return
    if re.fullmatch(r"(comp|comping|band comps|make it up|realize)",
                    bare):
        # slashes on the page, and the band comps them in the listen
        res["mode"] = "slashes"
        res["comp"] = True
        return
    if re.fullmatch(r"(slashes|time|just chords|"
                    r"chords only|chords|changes|play time)", bare):
        res["mode"] = "slashes"
        return
    if re.fullmatch(r"(notes|as written|play my notes|written out|"
                    r"exact|play this exact|voicings)", bare):
        res["mode"] = "notes"
        return
    if re.fullmatch(r"(tacet|rest|lay out|layout|out|drop out)", bare):
        res["mode"] = "tacet"
        return
    if re.fullmatch(r"(solo open|open solo|solos open|blow|blowing)",
                    bare):
        res["mode"] = "solo open"
        return
    if re.fullmatch(r"(no chords|nc|n\.c|n\.c\.|tacet chords)", bare):
        res["chords"] = "nc"
        return
    if re.fullmatch(r"(break|stop)", bare):
        res["events"].append("break")
        return
    if bare == "stop time":
        # the changes go on; the band hits the one and lays out
        res["events"].append("break")
        return
    # header: repeats, vamps, cues
    m = re.fullmatch(r"(?:repeat|play|vamp)?\s*(?:x\s*(\d+)|(\d+)\s*(?:x|"
                     r"times))|repeat (\d+)x?|repeat|twice", bare)
    if m:
        n = next((g for g in m.groups() if g), None)
        res["header"].append(f"repeat {int(n) if n else 2}x")
        return
    if re.fullmatch(r"(open|vamp till cue|till cue|until cue|"
                    r"vamp until cue|on cue|repeat till cue)", bare):
        res["header"].append("open" if bare == "open" else
                             "vamp till cue")
        return
    if re.fullmatch(FEEL_RX, bare) or re.fullmatch(r"(feel|groove) (.+)",
                                                  bare):
        mm = re.fullmatch(r"(?:feel|groove) (.+)", praw.lower())
        res["feel"] = _clean(praw[len(praw) - len(mm.group(1)):]
                             if mm else praw)
        return
    m = re.fullmatch(r"(?:tempo|bpm)\s*(\d{2,3})|(\d{2,3})\s*bpm", bare)
    if m:
        res["events"].append(f"tempo {m.group(1) or m.group(2)}")
        return
    m = re.fullmatch(r"(?:key(?: of)?|modulate to|key change(?: to)?|"
                     r"new key)\s+([a-g](?:b|#| flat| sharp)?"
                     r"(?: minor| major|m)?)", bare)
    if m:
        k = m.group(1).replace(" flat", "b").replace(" sharp", "#")
        k = re.sub(r"m$", " minor", k)
        res["events"].append("key " + k[0].upper() + k[1:])
        return
    m = re.fullmatch(r"(?:meter|time)\s*(\d+/\d+)|(\d+/\d+)", bare)
    if m:
        res["events"].append(f"meter {m.group(1) or m.group(2)}")
        return
    if p in _ROAD or bare in _ROAD:
        res["events"].append(_ROAD.get(p) or _ROAD[bare])
        return
    if re.fullmatch(r"(cresc\.?|crescendo|dim\.?|diminuendo|decresc\.?)",
                    p):
        res["events"].append("cresc" if p.startswith("cresc")
                             else "dim")
        return
    if p in _TEMPO_WORDS or bare in _TEMPO_WORDS:
        res["events"].append(f'text "{_TEMPO_WORDS.get(p) or _TEMPO_WORDS[bare]}"')
        return
    m = re.fullmatch(r'(?:text|say|print|words?)\s*"?([^"]+)"?', p)
    if m:
        said = praw[m.start(1):m.end(1)] if len(praw) == len(p) \
            else m.group(1)
        res["events"].append(f'text "{_clean(said)}"')
        return
    if re.fullmatch(r"(fill|drum fill|fill in|fill into it|"
                    r"fill into the next section)", bare):
        res["events"].append("fill")
        return
    if re.fullmatch(r"(pp|mp|mf|ff|dynamic (?:pp|p|mp|mf|f|ff))", bare):
        res["events"].append(f"dyn {bare.split()[-1]}")
        return
    res["unknown"].append(_clean(praw))


def is_section_marker(text):
    return parse_marker(text)["name"] is not None


# ------------------------------------------------------------ the chart

def _fifths_of(key):
    import chartc
    try:
        return chartc.parse_key(key)[0]
    except SystemExit:
        return None
    except Exception:
        return None


def form_from_markers(demo_path, div, barof, first, last):
    """The demo's markers as a form: [dict(bar, text, pm, events)] with
    demo bar numbers, plus findings. Section markers start sections;
    an instruction on a section's first bar joins it; any other is an
    event inside the section running; a marker in the count-in belongs
    to the first bar; one past the end is left out and said."""
    marks, mdiv = read_markers(demo_path)
    find = []

    def page(b):
        return b - first + 1
    # the form: section markers start sections; the rest are events
    secs = []
    for tick, text in marks:
        b = barof(tick * div // mdiv if mdiv != div else tick)
        pm = parse_marker(text)
        if b > last:
            find.append(f'marker "{text}" is after the last bar, so it '
                        "was left out")
            continue
        if b < first:
            # a marker in the count-in belongs to the first bar
            b = first
        if pm["name"]:
            if secs and b == secs[-1]["bar"]:
                if secs[-1].get("made"):
                    # a real name replaces the A made up for an earlier
                    # instruction at this bar; its words join
                    _merge(pm, secs[-1]["pm"])
                    secs[-1].update(text=text, pm=pm, made=False)
                else:
                    find.append(f"two section markers at bar {page(b)} "
                                f'("{secs[-1]["text"]}" and "{text}"); '
                                "kept the first")
                continue
            secs.append(dict(bar=b, text=text, pm=pm, events=[]))
        elif secs and b == secs[-1]["bar"] and not secs[-1]["events"]:
            # an instruction on a section's first bar is that section's
            _merge(secs[-1]["pm"], pm)
        elif secs:
            secs[-1]["events"].append((b, pm, text))
        else:
            # an instruction before any section marker opens section A
            pa = parse_marker("A")
            _merge(pa, pm) if b == first else None
            secs.append(dict(bar=first, text="A", pm=pa, made=True,
                             events=[] if b == first else
                             [(b, pm, text)]))
    # words read before a section marker on the same bar (or later)
    # belong to that section, not past the end of the one before it
    for k in range(len(secs) - 1):
        nxt = secs[k + 1]["bar"]
        moved = [e for e in secs[k]["events"] if e[0] >= nxt]
        if moved:
            secs[k]["events"] = [e for e in secs[k]["events"]
                                 if e[0] < nxt]
            for e in moved:
                dest = next(j for j in range(len(secs) - 1, k, -1)
                            if secs[j]["bar"] <= e[0])
                secs[dest]["events"] = sorted(
                    [e] + secs[dest]["events"], key=lambda e_: e_[0])
    if not secs or secs[0]["bar"] > first:
        secs.insert(0, dict(bar=first, text="(start)",
                            pm=parse_marker("Intro" if secs else "A"),
                            events=[]))
        if marks:
            find.append("the first marker is after the first bar; the "
                        "bars before it are their own section")
    # "back to the top" starts the tune's first section again: the
    # first one named by a letter or number, else the first after an
    # intro
    tops = [s for s in secs if s["pm"]["name"] == "__TOP__"]
    if tops:
        named = [s["pm"]["name"] for s in secs
                 if s["pm"]["name"] != "__TOP__"]
        first_name = next((n for n in named
                           if re.fullmatch(r"[A-Z]\d{0,2}|\d{1,3}", n)),
                          None) or next((n for n in named
                                         if n.lower() not in
                                         ("intro", "introduction")), "A")
        for s in tops:
            s["pm"]["name"] = first_name
            if not s["pm"]["label"]:
                s["pm"]["label"] = "Top"
    # names must be unique: a second 'A' is A2, the way a book writes it
    used = set()
    for s in secs:
        nm = s["pm"]["name"]
        if nm in used:
            k = 2
            while f"{nm}{k}" in used:
                k += 1
            s["pm"]["name"] = f"{nm}{k}"
        used.add(s["pm"]["name"])
    return secs, find


def section_extras(s, lo, n, first):
    """A section's timed lines from its markers, and the findings: the
    events, and words that print because nothing acts on them yet."""
    lines, find = [], []
    pm = s["pm"]
    for ev in pm["events"]:
        lines.append("  " + _event_line(ev, 1, n))
    for b, epm, etext in s["events"]:
        rel = b - lo + 1
        for ev in epm["events"]:
            lines.append("  " + _event_line(ev, rel, n))
        loose = [w for w, v in (("its feel", epm["feel"]),
                                ("how the part plays", epm["mode"]),
                                ("a repeat", epm["header"]),
                                ("a label", epm["label"]),
                                ("no chords", epm["chords"])) if v]
        if loose:
            find.append(f'marker "{etext}" at bar {b - first + 1} is '
                        f"inside a section, so {', '.join(loose)} only "
                        "prints as words; give it a name first (like "
                        '"C, hits") to start a section there')
            lines.append(f'  at bar {rel}: text "{_clean(etext)}"')
        for w in epm["unknown"]:
            lines.append(f'  at bar {rel}: text "{w}"')
            find.append(f'marker "{etext}" at bar {b - first + 1}: I '
                        f'don\'t act on "{w}" yet, so it prints as words')
    for w in pm["unknown"]:
        lines.append(f'  at bar 1: text "{w}"')
        find.append(f'marker "{s["text"]}": I don\'t act on "{w}" yet, '
                    "so it prints as words over the section")
    return lines, find


def section_head(pm, n):
    """'section B, 8 bars, label "chorus", repeat 2x' from a marker."""
    head = f"section {pm['name']}, {n} bar{'s' if n != 1 else ''}"
    if pm["label"] and pm["label"].replace(" ", "").lower() != \
            pm["name"].replace(" ", "").lower():
        head += f', label "{_clean(pm["label"])}"'
    for h in pm["header"]:
        head += f", {h}"
    return head


AS_PLAYED = re.compile(r"\b(as played|where i played( it)?|my octave|"
                       r"at pitch)\b")
DOWN = re.compile(r"\b(down an octave|an octave down|octave down|8vb)\b")


def split_role(text):
    """'five-string bass as played' -> ('bass', 'five-string bass',
    'as played'). The label is the chair (bass, guitar), the instrument
    is what the player brings, and the octave is his word: 'as played'
    keeps the octave he played, 'down an octave' moves it, unsaid it is
    read from where he played the roots (2026-11-06, his ask)."""
    import chartc
    t = " ".join(text.lower().split())
    octave = "auto"
    if AS_PLAYED.search(t):
        octave, t = "as played", AS_PLAYED.sub("", t)
    elif DOWN.search(t):
        octave, t = "down", DOWN.sub("", t)
    t = " ".join(t.split()).strip(" ,")
    inst = chartc.canonical_instrument(t)
    label = "bass" if "bass" in inst else \
        "guitar" if "guitar" in inst else t
    return label, inst, t, octave


def split_hands(notes, division, roles):
    """One chord track -> the players' own lines, {role: [(on, off,
    pitch, vel)]}. A bass-family role takes the lowest note of each
    chord (a root-and-fifth re-hit of the note it already holds stays
    with the chord players) and any lone note at C3 or under; a chord
    role takes everything above it, and a guitar the top four voices,
    the most a hand can hold."""
    import chartc
    low = [r for r in roles if "bass" in chartc.canonical_instrument(r)]
    upper = [r for r in roles if r not in low]
    if len(low) > 1 or len(upper) > 1:
        raise SystemExit("chart: a split takes one bass player and one "
                         "chord player, like: bass, guitar")
    clusters = []
    # one chord is notes struck within a thirty-second of each other:
    # a hand is never perfectly together, but a sixteenth apart is a
    # line (a unison run in sixteenths,
    # in octaves, had merged pairwise and lost its C and G to the piano)
    for n in sorted(notes, key=lambda n: (n.on, n.pitch)):
        if clusters and n.on - clusters[-1][0].on <= division // 8:
            clusters[-1].append(n)
        else:
            clusters.append([n])
    out = {r: [] for r in roles}
    held = None
    ringing = None               # the bass note still sounding: (off, pitch)
    cap = 4 if upper and "guitar" in chartc.canonical_instrument(
        upper[0]) else None
    for c in clusters:
        c = sorted(c, key=lambda n: n.pitch)
        lo_n = c[0]
        # an octave is a line note, never a re-hit (an octave pickup
        # into a new section, 2026-12-02)
        rehit = len(c) == 2 and held is not None and \
            lo_n.pitch % 12 == held and c[1].pitch % 12 != held
        # over a bass note he is still holding (a pedal), chords an
        # octave and more above it are the right hand's: the bass holds
        # (a pedal under an outro had handed the bass the
        # bottom of every right-hand triad)
        over = ringing is not None and \
            lo_n.on < ringing[0] - division // 4 and \
            lo_n.pitch >= ringing[1] + 7 and lo_n.pitch > 48 and \
            (len(c) >= 2 or lo_n.pitch > 52)
        if not over and ((len(c) >= 2 and not rehit)
                         or (len(c) == 1 and lo_n.pitch <= 48)):
            take, rest = lo_n, c[1:]
            held = lo_n.pitch % 12
            ringing = (lo_n.off or lo_n.on, lo_n.pitch)
        else:
            take, rest = None, c
        if take is not None and low:
            out[low[0]].append((take.on, take.off or take.on + division,
                                take.pitch, take.vel))
        if upper:
            for n in (rest[-cap:] if cap else rest):
                out[upper[0]].append((n.on, n.off or n.on + division,
                                      n.pitch, n.vel))
    return out


def bass_octaves(notes, floor, division=480, bar_ticks=None):
    """His left hand's lowest notes as a bass line: each note down an
    octave or where he played it, chosen over the whole line at once
    (a Viterbi walk) so the line moves the way he played it. Down is
    preferred, a note under the bass's lowest string is never chosen,
    and a leap the line did not make costs more than staying up. A rest
    of two beats or more starts the line fresh. Changing octave inside a
    bar, where nothing forces it, costs more than a note left up: a bar
    the low string cannot reach stays up whole. Returns (notes, the
    onsets left in his octave).

    2026-12-02: the bar-at-a-time rule left some bars up and the rest
    down, so the line jumped an octave at barlines."""
    ns = sorted(notes)
    if not ns:
        return [], []
    UP = 3                       # the cost of staying where he played
    SWITCH = 8                   # changing octave inside one bar
    INF = float("inf")
    cost = []                    # per note: {choice: (cost, back)}
    for i, (on, off, p_, v) in enumerate(ns):
        opts = [c for c in (-12, 0) if p_ + c >= floor] or [0]
        here = {}
        for c in opts:
            own = 0 if c == -12 else UP
            if i == 0 or on - ns[i - 1][1] >= 2 * division:
                prev = min(cost[i - 1].values(), key=lambda x: x[0])[0] \
                    if i else 0
                here[c] = (prev + own, None)
                continue
            best = (INF, None)
            pp = ns[i - 1][2]
            for pc, (pcost, _b) in cost[i - 1].items():
                played = abs(p_ - pp)
                moved = abs((p_ + c) - (pp + pc))
                # any distance beyond what he played is a jump he did
                # not make; a seventh or more is a jump in any case
                # breaking a stepwise run across the octave is the
                # worst move of all: a run stays in one octave
                jump = max(0, moved - played) / 2 + (20 if moved >= 10
                                                      and played < 10
                                                      else 0)
                # an octave change mid-bar breaks the bar's line in two
                # (up a fourth heard as down a fifth); at a barline it
                # is how a bass gets round its low string
                if (pc != c and bar_ticks
                        and on // bar_ticks == ns[i - 1][0] // bar_ticks):
                    jump += SWITCH
                if pcost + jump < best[0]:
                    best = (pcost + jump, pc)
            here[c] = (best[0] + own, best[1])
        cost.append(here)
    # walk back from the cheapest end
    choice = [None] * len(ns)
    c = min(cost[-1], key=lambda k: cost[-1][k][0])
    for i in range(len(ns) - 1, -1, -1):
        choice[i] = c
        back = cost[i][c][1]
        if back is None and i:
            c = min(cost[i - 1], key=lambda k: cost[i - 1][k][0])
        elif i:
            c = back
    out = [(on, off, p_ + ch, v) for (on, off, p_, v), ch in
           zip(ns, choice)]
    kept = [on for (on, _o, _p, _v), ch in zip(ns, choice) if ch == 0]
    return out, kept


def unison_lines(notes, division, barof):
    """Where he plays a line in octaves (or one note at a time) with
    nothing else sounding: three onsets or more in a row, each a single
    pitch class. Returns (the bars they sit in, the notes a comper reads
    in those bars): the line's top note, and each chord around it
    thinned to its top four voices, the most a guitarist's hand holds.

    2026-12-02, his ask: "there are some unison lines I played as
    well" — pickups and runs played in octaves,
    the sixteenth run in 149, the run down in 164."""
    clusters = []
    for n in sorted(notes, key=lambda n: (n.on, n.pitch)):
        if clusters and n.on - clusters[-1][0].on <= division // 8:
            clusters[-1].append(n)
        else:
            clusters.append([n])
    bars, run = set(), []

    def close():
        # a line may end on a long note (his figure in What The Elder's
        # Said lands on a D held a bar and more); the notes before it
        # move
        if len(run) >= 3 and all((c[0].off or c[0].on) - c[0].on
                                 <= 2 * division for c in run[:-1]):
            bars.update(barof(c[0].on) for c in run)
    for c in clusters:
        if len({n.pitch % 12 for n in c}) == 1:
            run.append(c)
        else:
            close()
            run = []
    close()
    harm = harmonized_lines(clusters, division, barof) - bars
    bars |= harm
    out = []
    for c in clusters:
        if barof(c[0].on) not in bars:
            continue
        c = sorted(c, key=lambda n: n.pitch)
        keep = c[-1:] if len({n.pitch % 12 for n in c}) == 1 else c[-4:]
        out += [(n.on, n.off or n.on + division, n.pitch, n.vel)
                for n in keep]
    return sorted(bars), out, harm


def harmonized_lines(clusters, division, barof):
    """Where he plays a line in two or three voices: three or more
    two- and three-note clusters in a row whose lowest two voices keep
    their interval (a sixth stays a sixth, give or take the key) while
    the bottom steps the same way each time, a half or whole step.
    Shell voicings comping the changes keep neither, so they stay
    chords. 2026-12-02, What The Elder's Said: the sixths coming down
    chromatically in bars 34-35 and 78-79, which guitar and piano
    play together."""
    bars, run = set(), []

    def shape(c):
        ps = sorted({n.pitch for n in c})
        return ps if 2 <= len(ps) <= 3 and len({p % 12 for p in ps}) >= 2 \
            else None

    def close():
        if len(run) >= 3:
            bars.update(barof(c[0].on) for c in run)
    prev = None
    for c in clusters:
        sh = shape(c)
        if sh is None:
            close()
            run, prev = [], None
            continue
        if prev is not None:
            step = sh[0] - prev[0]
            same = abs((sh[1] - sh[0]) - (prev[1] - prev[0])) <= 1
            near = c[0].on - run[-1][0].on <= 2 * division
            way = run[1:] and (sh[0] - prev[0]) * \
                (shape(run[-1])[0] - shape(run[-2])[0]) <= 0
            if not (same and near and 1 <= abs(step) <= 2) or way:
                close()
                run = []
        run.append(c)
        prev = sh
    close()
    return bars


def find_vamp(bars, struck, lo, hi, said):
    """A loop he played and then kept time over: the shortest stretch
    (1, 2, 4 or 8 bars) from the section's first bar that comes round
    again as played, and keeps coming round while every bar either
    starts on the loop's chord or has nothing struck in it. Returns
    (loop length, first bar after the vamp) in demo bars, or None.
    `said` is whether a marker calls it a vamp: then two times round is
    enough; unsaid it takes four, and bars he stopped playing in.

    2026-12-02, What The Elder's Said: a four-bar loop, then sixteen
    bars he kept time without playing, then the way out on his cue. A
    read-down prints the loop once, "vamp till cue"."""
    chords = {b: (bars.get(b) or "").split() for b in range(lo, hi + 1)}
    for p in (1, 2, 4, 8):
        if lo + 2 * p - 1 > hi:
            break
        loop = [chords[lo + i][:1] for i in range(p)]
        # the loop must be played its first time round, and come round
        # again: each bar on the loop's chord or kept time over, with
        # at least one bar played again exactly
        second = range(lo + p, lo + 2 * p)
        if not any(struck.get(lo + i) for i in range(p)) or \
                not all(chords[b][:1] == loop[b - lo - p] or
                        not struck.get(b) for b in second) or \
                not any(struck.get(b) and chords[b] == chords[b - p]
                        for b in second):
            continue
        b = lo + 2 * p
        silent = 0
        while b <= hi and (not struck.get(b) or
                           chords[b][:1] == loop[(b - lo) % p]):
            silent += not struck.get(b)
            b += 1
        rounds = (b - lo) / p
        if len(set(map(tuple, loop))) == 1 and p > 1:
            continue                 # one chord: the 1-bar loop says it
        if said and rounds >= 2 or rounds >= 4 and silent >= p:
            # round to whole times through: the way out starts on a
            # loop boundary or on the bar that leaves the loop
            return p, b
    return None


_KEY_RX = re.compile(
    r"(?<![\w'])(?:(?P<pre>in|key of|key)\s+)?(?P<l>[A-Ga-g])"
    r"(?:(?P<acc>b|#|♭|♯)|\s*-?\s*(?P<accw>flat|sharp))?"
    r"(?:\s*(?P<q>major|minor|maj|min))?(?![\w'])")
_REF_RX = re.compile(
    r"\b(?:(?:bar|measure|m\.?)\s*)?(?P<n>\d{1,4})\b|"
    r"\b(?P<w>beginning|top|start|intro|outro|vamp|going out|bridge|"
    r"chorus|verse|tag|coda|ending|solos?)\b|"
    r"\b(?:the\s+)?(?P<sec>[A-H])\s+(?:section|part)s?\b|"
    r"\b(?:section|letter)\s+(?P<sec2>[A-H])\b")


def key_changes(text):
    """His words about the keys -> [(where, key)]: where is a bar
    number (his session's, the way his markers count), a section word
    ("vamp", "bridge", "going out"), or None for the top.

    A key is a letter with flat, sharp, major or minor said ("a flat
    major", "Bb", "b flat"), or a capital B to G on its own ("F from the
    top"); "A" alone is the word a, and a capital before "section" is a
    section. A lowercase letter with only major or minor needs "is",
    "in" or "of" before it ("is f major"), so "a minor issue" is no key.
    Each key belongs to the bar or the sections said nearest before it
    since the last key; a key said again with no place ("it stays in D
    flat to the end") changes nothing.

    2026-12-02, his note: "Beginning is f major until measure 56...
    that's a flat major. Measure 64 is b flat major. Measure 72 is d
    flat major." and "Vamp going out ... is in d flat major"."""
    items = []
    for m in _REF_RX.finditer(text):
        sec = m.group("sec") or m.group("sec2")
        items.append((m.start(), "ref", int(m.group("n")) if m.group("n")
                      else "sec:" + sec if sec else m.group("w").lower()))
    for m in _KEY_RX.finditer(text):
        l, acc = m.group("l"), m.group("acc") or m.group("accw")
        q, pre = m.group("q"), m.group("pre")
        before = re.findall(r"[\w']+", text[:m.start()].lower())[-1:]
        after = text[m.end():m.end() + 12].lower().lstrip()
        if after.startswith(("section", "part", "sections")):
            continue
        if acc == "b" and l.islower() and not pre and \
                not (before and before[0] in ("is", "in", "of", "to")):
            continue                 # "ab", "db" said lowercase: unsure
        if not acc:
            if q:
                if l.islower() and not pre and not (
                        before and before[0] in ("is", "in", "of", "to")):
                    continue
            elif not (l.isupper() and (pre or l != "A")):
                continue
        k = l.upper() + {"b": "b", "♭": "b", "flat": "b", "#": "#",
                         "♯": "#", "sharp": "#"}.get(acc or "", "")
        if q and q.startswith("min"):
            k += " minor"
        items.append((m.start(), "key", k))
    out, refs = [], []
    items.sort(key=lambda t: t[0])
    i = 0
    while i < len(items):
        pos, kind, v = items[i]
        i += 1
        if kind == "ref":
            refs.append(v)
            continue
        # a place said right after the key, a word or two on ("F from
        # the top", "Ab at 56"), belongs to it when nothing came before
        if not refs and i < len(items) and items[i][1] == "ref" and \
                re.fullmatch(r"[\w#♭♯]*\W*(?:(?:from|at|in|on|until|till)"
                             r"\s+)?(?:the\s+)?(?:bar\s+|measure\s+)?",
                             text[pos:items[i][0]], re.I):
            refs.append(items[i][2])
            i += 1
        nums = [r for r in refs if isinstance(r, int)]
        words = [r for r in refs if isinstance(r, str)]
        if nums:
            wheres = [nums[-1]]
        elif words:
            wheres = [None if w in ("beginning", "top", "start") else w
                      for w in words]
        else:
            wheres = [None] if not out else []
        for w in wheres:
            if not any(x == w for x, _ in out):
                out.append((w, v))
        refs = []
    return out


def _bar_list(bars):
    """[9, 10, 11, 14] -> '9-11, 14'."""
    out, run = [], []
    for b in bars:
        if run and b == run[-1] + 1:
            run.append(b)
            continue
        if run:
            out.append(f"{run[0]}-{run[-1]}" if len(run) > 1
                       else str(run[0]))
        run = [b]
    if run:
        out.append(f"{run[0]}-{run[-1]}" if len(run) > 1 else str(run[0]))
    return ", ".join(out)



def meter_change_inside(dm, countin=0):
    """The tick of the first meter change inside what was played (or
    a count-in that starts in another meter), else None. A lead sheet
    reads one meter, so the interview steers a demo like this to a
    demo chart before anyone has to answer wrong."""
    if not dm.mixed_meter():
        return None
    segs = dm._segments()
    all_ns = [n for ns in dm.tracks.values() for n in ns]
    if not all_ns:
        return None
    t_lo = min(n.on for n in all_ns)
    t_hi = max(n.off or n.on for n in all_ns)
    inside = [s_ for s_ in segs if s_[0] <= t_lo] or segs[:1]
    t0 = inside[-1][0]
    later = [s_ for s_ in segs if t0 < s_[0] < t_hi]
    if later:
        return later[0][0]
    if countin and dm.bar_tick(countin + 1) < t0:
        return t0
    return None

def lead_sheet(demo_path, out_path, title=None, composer="", key=None,
               tempo=None, part="piano", chord_track=None, feel=None,
               countin=0, split=(), keys=()):
    """Write a lead-sheet chart from one demo: chords from its chord
    track, form from its markers.  Returns (chart text, findings).

    split names players who play his own figures from the chord track
    (one bass, one chord player: "bass", "guitar"); their MIDI files
    are written beside the chart and each section lifts its bars.

    keys are his key changes, [(where, key)] as key_changes reads them:
    a demo bar, a section word, or None for the top. A section that
    comes back (B, then B2, B3) takes its keys the way it had them the
    first time, unless it was told otherwise."""
    import chartdemo
    import analyze
    dm = chartdemo.load_demo(demo_path)
    find = []
    mid = analyze.parse_midi(demo_path)
    ex = analyze.extract(mid)
    meter = (4, 4)
    if ex["timesigs"]:
        _, tn, td = ex["timesigs"][0]
        meter = (tn, td)
    div = dm.division
    # ticks are read from an origin where the played meter's bar 1 would
    # start; zero unless the demo changed meter before he played
    origin = 0
    demo_numbers = False
    if dm.mixed_meter():
        # 2026-12-02: a medley's later songs, played from deep in a
        # file whose opening bars are in another meter. A lead sheet reads one meter, so it reads the meter he
        # played in, provided nothing he played crosses a change
        segs = dm._segments()
        all_ns = [n for ns in dm.tracks.values() for n in ns]
        t_lo = min(n.on for n in all_ns)
        inside = [s_ for s_ in segs if s_[0] <= t_lo]
        t0, tn, td = inside[-1]
        where = meter_change_inside(dm, countin)
        if where is not None:
            raise SystemExit(
                "chart: this demo changes meter at bar "
                f"{dm.bar_of(where)}, inside what you played, and a lead "
                "sheet reads one meter for now. Bring it in as a demo "
                "chart instead (answer no to the lead sheet).")
        meter = (tn, td)
        b0 = dm.bar_of(t0)
        origin = t0 - (b0 - 1) * (div * 4 * tn // td)
        first_played = dm.bar_of(t_lo)
        if not countin or dm.bar_tick(countin + 1) < t0:
            countin = first_played - 1
            demo_numbers = True
            find.append(
                f"the demo is in {segs[0][1]}/{segs[0][2]} until bar "
                f"{b0}, then {tn}/{td}; you play from bar {first_played}, "
                f"so the chart is {tn}/{td} and starts there, numbered "
                "as the demo numbers it")
    compound = meter[1] == 8 and meter[0] % 3 == 0 and meter[0] > 3
    bar_ticks = div * 4 * meter[0] // meter[1]
    first_tick = dm.bar_tick(1 + int(countin or 0)) if countin else 0
    # the tempo where the chart starts, not where the file starts
    q_tempo = [u for t, u in ex["tempos"] if t <= first_tick] or \
        [u for _t, u in ex["tempos"][:1]]
    q_bpm = 60_000_000 / q_tempo[-1] if q_tempo else 120
    if tempo is None and q_tempo:
        q = 60_000_000 / q_tempo[-1]
        # a 6/8 chart's tempo is the dotted quarter, the one it prints
        tempo = round(q * 2 / 3) if compound else round(q)
    grid = grid_ticks(div, meter)
    slack = div // 8
    barof = lambda t: int((t + slack) // bar_ticks) + 1
    names = {ti: dm.names.get(ti) for ti in dm.tracks}
    if chord_track is not None:
        ti = next((t for t, n in names.items()
                   if (n or f"track {t}").lower() ==
                   str(chord_track).lower()), None)
        if ti is None:
            raise SystemExit("chart: the demo has no track called "
                             f"'{chord_track}' — it has: "
                             + ", ".join(n or f"track {t}"
                                         for t, n in names.items()))
    else:
        ti = max(dm.tracks, key=lambda t: (chordiness(dm.tracks[t], div),
                                           len(dm.tracks[t])))
    tname = (names.get(ti) or "").strip()
    said_track = tname or "the only"
    notes = dm.tracks[ti]
    # a note with no length is a glitch in the take (a key brushed, a
    # controller blip), never a chord: 21 of them in one take (2026-12-02)
    # had turned the last bar's Dbadd9 into "Dbadd9 F@4+"
    blips = [n for n in notes if (n.off or n.on) - n.on < div // 32]
    if blips:
        notes = [n for n in notes if n not in blips]
        find.append(f"left out {chartc_n(len(blips), 'note')} with no "
                    "length (keys brushed, not played)")
    if origin:
        # read from the played meter's own bar one, so every position
        # in a bar is the plain distance from its barline
        import copy
        shifted = []
        for n in notes:
            c = copy.copy(n)
            c.on -= origin
            if c.off is not None:
                c.off -= origin
            shifted.append(c)
        notes = shifted
    share = chordiness(notes, div)
    if share < 0.5:
        find.append(f'"{said_track}" plays more lines than chords '
                    f"({share * 100:.0f} percent of its notes are in "
                    "chords); the symbols are my best reading of it")
    keys = list(keys or ())
    # the key he gave for the top is the chart's own
    top = [k for w, k in keys if w is None]
    if top:
        key = top[0]
    if key is None:
        key = analyze.estimate_key(notes)[0][0].replace(" major", "")
    fifths = _fifths_of(key)
    spell = spelling(fifths)
    first = 1 + int(countin or 0)
    last = barof(max(n.off or n.on for n in notes))
    # a note releasing exactly on a barline does not open that bar
    if all(barof(n.on) < last for n in notes):
        last -= 1
    events = chord_events(notes, div, meter, barof, first, last,
                          names=spell)
    secs, mfind = form_from_markers(demo_path, div,
                                    lambda t: barof(t - origin),
                                    first, last)
    find += mfind

    def page(b):
        return b if demo_numbers else b - first + 1
    lines = [f"# Lead sheet from {os.path.basename(demo_path)}: chords "
             f'read from the "{said_track}" track, form from its',
             "# markers. Every chord and every word below is plain chart "
             "text;",
             "# change any of it and build again.", ""]
    lines.append("title: " + (title or os.path.splitext(
        os.path.basename(out_path))[0]))
    if composer:
        lines.append(f"composer: {composer}")
    lines += [f"key: {key}", f"meter: {meter[0]}/{meter[1]}"]
    if tempo:
        lines.append(f"tempo: {tempo}")
    tune_feel = feel or secs[0]["pm"]["feel"]
    if tune_feel:
        lines.append(f"feel: {tune_feel}")
    lines.append("demo: " + os.path.relpath(
        demo_path, os.path.dirname(os.path.abspath(out_path))
    ).replace(os.sep, "/"))
    if countin:
        lines.append(f"countin: {countin}")
    if demo_numbers:
        # the pages count the way his session does: a medley's later
        # songs keep the medley's bar numbers
        lines.append("numbering: demo")
    # an unnamed track is found as the demo's only track, never by a
    # made-up name the demo reader cannot match
    # 2026-11-06, his A Flower read: with a bass split off, the keyboard
    # player reads HIS voicings (what the bass took left out) on the grand
    # staff, and another chord player reads the changes. The other way
    # round printed a piano part that looked like a guitar's (slashes)
    # and a guitar part that looked like a piano's (five-note voicings)
    import chartc
    roles = {r: split_role(r) for r in split}
    basses = [r for r in split if "bass" in roles[r][1]]
    compers = [r for r in split if r not in basses]
    reads = bool(basses)
    stem = os.path.splitext(os.path.basename(demo_path))[0]
    here = os.path.dirname(os.path.abspath(out_path))
    split_lines = []

    def keep_or_write(role, ns, said):
        fname = f"{stem} - {role}.MID"
        path = os.path.join(here, fname)
        if os.path.exists(path):
            find.append(f"kept the {fname} already there; delete it to "
                        "split again")
        else:
            import smf
            # back on the demo's own clock and meter map, so its bar N
            # is the demo's bar N
            ns = [(on + origin, off + origin, p_, v)
                  for on, off, p_, v in ns]
            ts = [(t, n_, d_) for t, n_, d_ in dm._segments()] \
                if origin else meter
            smf.write(path, ns, div, q_bpm, ts=ts, name=role)
            find.append(f"{said}: {chartc_n(len(ns), 'note')} in {fname}")
        return fname
    if reads:
        hands = split_hands(notes, div, basses + [part])
        fname = keep_or_write(part, hands[part],
                              f"{part} reads your own voicings from "
                              f"{said_track}, the bass notes left to the "
                              "bass")
        band = f'  {part}, demo "{fname}"'
        b = basses[0]
        bl, binst, bsaid, boct = roles[b]
        bns = hands[b]
        ps = sorted(n[2] for n in bns)
        named = binst != "electric bass"
        if not named:
            # a bare "bass" is said out loud: four strings unless he
            # played under the low E
            binst = "four-string bass"
        if ps and ps[0] < 28 and not named:
            # he played roots under a four-string's low E: the part
            # needs the low B, and says so
            binst = "five-string bass"
            find.append(f"{bl}: you played roots under the low E, so it "
                        "is a five-string part; name the bass (four-"
                        "string, six-string) to change that")
        floor = chartc.HORNS.get(binst, chartc.HORNS["electric bass"]
                                 )["fold"][0]
        kept = []
        drop = boct == "down" or (
            boct == "auto" and ps and ps[len(ps) // 2] >= 43)
        if drop:
            # a piano left hand's roots sit an octave above where a
            # bass plays them, so the line comes down an octave, note by
            # note the way a bassist would choose: low where the string
            # reaches, and never a leap the line did not make
            bns, kept = bass_octaves(bns, floor, division=div,
                                     bar_ticks=bar_ticks)
            kept = sorted({page(k + 1) for k in
                           (on // bar_ticks for on in kept)})
            find.append(f"{bl} plays your lowest notes an octave down, "
                        "where a bass sits"
                        + (", staying up in bar" + ("s " if len(kept) > 1
                                                    else " ")
                           + _bar_list(kept)
                           + f" where the line goes under a {binst}'s "
                           "lowest string, or would jump to get there"
                           if kept else "")
                        + "; say 'bass as played' to keep your octave")
        elif boct == "as played":
            find.append(f"{bl} plays your lowest notes in the octave you "
                        "played them")
        fname = keep_or_write(bl, bns, f"{bl} plays your figures from "
                                       f"{said_track}")
        lo_p = min((n[2] for n in bns), default=99)
        need = ("a five-string (it goes under the low E)"
                if lo_p < 28 else "a four-string")
        find.append(f"{bl} part: {binst} — the line needs {need}")
        line = f'  {bl} = {binst}, demo "{fname}"'
        split_lines.append(line)
        uni_bars, uni_notes, harm_bars = unison_lines(notes, div, barof)
        for r in compers:
            cl, ci, _cs, _co = roles[r]
            if uni_bars:
                # his unison lines: the comper plays them with him, the
                # rest of the tune on the changes
                fname = keep_or_write(cl, uni_notes,
                                      f"{cl} plays your unison lines "
                                      "with you")
                split_lines.append(f"  {cl}" + (f" = {ci}" if ci != cl
                                                else "")
                                   + f', demo "{fname}"')
                find.append(f"{cl} ({ci}) reads the changes and comps, "
                            "and plays your unison line"
                            + ("s" if len(uni_bars) > 1 else "")
                            + " with you in bar"
                            + ("s " if len(uni_bars) > 1 else " ")
                            + _bar_list([page(b) for b in uni_bars])
                            + f"; the {part} part prints your voicings")
            else:
                split_lines.append(f"  {cl}" + (f" = {ci}" if ci != cl
                                                else ""))
                find.append(f"{cl} ({ci}) reads the changes and comps; "
                            f"the {part} part prints your voicings")
    else:
        uni_bars, harm_bars = [], set()
        band = f"  {part}" + (f', demo "{tname}"' if tname else "") + \
            ", one staff"
        split_lines = []
        for r in split:
            cl, ci, _cs, _co = roles[r]
            split_lines.append(f"  {cl}" + (f" = {ci}" if ci != cl
                                            else ""))
    lines += ["", "band:", band] + split_lines
    lines.append("")
    allmiss = []
    spans = []
    for i, s in enumerate(secs):
        lo = s["bar"]
        hi = secs[i + 1]["bar"] - 1 if i + 1 < len(secs) else last
        spans.append((lo, hi))
    units = _units(secs, spans, bar_prints(notes, div, meter, barof,
                                            first, last), find, page)
    struck = {}
    for n_ in notes:
        struck[barof(n_.on)] = struck.get(barof(n_.on), 0) + 1
    units = _vamps(units, events, struck, meter, bar_ticks, grid, last,
                   find, page)
    key_plan = _key_plan(units, keys, key, first, find, page)
    for s, lo, hi, rep in units:
        pm = s["pm"]
        # chords read over the marker's whole section, so a bar after a
        # repeat carries what really rang into it
        slo, shi = s["span"]
        abars, ahits, amiss = chord_bars(events, slo, shi, meter,
                                         bar_ticks, grid, song_last=last)
        played = rep["played"] if rep else [(lo, hi)]
        bars, hits = [], []
        for a, b in played:
            bars += abars[a - slo:b - slo + 1]
            hits += ahits[a - slo:b - slo + 1]
        misses = [b for b in amiss if any(a <= b <= z for a, z in played)]
        allmiss += [page(b) for b in misses]
        n = len(bars)
        if pm["chords"] == "nc":
            bars = ["nc"] * n
        if rep:
            e1 = rep["e1"]
            body = rep["body"]
            head = section_head(pm, body + e1)
            if not any(h.startswith("repeat") for h in pm["header"]):
                head += ", repeat 2x"
            lines.append(head)
        else:
            lines.append(section_head(pm, n))
        if pm["feel"] and pm["feel"] != tune_feel:
            lines.append(f"  feel: {pm['feel']}")
        if rep:
            lines.append("  chords: " + compress(bars[:body]))
            if e1:
                lines.append(f"  ending 1, {e1} bar{'s' if e1 != 1 else ''}"
                             f": chords: " + compress(bars[body:body + e1]))
                e2 = n - body - e1
                lines.append(f"  ending 2, {e2} bar{'s' if e2 != 1 else ''}"
                             f": chords: " + compress(bars[body + e1:]))
        else:
            lines.append("  chords: " + compress(bars))
        mode = pm["mode"] or "slashes"
        if mode == "solo" and pm["label"]:
            # "organ solo" over a piano lead sheet: someone else's solo,
            # so this part comps; its own name, or no name, is its solo
            import chartc
            said = re.sub(r"\bsolos?\b.*", "", pm["label"].lower()).strip()
            who = chartc.canonical_instrument(said) if said and not \
                re.fullmatch(r"(?:the\s+)?(?:first|second|third|last|"
                             r"next|\d+(?:st|nd|rd|th))", said) else None
            if who and who != chartc.canonical_instrument(part):
                mode = "slashes"
        # the listen plays his own take under the page's slashes, unless
        # the marker hands it to the band ("comp"); a repeat names the
        # bars it plays, since its second ending comes later in the demo
        take = "" if pm.get("comp") else ", as played"
        if take and not any(struck.get(b_) for a, z in played
                            for b_ in range(a, z + 1)):
            # a marker's section the track never plays in (the intro
            # before his chords come in): nothing of his to play back,
            # so the part rests there
            mode = "tacet"
        # always: after a vamp the page runs ahead of the demo, so a
        # plain "as played" fetched bars he never played (Elder's outro)
        if take and played:
            take += " bars " + " and ".join(
                f"{a}-{b}" if b > a else f"{a}" for a, b in played)
        if mode == "hits":
            pieces = []
            for k, beats in enumerate(hits):
                if beats:
                    pieces.append(f"hits bar {k + 1} on "
                                  + ", ".join(beats))
            lines.append(f"  {part}: " + (", ".join(pieces)
                                          if pieces else "groove") + take)
        elif mode == "notes":
            # a demo bar lands on its own chart bar unless told; a second
            # ending played later in the demo is told where it prints
            runs, at_ = [], 1
            for k, (a, b) in enumerate(played):
                runs.append(f"from demo bars {a}-{b}"
                            + (f" at bar {at_}" if k else ""))
                at_ += b - a + 1
            lines.append(f"  {part}: " + ", ".join(runs))
        elif mode == "tacet":
            lines.append(f"  {part}: tacet")
            for role in split:
                lines.append(f"  {split_role(role)[0]}: tacet")
        elif mode.startswith("solo"):
            lines.append(f"  {part}: {mode}")
        runs, at_ = [], 1
        for k, (a, b) in enumerate(played):
            runs.append(f"from demo bars {a}-{b}"
                        + (f" at bar {at_}" if k else ""))
            at_ += b - a + 1
        if mode in ("hits", "notes", "tacet") or mode.startswith("solo"):
            pass
        elif reads:
            # he reads his own voicings; the band hears them as played
            lines.append(f"  {part}: " + ", ".join(runs) + ", held")
        else:
            lines.append(f"  {part}: groove" + take)
        if mode != "tacet" and split:
            # the bass lifts the same demo bars the section plays, a
            # second ending told where it prints; a comper reads changes
            # a unison bar inside this section, where it prints
            uni_here, at_ = [], 1
            for a, b in played:
                uni_here += [(u, at_ + u - a) for u in uni_bars
                             if a <= u <= b]
                at_ += b - a + 1
            # neighbouring bars are one line: one lift, one word
            spans_ = []
            for u, k in uni_here:
                # an octave line and a two-voice line are told apart,
                # each with its own word
                if spans_ and u == spans_[-1][1] + 1 and \
                        k == spans_[-1][2] + u - spans_[-1][0] and \
                        (u in harm_bars) == (spans_[-1][0] in harm_bars):
                    spans_[-1][1] = u
                else:
                    spans_.append([u, u, k])
            for role in split:
                if role in basses:
                    # a bass reads the eighth grid, his left hand's key
                    # lengths smoothed; runs stay as played (chartdemo
                    # _simplify)
                    lines.append(f"  {roles[role][0]}: " + ", ".join(runs)
                                 + ", simplified, held")
                    continue
                lines.append(f"  {roles[role][0]}: groove" + "".join(
                    f", from demo bars {a}" + (f"-{b}" if b > a else "")
                    + f" at bar {k}" for a, b, k in spans_)
                    + (", held" if spans_ else ""))
            for a_, _b, k in spans_:
                word = (f"{roles[compers[0]][0]} and {part}"
                        if compers and a_ in harm_bars else "unison")
                lines.append(f'  at bar {k}: text "{word}"')
        for rel, k_ in key_plan.get(id(s), []):
            lines.append(f"  at bar {rel}: key {k_}")
        if not s.get("split"):
            more, said = section_extras(s, lo, n, first)
            lines += more
            find += said
        if take and (s, lo, hi, rep) == units[-1] and not any(
                ln.startswith("  ending:") for ln in lines[-12:]):
            # his take ends the tune the way he ended it; the band
            # adds no ending of its own after it
            lines.append("  ending: as written")
        lines.append("")
    if allmiss:
        find.append("no chord name for the hits at bar(s) "
                    + ", ".join(str(b) for b in sorted(set(allmiss)))
                    + "; they carry the chord before")
    # sections that are the same as an earlier one, said once
    sig = {}
    for s, lo, hi, rep in units:
        if s.get("vamp_of"):
            continue
        key_ = tuple(chord_bars(events, lo, hi, meter, bar_ticks,
                                grid)[0])
        if key_ in sig:
            find.append(f"section {s['pm']['name']} has the same changes "
                        f"as {sig[key_]}")
        else:
            sig[key_] = s["pm"]["name"]
    return "\n".join(lines).rstrip() + "\n", find


def chartc_n(n, word):
    import chartc
    return chartc.n_of(n, word)


def _units(secs, spans, prints, find, page):
    """The sections as they print: [(section, lo, hi, repeat or None)].
    A marker section holding a stretch the demo plays twice splits into
    the bars before it (keeping the marker's name), the repeated section
    (body, endings), and the bars after; new parts take the next free
    letter. A marker that already says how it repeats, or carries
    events inside, is left as it is."""
    used = {s["pm"]["name"] for s in secs}

    def fresh(after):
        nm = after
        while nm in used:
            nm = chr(ord(nm[0]) + 1) if len(nm) == 1 and nm.isalpha() \
                and nm.upper() < "Z" else nm + "2"
        used.add(nm)
        return nm
    out = []
    for s, (lo, hi) in zip(secs, spans):
        s["span"] = (lo, hi)
        r = None
        if not s["events"] and not s["pm"]["header"]:
            r = find_repeat(prints, lo, hi)
        if not r:
            out.append((s, lo, hi, None))
            continue
        name = s["pm"]["name"]
        last_name = name
        if r["start"] > lo:
            out.append((s, lo, r["start"] - 1, None))
            last_name = fresh(name)
            pm = dict(s["pm"], name=last_name, label=None, events=[],
                      unknown=[], header=[])
            rs = dict(s, pm=pm, split=True)
        else:
            rs = s
        k, a = r["body"], r["start"]
        played = [(a, a + k - 1 + (r["first"][1] - r["first"][0] + 1
                                   if r["first"] else 0))]
        if r["second"]:
            played.append(r["second"])
        e1 = r["first"][1] - r["first"][0] + 1 if r["first"] else 0
        out.append((rs, a, played[-1][1],
                    dict(body=k, e1=e1, played=played)))
        said = (f"bars {page(a)}-{page(a + k - 1)} come back at "
                f"{page(r['again'])}-{page(r['again'] + k - 1)}, so "
                f"section {rs['pm']['name']} prints once with a repeat")
        if r["first"]:
            f1, f2 = r["first"]
            s1, s2 = r["second"]
            said += (f": first ending bar{'s' if f2 > f1 else ''} "
                     f"{page(f1)}" + (f"-{page(f2)}" if f2 > f1 else "")
                     + f", second ending bar{'s' if s2 > s1 else ''} "
                     f"{page(s1)}" + (f"-{page(s2)}" if s2 > s1 else ""))
        find.append(said)
        if r["after"] is not None:
            pm = dict(s["pm"], name=fresh(last_name), label=None,
                      events=[], unknown=[], header=[])
            out.append((dict(s, pm=pm, split=True), r["after"], hi, None))
    return out


def _vamps(units, events, struck, meter, bar_ticks, grid, last, find,
           page):
    """A section he looped and then kept time over prints the loop once,
    "vamp till cue, bandleader cues" (he made the demo; he cues it), and
    what he played on the way out is the next section, named the next
    number of its letter (C3, then C4)."""
    used = {s["pm"]["name"] for s, *_ in units}
    out = []
    for s, lo, hi, rep in units:
        pm = s["pm"]
        said = bool(re.search(r"\bvamp", (pm["label"] or "") + " "
                              + pm["name"] + " " + " ".join(pm["header"]),
                              re.I))
        if rep or (hi - lo + 1) < 4:
            out.append((s, lo, hi, rep))
            continue
        slo, shi = s.get("span", (lo, hi))
        cb = chord_bars(events, slo, shi, meter, bar_ticks, grid,
                        song_last=last)[0]
        bars = {b: cb[b - slo] for b in range(lo, hi + 1)}
        v = find_vamp(bars, struck, lo, hi, said)
        if not v:
            out.append((s, lo, hi, rep))
            continue
        p, end = v
        head = [h for h in pm["header"]
                if h not in ("open", "vamp till cue")]
        vpm = dict(pm, header=head + ["vamp till cue, bandleader cues"])
        if (vpm["label"] or "").strip().lower() == "vamp":
            vpm["label"] = None          # the header says it already
        mine = [e for e in s["events"] if e[0] < lo + p]
        later = [(max(b, end), e, t) for b, e, t in s["events"]
                 if b >= lo + p]
        vs = dict(s, pm=vpm, events=mine, vamp_of=True)
        out.append((vs, lo, lo + p - 1, None))
        find.append(f"bars {page(lo)}-{page(lo + p - 1)} loop and keep "
                    f"going through bar {page(end - 1)}, so section "
                    f"{pm['name']} prints the {p}-bar loop once, vamp "
                    "till your cue")
        if end <= hi:
            m = re.fullmatch(r"([A-Z])(\d*)", pm["name"])
            k = int(m.group(2) or 1) + 1 if m else 2
            base = m.group(1) if m else pm["name"]
            while f"{base}{k}" in used:
                k += 1
            nm = f"{base}{k}"
            used.add(nm)
            rpm = dict(pm, name=nm, label=None, header=[], events=[],
                       unknown=[])
            out.append((dict(s, pm=rpm, events=later), end, hi, None))
    return out


def _key_plan(units, keys, home, first, find, page):
    """{id(section): [(bar in section, key)]}: where each key change
    prints. His own words place a change at a bar or a section; a
    section that comes back (B2 after B) takes the keys B had, at the
    same bars, unless he said otherwise for it. Said back in the
    findings so a misheard key is caught before the build."""
    if not keys:
        return {}
    import chartc
    spans = [(s, lo, hi) for s, lo, hi, _r in units]

    def where_bar(w):
        if w is None:
            return first
        if isinstance(w, int):
            return w
        if w.startswith("sec:"):
            hit = next((lo for s, lo, _hi in spans
                        if s["pm"]["name"] == w[4:]), None)
            if hit is None:
                find.append(f"I heard section {w[4:]} for a key, but "
                            "there is none, so it was left out")
            return hit
        for s, lo, _hi in spans:
            said = ((s["pm"]["label"] or "") + " " + s["pm"]["name"]
                    + " " + " ".join(s["pm"]["header"])).lower()
            if w in said or (w == "solos" and "solo" in said):
                return lo
        # words a marker printed inside a section ("Going out")
        for s, lo, hi in spans:
            for b, _e, t in s.get("events", []):
                if w in t.lower() and lo <= b <= hi:
                    return b
        find.append(f'I heard "{w}" for a key, but no section is called '
                    "that, so it was left out")
        return None
    told = {}
    for w, k in keys:
        b = where_bar(w)
        if b is None:
            continue
        try:
            chartc.parse_key(k)
        except SystemExit:
            find.append(f"I didn't understand the key \"{k}\"; left out")
            continue
        told[b] = k
    plan, model, cur = {}, {}, home
    for s, lo, hi in spans:
        m = re.fullmatch(r"([A-Z])\d*", s["pm"]["name"])
        letter = m.group(1) if m else None
        inside = {b: k for b, k in told.items() if lo <= b <= hi}
        if lo == first and first in told:
            inside[lo] = told[first]
        if inside:
            start = inside.get(lo) or (model[letter][0]
                                       if letter and letter in model
                                       else cur)
            moves = sorted((b - lo + 1, k) for b, k in inside.items()
                           if b > lo)
        elif letter and letter in model:
            start, moves = model[letter]
            moves = [(r, k) for r, k in moves if r <= hi - lo + 1]
        else:
            start, moves = cur, []
        if letter and letter not in model:
            model[letter] = (start, moves)
        here = []
        if start != cur and lo != first:
            here.append((1, start))
        run_k = start
        for r, k in moves:
            if k != run_k:            # said again, already there
                here.append((r, k))
            run_k = k
        if here:
            plan[id(s)] = here
        cur = moves[-1][1] if moves else start
    # said back in his own numbers, the ones he said them in
    heard = ", ".join(f"{k} at bar {b}" for b, k in sorted(told.items()))
    find.append(f"keys as I heard them, in your session's bar numbers: "
                f"{heard}; sections that come back take the same keys")
    return plan


def _merge(into, other):
    """Another marker's words join a section's own."""
    for k in ("label", "feel", "mode", "chords", "comp"):
        if other.get(k) and not into.get(k):
            into[k] = other[k]
    into["header"] = into["header"] + [h for h in other["header"]
                                       if h not in into["header"]]
    into["events"] = into["events"] + other["events"]
    into["unknown"] = into["unknown"] + other["unknown"]


def _event_line(ev, rel, n):
    if ev in ("cresc", "dim"):
        return f'at bar {rel}: text "{ev}."'
    if ev.startswith("dyn "):
        return f'at bar {rel}: text "{ev[4:]}"'
    if ev == "fill":
        return f"fill into bar {rel + 1}" if rel < n else \
            "fill into the next section"
    return f"at bar {rel}: {ev}"


def compress(bars):
    out = []
    for b in bars:
        if out and out[-1][0] == b:
            out[-1][1] += 1
        else:
            out.append([b, 1])
    return ", ".join(b + (f" x{k}" if k > 1 else "") for b, k in out)


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(
        description="Make a lead sheet chart from a MIDI chord track "
                    "and its markers.")
    ap.add_argument("demo", help="the MIDI file")
    ap.add_argument("chart", help="the chart file to write")
    ap.add_argument("--title", help="the title (default: the file name)")
    ap.add_argument("--composer", default="", help="the composer")
    ap.add_argument("--key", help="the key (default: guessed from the "
                    "notes)")
    ap.add_argument("--track", help="which track plays the chords "
                    "(default: the one that plays most like chords)")
    ap.add_argument("--part", default="piano",
                    help="the instrument the lead sheet prints for")
    ap.add_argument("--countin", type=int, default=0,
                    help="count-in bars at the start of the demo")
    ap.add_argument("--split", default="",
                    help="players beside you, like \"bass, guitar\": the "
                    "bass takes your lowest notes, the guitar reads the "
                    "changes. Name the kind (\"five-string bass\", "
                    "\"seven-string guitar\", \"baritone guitar\"); "
                    "\"bass as played\" keeps your octave, \"bass down "
                    "an octave\" moves it")
    ap.add_argument("--keys", default="",
                    help="where the key changes, in your own words, "
                    "with your session's bar numbers: \"F from the top, "
                    "56 is Ab, 64 Bb, 72 Db, the vamp is Db\"")
    ap.add_argument("--print", action="store_true",
                    help="print the chart instead of writing it")
    a = ap.parse_args(argv)
    if a.print:
        # a look, not a write: the split players' files go to a scratch
        # folder, never beside the path given (2026-12-02: --print with
        # /dev/null tried to write into /dev)
        import tempfile
        a.chart = os.path.join(tempfile.mkdtemp(prefix="chartlead-"),
                               os.path.basename(a.chart) or "chart.chart")
    text, find = lead_sheet(a.demo, a.chart, title=a.title,
                            composer=a.composer, key=a.key,
                            chord_track=a.track, part=a.part,
                            countin=a.countin,
                            split=[s.strip() for s in a.split.split(",")
                                   if s.strip()],
                            keys=key_changes(a.keys) if a.keys else ())
    if a.print:
        print(text)
    else:
        if os.path.exists(a.chart):
            sys.exit(f"chart: {a.chart} already exists — I will not "
                     "write over a chart.")
        with open(a.chart, "w", encoding="utf-8") as f:
            f.write(text)
        print(f"Wrote {a.chart}.")
    for f_ in find:
        print("  " + f_)


if __name__ == "__main__":
    main()
