#!/usr/bin/env python3
"""chartread — the read-aloud part view (CHART-FORMAT.md §4).

Renders a chart, or one player's part, as prose: the part as the player
will experience it, section by section, in sentences. This is the blind
proofread, and it is a first-class output, not a debug aid.

It resolves the chart with the SAME plan builder the compiler uses
(chartc.build_plans), so the prose and the printed page cannot disagree.

Spoken style follows the house rules for screen-reader output: the whole
answer is built first and written once (a screen reader restarts on every
write), chords are spoken as a musician says them ("B flat seven"), and
off-beats are always "the and of four" no matter how the source spelled
them.

Usage:
  chartread.py <file.chart>                    the form, with the changes
  chartread.py <file.chart> --part "alto 1"    one player's part
  chartread.py <file.chart> --part piano --section A
"""
import argparse
import os
import re
import sys

import chartc
import chartdemo

ACC = {-2: ' double flat', -1: ' flat', 0: '', 1: ' sharp', 2: ' double sharp'}
QUAL = {
    '7': ' seven', '9': ' nine', '11': ' eleven', '13': ' thirteen',
    'maj': '', 'maj7': ' major seven', 'm': ' minor', 'm7': ' minor seven',
    'm9': ' minor nine', 'm6': ' minor six', '6': ' six',
    'dim': ' diminished', 'dim7': ' diminished seven',
    'm7b5': ' minor seven flat five', 'sus4': ' sus four',
    '7sus4': ' seven sus four', 'aug': ' augmented',
    'maj9': ' major nine', 'm11': ' minor eleven',
    '7#9': ' seven sharp nine',
    '7b9': ' seven flat nine', '7#11': ' seven sharp eleven',
    '7#9#11': ' seven sharp nine sharp eleven',
    '69': ' six nine', '6#11': ' six sharp eleven', 'm69': ' minor six nine', 'alt': ' altered',
    '13b9': ' thirteen flat nine', 'sus2': ' sus two',
    'add9': ' add nine', 'madd9': ' minor add nine',
    'mmaj7': ' minor major seven',
    'maj7#11': ' major seven sharp eleven', '7#5': ' seven sharp five',
    '7b5': ' seven flat five', '7b13': ' seven flat thirteen',
}


ROAD_SPOKEN = {
    'segno': "the sign. The D.S. comes back to this bar.",
    'coda': "the coda starts here.",
    'tocoda': "To Coda. On the way back, jump to the coda after this bar.",
    'fine': "Fine. On the way back, the tune ends at this bar.",
    'ds': "D.S. Back to the sign.",
    'ds_coda': "D.S. al Coda. Back to the sign, then take the coda.",
    'ds_fine': "D.S. al Fine. Back to the sign, and end at Fine.",
    'dc': "D.C. Back to the top.",
    'dc_coda': "D.C. al Coda. Back to the top, then take the coda.",
    'dc_fine': "D.C. al Fine. Back to the top, and end at Fine.",
}


def say_key(k):
    """'Bb', 'F#m', 'Eb minor' -> 'B flat', 'F sharp minor', 'E flat
    minor': a screen reader says 'Bb' as two letters."""
    k = str(k).strip()
    if not k:
        return k
    # "g flat", "f sharp minor": the spelled-out way the header takes too
    k = re.sub(r'\s+flat\b', 'b', k, flags=re.I)
    k = re.sub(r'\s+sharp\b', '#', k, flags=re.I)
    spoken = k[0].upper() + (' flat' if k[1:2] == 'b' else
                             ' sharp' if k[1:2] == '#' else '')
    rest = k[2:] if k[1:2] in ('b', '#') else k[1:]
    if rest.strip().lower() in ('m', 'min', 'minor', '-'):
        spoken += ' minor'
    elif rest.strip().lower() in ('maj', 'major'):
        spoken += ' major'
    return spoken


def say_quality(qual):
    """Any quality the compiler accepts, spoken: the table's own words
    first, else spelled out piece by piece ('13#11' -> 'thirteen sharp
    eleven') — a chord the page can print must never crash the voice."""
    if qual in QUAL:
        return QUAL[qual]
    words = {'maj': 'major', 'm': 'minor', 'dim': 'diminished',
             'aug': 'augmented', 'sus': 'sus', 'add': 'add',
             'alt': 'altered', '#': 'sharp', 'b': 'flat',
             '2': 'two', '4': 'four', '5': 'five', '6': 'six',
             '7': 'seven', '9': 'nine', '11': 'eleven',
             '13': 'thirteen'}
    out = []
    for tok in re.findall(r'maj|dim|aug|sus|add|alt|m|#|b|\d+', qual):
        out.append(words.get(tok, tok))
    if qual == '5':
        return ' five, no third'
    return (' ' + ' '.join(out)) if out else ''


# a transposing part hears its own written changes and keys, the ones
# its page prints (an alto had heard "B major seven" over Abmaj7)
_PART = {'tr': 0, 'foff': 0, 'fifths': 0, 'keys': None}

_MAJ = ['Cb', 'Gb', 'Db', 'Ab', 'Eb', 'Bb', 'F', 'C', 'G', 'D', 'A', 'E',
        'B', 'F#', 'C#']
_MIN = ['Ab', 'Eb', 'Bb', 'F', 'C', 'G', 'D', 'A', 'E', 'B', 'F#', 'C#',
        'G#', 'D#', 'A#']


def _written_key(k):
    if not _PART['tr']:
        return k
    cf, mode = chartc.parse_key(k)
    wf = cf + chartc.written_foff(_PART['foff'], cf)
    if not -7 <= wf <= 7:
        return k
    return _MIN[wf + 7] + 'm' if mode == 'minor' else _MAJ[wf + 7]


def say_chord(chord):
    if chord is None:
        return "no chord"
    if _PART['tr']:
        chord = chartc.transpose_chord(
            chord, _PART['tr'],
            chartc.written_foff(_PART['foff'], _PART['fifths']))
    step, alter, qual, bass = chord
    s = step + ACC[alter] + say_quality(qual)
    if bass:
        b = bass[0] + ACC[{'b': -1, '#': 1}.get(bass[1:], 0) if len(bass) > 1
                          else 0]
        s += " over " + b
    return s


def _solo_turn(texts, sec, tail):
    """Your solo, as the page has it: a turn among several soloists
    ("Solo, 2nd time", "Solo, bars 5 to 8") is said as that turn, never
    as the whole section."""
    turn = next((t[1] for t in texts if isinstance(t[1], str)
                 and t[1].lower().startswith('solo,')), None)
    if turn:
        return (f"You solo {turn[len('Solo, '):]}, over the changes; "
                "the others take the rest.")
    return f"You solo — {sec['bars']} {tail}"


def say_beat(beat):
    whole = int(beat)
    frac = beat - whole
    if abs(frac) < 1e-6:
        return f"beat {whole}"
    for f_, word in ((0.5, 'and'), (0.25, 'e'), (0.75, 'a'),
                     (1 / 3, 'trip'), (2 / 3, 'let')):
        if abs(frac - f_) < 0.02:
            return f"the {word} of {whole}"
    return f"beat {round(beat, 2)}"


def say_bar(bar):
    """One bar of (beat, chord) -> prose."""
    if len(bar) == 1:
        return say_chord(bar[0][1])
    first = say_chord(bar[0][1])
    rest = ", ".join(f"{say_chord(c)} at {say_beat(b)}" for b, c in bar[1:])
    return f"{first}, then {rest}"


def say_changes(sec):
    """A section's changes, endings spoken as their own sentences."""
    ends = sec.get('endings') or []
    if not ends:
        return "Changes: " + say_bars(sec['content'])
    ORD = {1: 'First', 2: 'Second', 3: 'Third', 4: 'Fourth',
           5: 'Fifth', 6: 'Sixth'}
    body = sec['body']
    bits = ["Changes: " + say_bars(sec['content'][:body])]
    pos = body
    for e in ends:
        said_ = " and ".join(ORD.get(x, str(x)).lower()
                             for x in e.get('nums', [e['num']]))
        bits.append(f"{said_[0].upper() + said_[1:]} ending: "
                    + say_bars(sec['content'][pos:pos + e['bars']]))
        pos += e['bars']
    return " ".join(bits)


def _say_run(bars):
    """Bars with runs of identical bars grouped."""
    out, i = [], 0
    while i < len(bars):
        j = i
        while j + 1 < len(bars) and bars[j + 1] == bars[i]:
            j += 1
        n = j - i + 1
        text = say_bar(bars[i])
        out.append(f"{text} for {n} bars" if n > 1 else text)
        i = j + 1
    return "; ".join(out)


def say_bars(bars):
    """A section's bars -> prose. A phrase of two to eight bars played
    again straight after is said once, with how many times: heard, a
    four-bar vamp read out four times over is a wall, not a chart."""
    out, i = [], 0
    n = len(bars)
    while i < n:
        best = (1, 1)                      # (phrase length, times)
        for p in range(2, 9):
            k = 1
            while i + (k + 1) * p <= n and \
                    bars[i + k * p:i + (k + 1) * p] == bars[i:i + p]:
                k += 1
            # a phrase of identical bars is a plain run, said that way
            if k >= 2 and p * k > best[0] * best[1] and \
                    len({str(b) for b in bars[i:i + p]}) > 1:
                best = (p, k)
        p, k = best
        if k >= 2:
            times = {2: "twice", 3: "three times"}.get(k, f"{k} times")
            out.append(f"{p} bars, played {times}: "
                       + _say_run(bars[i:i + p]))
            i += p * k
        else:
            j = i
            while j + 1 < n and bars[j + 1] == bars[i]:
                j += 1
            m = j - i + 1
            text = say_bar(bars[i])
            out.append(f"{text} for {m} bars" if m > 1 else text)
            i = j + 1
    return "; ".join(out) + "."


def section_heading(sec, start=None, form=False):
    """`start` is the section's first printed bar: marks inside it are
    said in printed bars, the numbers on the page (a meter change said
    'at bar 3' of its section, next to To Coda 'at bar 14')."""
    def at(bar):
        return (f"at bar {start + bar - 1}" if start is not None
                else f"at its bar {bar}")
    name = sec['name']
    h = f"Letter {name}" if len(name) == 1 and name.isupper() else \
        f"Bar-{name}" if name.isdigit() else name[:1].upper() + name[1:]
    bits = [h]
    if sec['label']:
        bits.append(f'"{sec["label"]}"')
    if sec.get('endings'):
        lens = [e['bars'] for e in sec['endings']]
        per = sec['body'] + lens[0]
        if len(set(lens)) == 1:
            bits.append(f"{per} bars a pass, with "
                        f"{len(lens)} endings")
        else:
            bits.append(f"{sec['body']} bars, then endings of "
                        + ", ".join(str(x) for x in lens[:-1])
                        + f" and {lens[-1]} bars")
    else:
        bits.append(chartc.n_of(sec["bars"], "bar"))
    if sec['feel']:
        bits.append(sec.get('feel_said') or sec['feel'])
    if sec['repeat']:
        bits.append(f"repeated, play {sec['repeat']} times")
    if sec['open']:
        bits.append("open")
    for bar, kind, val in sec.get('events', ()):
        if kind == 'meter':
            bits.append(f"in {val}" if bar == 1 else
                        f"the meter changes to {val} {at(bar)}")
        elif kind == 'key':
            kv = say_key(_written_key(val))
            bits.append(f"the key changes to {kv} here" if bar == 1 else
                        f"the key changes to {kv} {at(bar)}")
        elif kind == 'tempo' and form:
            # the form names every tempo change (a part says its own,
            # before its notes)
            bits.append(f"the tempo changes to {val} {at(bar)}")
        elif kind == 'fermata':
            # a hold is a road-map mark: a listener gets it nowhere else
            bits.append(f"a fermata, hold, on the last note {at(bar)}"
                        if bar > 0 else "a fermata on its last bar")
        elif kind == 'break':
            bits.append(f"a break {at(bar)}: the band hits the one "
                        "and stops")
        elif kind == 'fill':
            bits.append("a drum fill into the next section" if bar < 0
                        else f"a drum fill into the bar {at(bar + 1)[3:]}")
    return ", ".join(bits) + "."


def _kicks_said(arg, ps, sec=None):
    """A part's kicks as one sentence, its bars the page's numbers (ps
    is the section's first printed bar)."""
    hmap, gw = arg
    bits = []

    def kick_words(pat):
        if getattr(pat, 'held', False):
            w = "nothing new, the chord held from the bar before"
        else:
            said = [say_beat(b)
                    + (" short" if b in getattr(pat, 'short', ()) else "")
                    + (" accented" if b in getattr(pat, 'accent', ())
                       else "")
                    for b in pat]
            w = "kicks on " + (", ".join(said[:-1]) + " and "
                               + said[-1] if len(said) > 1
                               else said[0] if said else "nothing")
        if getattr(pat, 'cuts', ()):
            w += ", rests from " + " and ".join(
                say_beat(c) for c in sorted(pat.cuts))
        if getattr(pat, 'stop', False):
            w += ", the last one short, then stop"
        if getattr(pat, 'push', False):
            # held only where the page ties it (not round a repeat
            # to the top, never past the chart's end)
            w += (", the last one pushed, held into the next bar"
                  if getattr(pat, 'holds', True)
                  else ", the last one pushed")
        return w
    if None in hmap:
        bits.append("every bar " + kick_words(hmap[None]))
    # bars with the same kicks are said once, with their bars
    groups = {}
    for bar in sorted(k for k in hmap if k is not None):
        groups.setdefault(kick_words(hmap[bar]), []).append(bar + ps - 1)
    for words, bars_ in sorted(groups.items(), key=lambda g: g[1][0]):
        if len(bars_) == 1:
            who = f"bar {bars_[0]}"
        else:
            who = ("bars " + ", ".join(str(b) for b in bars_[:-1])
                   + f" and {bars_[-1]}")
        bits.append(f"{who}: {words}")
    if sec:
        rests = [k + ps for k in range(sec['bars'])
                 if chartc.in_break(sec, hmap, k)]
        if rests:
            # said in bar order, among the kicks
            first = [int(re.match(r'bars? (\d+)', x).group(1))
                     if re.match(r'bars? \d+', x) else 0 for x in bits]
            at = sum(1 for f_ in first if f_ < rests[0])
            bits.insert(at, ("bar " if len(rests) == 1 else "bars ")
                        + ", ".join(str(r) for r in rests)
                        + ": rest, the break")
    g = f' "{gw}"' if gw else ""
    return f"Kicks{g} — {'; '.join(bits)}"


def part_section(plan, label, chord_parts, figures=None):
    """One section of one player's part, as sentences."""
    sec = plan['sec']
    kind, arg = plan['content'][label]
    default_groove = label in plan['rhythm_labels']
    if kind == 'default':
        kind, arg = ('groove', '') if default_groove else ('tacet', None)
    if _PART['tr'] and _PART['keys']:
        # spelled in the key this section is in (a later key change had
        # spelled Abmaj7 against the opening B major: G double flat)
        _PART['fifths'] = chartc.key_at(_PART['keys'], plan['start'])[0]
    ps = plan['start'] + plan.get('spoken_off', 0)
    lines = [section_heading(sec, ps)]
    cuer, role = sec.get('_cuer'), sec.get('_cue_role')
    if sec.get('open') and cuer == label:
        lines.append("It goes round till you cue the band out: on the "
                     "last time round, " + chartc.CUE_SOUND[role] + ".")
    elif sec.get('open') and cuer:
        who = ('the drummer' if role == 'drums' else 'the singer'
               if role == 'voice' else f'the {cuer}')
        lines.append(f"It goes round till {who} cues it: listen for "
                     + chartc.CUE_SOUND[role] + ".")
    elif sec.get('open'):
        lines.append("It goes round till the bandleader cues it.")
    texts = sorted(plan['texts'][label], key=lambda t: t[0])
    shows_chords = (label in chord_parts or any(
        isinstance(t[1], str) and t[1].lower().startswith('solo')
        for t in texts)) and \
        label not in plan.get('percussion', ())

    for dbar, dbeat, mark, sub in sorted(plan.get('dyns',
                                                  {}).get(label, ())):
        word = {'pp': 'pianissimo', 'p': 'piano', 'mp': 'mezzo piano',
                'mf': 'mezzo forte', 'f': 'forte', 'ff': 'fortissimo',
                'sfz': 'sforzando', 'fp': 'forte-piano'}[mark]
        if sub:
            word = 'subito ' + word
        where = f"at bar {dbar}"
        if dbeat != 1.0:
            whole = int(dbeat)
            where += (f" on the and of {whole}" if dbeat != whole
                      else f" on beat {whole}")
        lines.append(f"Dynamic: {word} {where}.")
    if figures:
        for item in figures:
            if item.get('cue'):
                lines.append(f"The {item['src_label']}'s line prints "
                             "small here as a cue — not yours to play.")
                continue
            if item.get('soli'):
                lines.append(f"Your soli voice under the {item['soli']}, "
                             "voiced from the changes, written for you.")
            if item.get('src_label'):
                oct_ = chartc.octave_words(item.get('octaves', 0))
                oct_ += chartc.harmony_words(item.get('harm', 0))
                lines.append(f"You double the {item['src_label']}{oct_} "
                             "— the same line, written for you.")
            lo, hi = item['res']['bars']
            if item.get('page_bars'):
                lo = item['res']['at'] + item['res'].get('spoken_shift', 0)
                hi = lo + item['res']['bars'][1] - item['res']['bars'][0]
            words = {'strong-accent': 'marcato — short and fat',
                     'staccato': 'staccato', 'tenuto': 'tenuto — full value',
                     'accent': 'accented'}
            extra = (f" Every note {words[item['every']]}."
                     if item.get('every') else "")
            span = item['res']['bars'][1]
            pitch = ("written pitch, as your part reads"
                     if item.get('written') else "concert pitch")
            lines.append(
                (f"Your written figure, {chartc.n_of(span, 'bar')}, spoken at "
                 f"{pitch}:{extra}") if item.get('inline') else
                (f"Your line, {f'bar {lo}' if lo == hi else f'bars {lo} to {hi}'}, "
                 f"spoken at {pitch}:{extra}"))
            if item['res'].get('lyrics_text'):
                # the words as said, not as typed: no underscores,
                # phrase slashes or syllable hyphens read aloud
                def said(w):
                    w = re.sub(r'\s+-+\s+|(?<=\w)-(?=\w)', '', w)
                    return re.sub(r'\s+', ' ', w.replace('_', '')
                                  .replace('/', ' ')).strip()
                more = sorted((item['res'].get('verses_text') or {})
                              .items())
                if more:
                    # every verse said once whole, then each note says
                    # its word in every verse in turn
                    lines.append("Verse 1: " + said(
                        item['res']['lyrics_text']))
                    for v, w in more:
                        lines.append(f"Verse {v}: {said(w)}")
                    lines.append("Each note says verse 1's word, then "
                                 "each later verse's after a slash.")
                else:
                    lines.append("Words: "
                                 + said(item['res']['lyrics_text']))
            prose = chartdemo.say_range(item['res'], item['concert_fifths'],
                                        item['fall'],
                                        short=item.get('short', False),
                                        doit=item.get('doit', False),
                                        scoops=item.get('scoops'),
                                        fifths_at=item.get('fifths_at'),
                                        minor_at=item.get('minor_at'),
                                        chords_at=item.get('chords_at'))
            if item.get('inline'):
                # a written bar with nothing in it is still said: the
                # drum-fill bar of What The Elder's Said read "Your
                # written figure, 1 bar" and then nothing (2026-12-11)
                first = item['res']['at'] + \
                    item['res'].get('spoken_shift', 0)
                for b in range(first, first + span):
                    prose.setdefault(b, "rest, the whole bar.")
            for bar in sorted(prose):
                lines.append(f"Bar {bar}: {prose[bar]}")
        rest = sec['bars'] - sum(
            i['res']['n_units'] // i['res'].get('bar_ticks', chartdemo.BAR)
            for i in figures)
        if rest > 0 and kind == 'hits':
            # a lift beside kicks: the other bars are slashes and the
            # kicks, never rest (a medley's last bars had been said as
            # rest under printed slashes, 2026-12-02)
            lines.append(f"The other {rest} bars: "
                         + _kicks_said(arg, ps, sec)
                         + "; slashes everywhere else.")
        elif rest > 0:
            what = ("slashes with the changes" if kind == 'groove'
                    and shows_chords else
                    "slashes" if kind == 'groove' else "rest")
            lines.append(f"The other {rest} bars of the section: {what}.")
    elif kind == 'engraved':
        lo, hi, at = arg
        span = hi - lo + 1
        where = "all bars" if at == 1 and span == sec['bars'] else \
            f"from bar {at} of the section for {span} bars"
        lines.append(f"Your written line, {where} — engraved bars "
                     f"{lo} to {hi} of the source.")
        if at > 1:
            lines.append(f"Bars 1 to {at - 1}: rest.")
        if at - 1 + span < sec['bars']:
            lines.append(f"Bars {at + span} to {sec['bars']}: rest.")
    elif kind == 'hits':
        lines.append(_kicks_said(arg, ps, sec)
                     + "; slashes everywhere else.")
        enter = plan.get('enters', {}).get(label)
        if enter:
            lines.append(f"You come in at bar {enter}; rest before that.")
    elif kind == 'groove':
        is_solo = any(isinstance(t[1], str)
                      and t[1].lower().startswith('solo')
                      for t in texts)
        if is_solo and not arg:
            lines.append(_solo_turn(texts, sec,
                                    "bars of slashes over the changes."))
        else:
            g = f'Groove, "{arg}"' if arg else "Groove"
            what = ("slashes with the changes" if shows_chords
                    else "slashes")
            enter = plan.get('enters', {}).get(label)
            if enter:
                lines.append(f"Bars 1 to {enter - 1}: rest. {g} from "
                             f"bar {enter} — {what}.")
            else:
                lines.append(f"{g} — {what}.")
    elif any(isinstance(t[1], str) and t[1].lower().startswith('solo')
             for t in texts):
        lines.append(_solo_turn(texts, sec,
                                "bars over the changes, nothing written "
                                "out."))
    else:
        lines.append("Rest until the last time round, then the cue."
                     if sec.get('open') and sec.get('_cuer') == label
                     else f"Tacet — {sec['bars']} bars rest.")

    for ref in plan.get('lifts', {}).get(label, ()):
        span = ref['hi'] - ref['lo'] + 1
        at = ref['at'] - plan['start'] + 1
        lines.append(f"Figure at bar {at}, {span} bars — written bars "
                     f"{ref['lo']} to {ref['hi']} of '{ref['part']}', "
                     "lifted exactly from "
                     f"{os.path.basename(ref['file'])}.")
    if shows_chords:
        lines.append(say_changes(sec))
    roads = 0
    for bar, text in texts:
        # the printed bar, the number on the page and in the notes above
        # (a sign said "at bar 1" of letter A sent the player to bar 1)
        printed = bar + ps - 1
        if isinstance(text, tuple) and text[0] == 'road':
            # the road map is said before the music: "the sign" after
            # the notes it marks sends a reader back too late
            lines.insert(1 + roads, f"At bar {printed}: "
                         f"{ROAD_SPOKEN[text[1]]}")
            roads += 1
            continue
        # what the page asks for is said before the notes, the way a
        # player reads a mark before playing under it (the mute had
        # come after the whole section's notes)
        if isinstance(text, tuple) and text[0] == 'tempo':
            lines.insert(1 + roads, f"At bar {printed}: tempo changes to "
                         f"{text[1]}.")
        else:
            # a technique word says what it means, for anyone who has
            # never held a bow
            said = f'"{text}"' + TECHNIQUE_SAID.get(
                str(text).strip().lower(), "")
            lines.insert(1 + roads, f'At bar {printed}: {said}.'
                         if bar > 1 else f'Marked: {said}.')
        roads += 1
    # hairpins: printed under the staff, said with their bars
    for wtype, wa, wb, *wbeat in plan.get('wedges', {}).get(label, ()):
        word = 'crescendo' if wtype.startswith('cresc') else 'diminuendo'
        a_, b_ = wa + ps - 1, wb + ps - 1
        if wbeat:
            def _bw(x):
                w_, f_ = int(x), round(x - int(x), 3)
                return {0: f"beat {w_}", 0.25: f"the e of {w_}",
                        0.5: f"the and of {w_}",
                        0.75: f"the a of {w_}"}.get(f_, f"beat {x:g}")
            lines.insert(1 + roads, f"{word.capitalize()} from "
                         f"{_bw(wbeat[0])} in bar {a_} to {_bw(wbeat[1])}"
                         + ("." if a_ == b_ else f" in bar {b_}."))
        else:
            lines.insert(1 + roads, f"{word.capitalize()} "
                         + (f"through bar {a_}." if a_ == b_ else
                            f"from bar {a_} to bar {b_}."))
        roads += 1
    return ("\n".join(lines) if figures else " ".join(lines))


TECHNIQUE_SAID = {"arco": ", with the bow", "pizz.": ", plucked",
                  "pizz": ", plucked", "con sord.": ", with the mute",
                  "senza sord.": ", mute off", "sul pont.": ", bow near "
                  "the bridge", "sul tasto": ", bow over the fingerboard"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('chart')
    ap.add_argument('--part', help='a band part label, e.g. "alto 1"')
    ap.add_argument('--section', help='read just this section')
    ap.add_argument('--bars', choices=('daw', 'page'), default='daw',
                    help="daw says your DAW's bar numbers, count-in "
                         "included; page says the printed page's")
    a = ap.parse_args()
    chartc.SPOKEN = a.bars

    chart = chartc.parse_chart(a.chart)
    hdr = chart['header']
    band = chart['band']
    groups = chartc.resolve_groups(band, chart.get('groups'))
    labels = [b['label'] for b in band]
    chartc.resolve_trades(chart, band, groups)
    plans, total = chartc.build_plans(chart, band, groups, labels)
    chartc.road_cues(plans, band, labels, None)   # who cues, where cuts go
    chartc.push_plan(plans, labels)     # where each push really ties
    # marks are said in the same numbers as the notes, the page's or
    # the DAW's: a mark had been said 60 bars early (2026-12-02)
    for p_ in plans:
        p_['spoken_off'] = chartc.spoken_shift(hdr)
    findings = chartdemo.Findings()
    meter = chartc.parse_meter(hdr.get('meter', '4/4'))
    resolved, horn_of, key = chartc.resolve_demo(chart, plans, band, labels,
                                                 a.chart, findings, meter)
    chartc.build_pickup(chart, groups, labels, horn_of, key, meter,
                        findings)
    for l in labels:
        h = horn_of.get(l) or {}
        # a part's read-aloud says the notes the way its page and its
        # braille print them: a trumpet hears its written C, not the
        # concert B flat (the score read-aloud stays at concert)
        written = bool(a.part) and h.get('transpose') and \
            h.get('clef') != 'percussion'
        for item in resolved[l]:
            if a.bars == 'page':
                # the printed numbers, everywhere this part is said
                item['res']['spoken_shift'] = \
                    chartc.page_offset(hdr) or 0
                item['page_bars'] = True
            item['concert_fifths'] = chartc.key_at(
                chart.get('keys') or [(1, key)], item['res']['at'])[0]
            item['fifths_at'] = (lambda b, k=chart.get('keys') or
                                 [(1, key)]: chartc.key_at(k, b)[0])
            if written:
                tr, foff = h['transpose'], h['foff']
                res = item['res']
                item['res'] = dict(res, spell_tr=tr, timeline=[
                    (st, en, [p + tr if isinstance(p, int) else p
                              for p in ps])
                    for st, en, ps in res['timeline']])
                cf = item['concert_fifths']
                item['concert_fifths'] = cf + chartc.written_foff(foff, cf)
                item['fifths_at'] = (
                    lambda b, f=item['fifths_at'], foff=foff:
                    f(b) + chartc.written_foff(foff, f(b)))
                item['written'] = True
            item['minor_at'], item['chords_at'] = chartc.spelling_hints(
                chart, key)
    chord_parts = {l for l in labels
                   if l in groups['rhythm'] and
                   'drum' not in next(b for b in band
                                      if b['label'] == l)['instrument'].lower()}
    percussion = {l for l in labels
                  if 'drum' in next(b for b in band
                                    if b['label'] == l)['instrument'].lower()}
    for plan in plans:
        plan['rhythm_labels'] = groups['rhythm']
        plan['percussion'] = percussion

    out = []
    title = hdr.get('title', 'Untitled')
    if a.section:
        names = [pl['sec']['name'] for pl in plans]
        if a.section.lower() not in [n.lower() for n in names]:
            sys.exit(f'chart: no section called "{a.section}". '
                     f'Sections: {", ".join(dict.fromkeys(names))}.')

    if a.part:
        want = a.part.lower().strip()
        low = {l.lower(): l for l in labels}
        label = low.get(want)
        if label is None:
            # the band's nicknames work here as on the band line
            # ("bone" for the trombone), then the instrument, then a
            # near spelling
            inst = chartc.canonical_instrument(want)
            hits = [l for l in labels if chartc.canonical_instrument(
                next(b for b in band if b['label'] == l)['instrument'])
                == inst]
            if len(hits) == 1:
                label = hits[0]
        if label is None:
            import difflib
            near = difflib.get_close_matches(want, list(low), n=1,
                                             cutoff=0.6)
            sys.exit(f'chart: no band part called "{a.part}"'
                     + (f' — did you mean {low[near[0]]}?' if near else
                        '.') + f' Parts: {", ".join(labels)}.')
        h_ = horn_of.get(label) or {}
        _PART.update(tr=0)
        if h_.get('transpose') and h_.get('clef') != 'percussion':
            _PART.update(tr=h_['transpose'], foff=h_['foff'],
                         fifths=key[0],
                         keys=chart.get('keys') or [(1, key)])
        kind = chartc.part_kind(next(
            ('bass' if b.get('_by_feel') else b['instrument']
             for b in band if b['label'] == label), ''))
        out.append(f"{title} — the {label} part"
                   + (f", {kind}" if kind else "") + ". "
                   f"{len(plans)} {'section' if len(plans) == 1 else 'sections'}, "
                   f"{total} bars.")
        poff = chartc.page_offset(hdr) or 0
        if poff and a.bars == 'page':
            out.append(f"Bar numbers here are the printed page's, from "
                       f"{poff + 1}, the way the demo counts.")
        elif int(hdr.get('countin', 0)):
            out.append("Bar numbers here are the printed page's, from "
                       "one." if a.bars == 'page' else
                       "Bar numbers here are your DAW's, count-in "
                       "included. The printed page starts at one.")
        if chart['pickup']:
            pk = chart['pickup']
            t = "; ".join(f'"{x}"' for x in pk['texts'])
            beats = pk['beats']
            line = (f"Pickup, {beats:g} beat{'' if beats == 1 else 's'}"
                    + (f", marked {t}" if t else ""))
            mine = chart.get('_pickup_said', {}).get(label)
            if mine:
                h_ = horn_of.get(label) or {}
                mine = mine[1] if (h_.get('transpose') and h_.get(
                    'clef') != 'percussion') else mine[0]
            out.append(line + (f". You play it: {mine}" if mine
                               else ". You rest.") )
        for plan in plans:
            if a.section and plan['sec']['name'].lower() != a.section.lower():
                continue
            figures = [i for i in resolved[label] if i['plan'] is plan]
            out.append(part_section(plan, label, chord_parts, figures))
    else:
        bits = [title]
        if hdr.get('composer'):
            bits.append("by " + hdr['composer'])
        if hdr.get('key'):
            bits.append("in " + say_key(hdr['key']))
        if hdr.get('meter'):
            bits.append(hdr['meter'].strip() + " time")
        tempo = str(hdr.get('tempo', '')).strip()
        if hdr.get('feel'):
            bits.append(hdr['feel'] + (f" at {tempo}" if tempo.isdigit()
                                       else ""))
        elif tempo.isdigit():
            bits.append(f"at {tempo}")
        elif tempo:
            bits.append(tempo)       # tempo words, said as written
        out.append(", ".join(bits) +
                   f". {len(band)} {'part' if len(band) == 1 else 'parts'}, "
                   f"{len(plans)} "
                   f"{'section' if len(plans) == 1 else 'sections'}, "
                   f"{total} bars" +
                   (", plus a pickup." if chart['pickup'] else "."))
        roles = [chartc.canonical_instrument(b['instrument']) for b in band]
        if chartc.choir_word(hdr.get('choir')) and all(
                roles.count(r_) == 1 for r_ in chartc.CHOIR_ROLES):
            # the page's layout, said once; every voice is still read
            # (and printed, and brailled) on its own
            out.append("The score prints the choir on two staves: soprano "
                       "and alto on the upper, tenor and bass on the "
                       "lower. Each voice's own part reads alone.")
        for plan in plans:
            if a.section and plan['sec']['name'].lower() != a.section.lower():
                continue
            sec = plan['sec']
            # the road map belongs in the form: where the sign, the To
            # Coda and the D.S. sit, in printed bars
            road = sorted({(b_, t_[1]) for lab in plan['texts']
                           for b_, t_ in plan['texts'][lab]
                           if isinstance(t_, tuple) and t_[0] == 'road'})
            ps = plan['start'] + plan.get('spoken_off', 0)
            out.append(section_heading(sec, ps, form=True)
                       + " " + say_changes(sec) +
                       "".join(f" At bar {b_ + ps - 1}: "
                               f"{ROAD_SPOKEN[k_][0].upper()}"
                               f"{ROAD_SPOKEN[k_][1:]}" for b_, k_ in road))

    # One write. A screen reader restarts on every write, so the whole
    # answer lands at once.
    sys.stdout.write("\n\n".join(out) + "\n")


if __name__ == '__main__':
    main()
