#!/usr/bin/env python3
"""chartnew — interview a starter chart into existence.

    chart.py "My Tune.chart" new --demo horns.mid

One question at a time, every question stating its default (a screen
reader user must never have to answer something to discover what it was
set to). The demo is scanned first, so the interview already knows each
track's name, note count and range — and it proposes the octave
correction by evidence: a track sitting above its instrument's sounding
range is a recording convention, not a voicing.

The scaffold it writes is annotated with each part's activity map — who
plays which bars — because that is the first thing a writer wants to
know when carving sections.
"""
import os
import re
import sys

import chartc
import chartdemo
from chartedit import ask, say

NAMES = ["C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B"]
MAJOR_BY_FIFTHS = ["Cb", "Gb", "Db", "Ab", "Eb", "Bb", "F", "C",
                   "G", "D", "A", "E", "B", "F#", "C#"]
MINOR_BY_FIFTHS = ["Ab", "Eb", "Bb", "F", "C", "G", "D", "A",
                   "E", "B", "F#", "C#", "G#", "D#", "A#"]


def key_name(fifths, minor):
    """A demo's key signature event, said the way the header takes it."""
    if not -7 <= fifths <= 7:
        return "C"
    if minor:
        return f"{MINOR_BY_FIFTHS[fifths + 7]} minor"
    return MAJOR_BY_FIFTHS[fifths + 7]


def compound(meter):
    """6/8, 9/8, 12/8: the tempo a drummer is given is the dotted
    quarter — the same test the compiler uses when it prints one."""
    return meter[1] == 8 and meter[0] % 3 == 0


def track_instrument(name):
    """A track already named for its instrument ("trumpet", "bone",
    "kit") offers that as the answer, so Enter is enough."""
    if not name:
        return ""
    # "Trumpet in B♭" as Sibelius and Dorico export it
    name = name.replace("♭", "b").replace("♯", "#")
    name = re.sub(r"saxophone", "sax", name, flags=re.I)
    inst = chartc.canonical_instrument(name)
    if inst in chartc.HORNS:
        return inst
    # "Trumpet 1", "tenor sax 2": the name with its chair number off
    bare = chartc.canonical_instrument(re.sub(r"\s*\d+$", "", name))
    return bare if bare in chartc.HORNS else ""


# a DAW names a track after the plugin on it as often as after the
# player: "Pianoteq 9", "Superior Drummer 3", "VB3". These say who it is.
PLUGIN_HINTS = [
    (r"pianoteq|keyscape|ivory|grandeur|noire|una corda|steinway|"
     r"bosendorfer|b.sendorfer|cfx|modern d|piano", "piano"),
    (r"superior drummer|ezdrummer|\bezd\b|\bssd\b|\bbfd\b|"
     r"addictive drums|\bad2\b|getgood|drum|\bkit\b", "drums"),
    (r"\bb-?3\b|hammond|\bvb-?3|leslie|setbfree|organ", "organ"),
    (r"rhodes|scarbee mark|mark ?i\b|lounge lizard|suitcase|"
     r"electric piano|\bep\b", "electric piano"),
    # which bass and which guitar, when the track or the plugin's
    # preset says it (his ask, 2026-11-06): "Modo Bass 5-String",
    # "Trilian 6 string", "7-string gtr", "Baritone"
    (r"(5|five)[ -]?str(ing)?\b", "five-string bass"),
    (r"(6|six)[ -]?str(ing)? ?bass", "six-string bass"),
    (r"(4|four)[ -]?str(ing)? ?bass", "four-string bass"),
    (r"(7|seven)[ -]?str(ing)?\b", "seven-string guitar"),
    (r"bari(tone)? ?(guitar|gtr)|(guitar|gtr) ?bari", "baritone guitar"),
    (r"acoustic ?(guitar|gtr)|nylon|steel ?string|classical guitar",
     "acoustic guitar"),
    (r"trilian|modo ?bass|\bbass\b", "bass"),
    (r"guitar|\bgtr\b", "guitar"),
    (r"vocal|\bvox\b|voice|singer", "voice"),
]


# what a DAW calls a track nobody named: it says nothing about who
# plays it (Logic's "Classic Electric Piano" sat on a drums.mid)
DAW_DEFAULT_NAMES = re.compile(
    r"^(classic electric piano|software instrument|inst(rument)? ?\d*|"
    r"midi ?\d*|track ?\d*|untitled|new track|audio ?\d*|"
    r"sequenced by.*|copyright.*|)$")

# General MIDI's kit: kick, snare, hats, cymbals and toms
_KIT = {'kick': {35, 36}, 'snare': {37, 38, 39, 40},
        'hat': {42, 44, 46}, 'cymbal': {49, 51, 52, 53, 55, 57, 59},
        'tom': {41, 43, 45, 47, 48, 50}}


def kit_like(notes):
    """A drum kit by its notes: on channel 10, or kick and snare with
    hats or cymbals making up nearly everything played."""
    if not notes:
        return False
    if all(getattr(n, "chan", None) == 9 for n in notes):
        return True
    ps = [n.pitch for n in notes]
    every = set().union(*_KIT.values())
    pieces = {k for k, v in _KIT.items() if v & set(ps)}
    # a kit plays pieces together (kick under the hat); a bari or bass
    # line in the same low numbers plays one note at a time
    ons = {}
    for n in notes:
        ons.setdefault(n.on, set()).add(n.pitch)
    together = sum(len(v) > 1 for v in ons.values()) / len(ons)
    return bool({'kick', 'snare'} <= pieces
                and pieces & {'hat', 'cymbal'}
                and together >= 0.15
                and sum(p in every for p in ps) >= 0.85 * len(ps))


def by_what_was_played(notes):
    """No name says who: the notes do. Chords are a piano, a low line
    a bass, any other line the piano too (it prints every range)."""
    if not notes:
        return ""
    if kit_like(notes):
        return "drums"
    ons = {}
    for n in notes:
        ons.setdefault(n.on, []).append(n.pitch)
    stacked = sum(len(v) > 1 for v in ons.values()) / len(ons)
    if stacked >= 0.25:
        return "piano"
    ps = sorted(n.pitch for n in notes)
    return "bass" if ps[len(ps) // 2] < 52 else "piano"


def guess_instrument(track_name, file_name="", notes=()):
    """The best first answer for a track: its own name, a plugin it is
    named after, channel 10 or a kit's notes, the demo file's own name
    ("it takes faith piano.MID"), then what was played. A DAW's default
    track name counts for nothing, and a kit played under another
    instrument's name is still a kit."""
    name = (track_name or "").strip()
    if DAW_DEFAULT_NAMES.match(name.lower()):
        name = ""
    kit = kit_like(notes)

    def from_text(text):
        low = text.lower()
        got = track_instrument(text)
        if got:
            return got
        # "horns - alto", "sax tenor": with a horn word, a bare alto,
        # tenor or soprano is the saxophone, not the singer
        if re.search(r"\bhorns?\b|\bsax", low):
            for w in ("soprano", "alto", "tenor", "baritone", "bari"):
                if re.search(r"\b%s\b" % w, low):
                    return chartc.canonical_instrument(w + " sax")
        for pat, inst in PLUGIN_HINTS:
            if re.search(pat, low):
                return inst
        # an old file's name cut to eight letters: "Vibraphon",
        # "Marimba " — the start of a General MIDI name, five letters
        # or more, is that instrument (2026-12-11, IE4CHAN.MID's
        # vibraphone had come out a piano)
        import instruments
        for w in re.findall(r"[a-z]{5,}", low):
            for spec in instruments.GM.values():
                gm = spec[0].lower()
                if gm != w and gm.startswith(w):
                    got = track_instrument(spec[0])
                    if got:
                        return got
        # the file's last words: "my tune trumpet.mid"
        words = re.sub(r"[_\-.]+", " ", low).split()
        for k in (2, 1):
            if len(words) >= k:
                got = track_instrument(" ".join(words[-k:]))
                if got:
                    return got
        return ""
    got = from_text(name) if name else ""
    if kit and got != "drums":
        return "drums"
    if got:
        return got
    got = from_text(file_name or "")
    if got and (got == "drums") == kit:
        return got
    return by_what_was_played(notes) or got


def common_title(paths):
    """'it takes faith drums.MID' + 'it takes faith piano.MID' -> 'it
    takes faith': the words every demo's name starts with."""
    stems = [os.path.splitext(os.path.basename(p))[0] for p in paths]
    if len(stems) == 1:
        return stems[0]
    split = [re.split(r"(\s+|_|-)", s) for s in stems]
    out = []
    for parts in zip(*split):
        if len({w.lower() for w in parts}) != 1:
            break
        out.append(parts[0])
    return "".join(out).strip(" _-") or stems[0]


def pname(p):
    return f"{NAMES[p % 12]}{p // 12 - 1}"


def sniff_octave(pitches, rng):
    """Propose an octave shift when the played register disagrees with
    the instrument's sounding range — the voicing-stack lesson."""
    lo, hi = rng
    for shift in (0, -1, 1):
        inside = sum(1 for p in pitches if lo <= p + 12 * shift <= hi)
        if inside >= len(pitches) * 0.9:
            return shift
    return 0


def spans(notes, barof):
    """Bar spans of activity, in the demo's own bar numbers. `barof`
    maps a tick to a bar, so mixed-meter demos count their bars right."""
    bars = sorted({barof(n.on) for n in notes})
    runs = []
    for b in bars:
        if runs and b - runs[-1][1] <= 1:
            runs[-1][1] = b
        else:
            runs.append([b, b])
    return ", ".join(f"{a}-{b}" if a != b else str(a) for a, b in runs)


SAX_BY_DEFAULT = {"alto": "alto sax", "tenor": "tenor sax",
                  # on a band list "bell" is the cowbell; "bells", plural,
                  # stays the glockenspiel, like every band room says it
                  "bell": "cowbell"}


def band_from_words(text):
    """'trumpet, 2 tenors, piano, bass and drums' -> [(label, inst)],
    each instrument by the name the band table knows, repeated chairs
    numbered (tenor 1, tenor 2). Unknown words come back separately."""
    wanted, unknown = [], []
    band_from_words.saxed = False
    band_from_words.belled = False
    text = re.sub(r"\band\b", ",", text)
    for raw in text.split(","):
        w = raw.strip().lower()
        if not w:
            continue
        m = re.match(r"^(\d+|two|three|four|five)\s+(.+)$", w)
        n = 1
        if m:
            n = {"two": 2, "three": 3, "four": 4, "five": 5}.get(
                m.group(1)) or int(m.group(1))
            w = m.group(2)
        inst = chartc.canonical_instrument(w)
        if inst not in chartc.HORNS and w.endswith("s"):
            inst = chartc.canonical_instrument(w[:-1])   # "trumpets"
        # on a band list a bare alto or tenor is the sax; the singer is
        # "alto voice" (said once, below)
        # plurals only for the saxes ("2 tenors"); "bells" is its own
        # instrument, the glockenspiel
        bare = w[:-1] if w.endswith("s") and w[:-1] in ("alto", "tenor") \
            else w
        if inst not in chartc.HORNS and bare in SAX_BY_DEFAULT:
            inst = SAX_BY_DEFAULT[bare]
            if bare == "bell":
                band_from_words.belled = True
            else:
                band_from_words.saxed = True
        if inst not in chartc.HORNS:
            unknown.append(raw.strip())
            continue
        # the label is the writer's own word ("bass", "tenor"), the
        # instrument the table's name for it
        word = bare if bare in SAX_BY_DEFAULT else (
            w[:-1] if w.endswith("s") and chartc.canonical_instrument(
                w) not in chartc.HORNS else w)
        # a bare "bass" stays bare: the chart's feel picks upright or
        # electric when it compiles
        wanted += [(word, 'bass' if word == 'bass' else inst)] * n
    band, seen, count = [], {}, {}
    for word, _ in wanted:
        seen[word] = seen.get(word, 0) + 1
    for word, inst in wanted:
        count[word] = count.get(word, 0) + 1
        label = word if seen[word] == 1 else f"{word} {count[word]}"
        band.append((label, inst))
    return band, unknown


def ask_until(prompt, default, check, help_):
    """Ask, and ask again until the answer reads, saying what's wanted;
    with no more answers coming, the default."""
    while True:
        got = ask(prompt, default)
        try:
            check(got)
            return got
        except (SystemExit, ValueError):
            say(f"'{got}' doesn't read as that. {help_}.")
            if ask.eof:
                return default
            if got == default:
                # the offered answer itself failed: never offer it again
                default = ""
                try:
                    check(default)
                except (SystemExit, ValueError):
                    pass
                else:
                    return default


def interview_no_demo(out_path, composer='', cfg=None):
    """No demo yet: the header, then the band by name. The roadmap
    conversation writes the sections from here; the lines can come
    later, played or spoken."""
    title = ask("Title", os.path.splitext(os.path.basename(out_path))[0])
    composer = ask("Composer", composer)
    # a wrong answer asks again; it never ends the conversation
    key = ask_until("Key, like Eb minor or F", "C", chartc.parse_key,
                    "A key is a note name and maybe minor: F, Bb, "
                    "Eb minor, F sharp")
    meter_txt = ask_until("Meter, like 4/4 or 3/4 or 6/8", "4/4",
                          chartc.parse_meter,
                          "A meter is two numbers, like 4/4, 3/4, 6/8 "
                          "or 5/4")
    meter = chartc.parse_meter(meter_txt)
    tempo = ask_until("Tempo" + (", dotted quarter to the beat"
                                 if compound(meter) else ""), "120",
                      lambda t: float(t) if 20 <= float(t) <= 400
                      else chartc.fail("tempo out of range"),
                      "A tempo is a number of beats a minute, like 120")
    band = []
    while not band:
        words = ask("Who's in the band? Like: trumpet, tenor, piano, "
                    "bass, drums. Nicknames work, and '2 trumpets'",
                    "piano, bass, drums")
        band, unknown = band_from_words(words)
        if band_from_words.saxed:
            say("Alto and tenor read as saxes; say 'alto voice' or "
                "'tenor voice' for a singer.")
        if band_from_words.belled:
            say("The bell is the cowbell; say 'bells' for the "
                "glockenspiel.")
        if unknown:
            say("I don't have " + ", ".join(unknown) + " in the band "
                "table yet, so they're left out.")
        if not band and ask.eof:
            sys.exit("chart: no band named, no chart written.")
    say("The band: " + ", ".join(label for label, _ in band) + ".")
    lines = [f"title: {title}"]
    if composer:
        lines.append(f"composer: {composer}")
    lines += [f"key: {key}", f"meter: {meter[0]}/{meter[1]}",
              f"tempo: {tempo}", "", "band:"]
    for label, inst in band:
        lines.append(f"  {label}" + (f" = {inst}" if label != inst
                                     else ""))
    with open(out_path, 'w', encoding='utf-8') as f:
        f.write("\n".join(lines) + "\n")
    name = os.path.basename(out_path)
    # the conversation carries straight on to the tune itself (the
    # app's New chart and the command line's new both do), so this
    # never says "go and run another command"
    say(f"Wrote {name}: the band, {len(band)} "
        f"{'part' if len(band) == 1 else 'parts'}. Now the tune.")


def interview(out_path, demo_path, composer='', cfg=None):
    """demo_path is one MIDI file or several — a DAW often exports one
    file per instrument, and they all belong to one chart."""
    cfg = cfg or {}
    extra = []
    if isinstance(demo_path, (list, tuple)):
        demo_path, extra = (list(demo_path) + [None])[0], list(demo_path[1:])
    if os.path.exists(out_path):
        sys.exit(f"chart: {out_path} already exists — I will not write "
                 "over a chart. Pick a new name.")
    while not demo_path:
        demo_path = ask("Which MIDI file is the demo? Enter for none: "
                        "you describe the tune and name the band").strip()
        if not demo_path or demo_path.lower() in ("none", "no", "n"):
            return interview_no_demo(out_path, composer, cfg)
        found = demo_path if os.path.exists(demo_path) else None
        if not found and cfg.get('midi'):
            cand = os.path.join(os.path.expanduser(cfg['midi']), demo_path)
            found = cand if os.path.exists(cand) else None
        if not found:
            # a wrong answer re-asks; it never ends the conversation
            say(f"No MIDI file called '{demo_path}' here. Give its full "
                "path, or press Enter for no demo.")
            if ask.eof:
                sys.exit("chart: no demo and no answer — nothing written.")
            demo_path = ""
    # a bare filename looks in the midi folder — the settings desk's
    # 'midi' is where his DAW exports land
    if demo_path and not os.path.exists(demo_path) and \
            cfg.get('midi'):
        cand = os.path.join(os.path.expanduser(cfg['midi']), demo_path)
        if os.path.exists(cand):
            demo_path = cand
    if not demo_path or not os.path.exists(demo_path):
        sys.exit("chart: the interview starts from a demo MIDI and that "
                 "one is not there. Export it, then come back.")

    def found_or_midi_folder(p):
        if os.path.exists(p) or not cfg.get('midi'):
            return p
        cand = os.path.join(os.path.expanduser(cfg['midi']), p)
        return cand if os.path.exists(cand) else p
    extra = [found_or_midi_folder(p) for p in extra]
    for p in extra:
        if not os.path.exists(p):
            sys.exit(f"chart: no MIDI file at '{p}' — nothing written.")
    files = [demo_path] + extra
    # the header's demo is the file with the most tracks; every other
    # file is named on its own band line, so it gives one part
    demos = {f: chartdemo.load_demo(f) for f in files}
    files.sort(key=lambda f: -len(demos[f].tracks))
    demo_path = files[0]
    dm = demos[demo_path]
    # (file, track index, name, notes); a single-track file from the
    # second file on is one part, whatever its tracks are called
    tracks = []
    for f in files:
        d = demos[f]
        for ti in sorted(d.tracks):
            tracks.append((f, ti, d.names.get(ti, f"track {ti}"),
                           d.tracks[ti]))
    tracks = [t for t in tracks if t[3]]
    if not tracks:
        # a tempo map or a markers-only export: nothing was played
        sys.exit(f"chart: {os.path.basename(demo_path)} has no notes in "
                 "it, only timing (a tempo map or markers), so there is "
                 "nothing to chart. Export the MIDI parts and bring "
                 "those in; the tempo map can ride along as a second "
                 "file.")
    if len(files) == 1:
        say(f"Read it: {len(tracks)} playing track(s) in "
            f"{os.path.basename(demo_path)}.")
    else:
        say(f"Read {len(files)} demo files, {len(tracks)} playing "
            "track(s) in all: " + ", ".join(
                os.path.basename(f) for f in files) + ".")

    # tempo and count-in read from the file, offered as defaults
    import analyze
    mid = analyze.parse_midi(demo_path)
    ex = analyze.extract(mid)
    quarter_bpm = None
    if ex["tempos"]:
        quarter_bpm = 60_000_000 / ex["tempos"][0][1]
    key_default = "C"
    key_said = "Key, like Eb minor or F"
    if ex["keysigs"]:
        _, sf, mi = ex["keysigs"][0]
        key_default = key_name(sf, mi)
    else:
        # no key in the file: guess from what the pitched parts play
        # (drums say nothing about a key), spelled the way a horn
        # section reads it — Gb, not F#
        pitched = [n for f, _, nm, ns in tracks
                   if guess_instrument(nm, os.path.basename(f), ns)
                   not in ("drums", "percussion")
                   for n in ns]
        if pitched:
            guess = analyze.estimate_key(pitched)[0][0]
            guess = {"F# major": "Gb major", "C# major": "Db major",
                     "B major": "B major"}.get(guess, guess)
            key_default = guess.replace(" major", "")
            key_said = ("Key, like Eb minor or F. The file doesn't say; "
                        "this is my guess from the notes")
    ts_default = "4/4"
    if ex["timesigs"]:
        _, tn, td = ex["timesigs"][0]
        ts_default = f"{tn}/{td}"

    title = ask("Title", os.path.splitext(os.path.basename(out_path))[0])
    composer = ask("Composer", composer)
    # a wrong answer asks again; it never ends the conversation (it
    # used to: one typo at the meter lost every answer before it)
    key = ask_until(key_said, key_default, chartc.parse_key,
                    "A key is a note name and maybe minor: F, Bb, "
                    "Eb minor, F sharp")
    meter_txt = ask_until("Meter, like 4/4 or 3/4 or 6/8", ts_default,
                          chartc.parse_meter,
                          "A meter is two numbers, like 4/4, 3/4, 6/8 "
                          "or 5/4")
    meter = chartc.parse_meter(meter_txt)
    # a demo whose own map changes meter counts its bars by that map;
    # otherwise the answered meter rules, uniform
    meter_events = []
    if dm.mixed_meter():
        seen = None
        for b in range(1, dm.bar_of(max(n.off or n.on
                                        for ns in dm.tracks.values()
                                        for n in ns)) + 1):
            mo = dm.meter_of(b)
            if mo != seen:
                if seen is not None:
                    meter_events.append((b, mo))
                seen = mo
        say("The demo changes meter: " +
            "; ".join(f"bar {b} goes to {n}/{d}"
                      for b, (n, d) in meter_events) +
            ". I will write those into the chart.")
        rawbar = dm.bar_of
    else:
        bar_ticks = dm.division * 4 * meter[0] // meter[1]
        rawbar = lambda tick: int(tick // bar_ticks) + 1
    # an attack played a hair ahead of the barline belongs to the bar it
    # aims at — the same eighth-of-a-beat slack the extractor allows
    slack = dm.division // 8
    barof = lambda tick: rawbar(tick + slack)
    def barof_for(f):
        """Each file's own ticks to the shared bar grid (files from one
        session share the grid, not always the ticks per beat)."""
        if f == demo_path:
            return barof
        d = demos[f]
        bt = d.division * 4 * meter[0] // meter[1]
        sl = d.division // 8
        return lambda tick: int((tick + sl) // bt) + 1
    first_bar = min(barof_for(f)(n.on)
                    for f, _, _, ns in tracks for n in ns)
    # the file's own evidence first; his standing countin setting
    # speaks only when the file says nothing
    countin_default = "1" if first_bar > 1 else \
        (cfg.get('countin') or "0")
    tempo_default = ""
    tempo_q = "Tempo"
    if quarter_bpm:
        if compound(meter):
            # the file stores quarter notes; the chart's tempo in 6/8
            # is the dotted-quarter figure, the one the page prints
            tempo_default = str(round(quarter_bpm * 2 / 3))
            tempo_q = "Tempo, dotted quarter to the beat"
        else:
            tempo_default = str(round(quarter_bpm))
        # a file's tempo out of the chart's range (a classical MIDI's
        # 600 or 12) is felt in double or half time: offer that, or
        # Enter would be refused forever
        t_ = float(tempo_default)
        while t_ > 400:
            t_ /= 2
        while 0 < t_ < 20:
            t_ *= 2
        tempo_default = str(round(t_)) if t_ > 0 else ""
    tempo = ask_until(tempo_q, tempo_default,
                      lambda t: t == "" or (20 <= float(t) <= 400)
                      or chartc.fail("tempo out of range"),
                      "A tempo is a number of beats a minute, like 120")
    countin = ask_until("Count-in bars in the demo", countin_default,
                        lambda t: t == "" or (0 <= int(t) <= 16)
                        or chartc.fail("count-in out of range"),
                        "The count-in is a number of bars, like 0, 1 or 2")
    # a demo that is all chords, or one carrying markers, can be a lead
    # sheet: chord symbols from the playing, the form from the markers
    import chartlead
    marks, _md = chartlead.read_markers(demo_path)
    chordy = [(f, ti, nm, ns) for f, ti, nm, ns in tracks
              if f == demo_path
              and chartlead.chordiness(ns, dm.division) >= 0.6]
    # one track of chords only: with more, a lead sheet would leave the
    # other players out (the markers still carve their sections)
    if chordy and len(tracks) == 1:
        f0, ti0, nm0, ns0 = max(chordy, key=lambda t: len(t[3]))
        said = ((f'"{nm0}"' if dm.names.get(ti0) else "The demo")
                + " plays chords"
                + (f", and the demo carries "
                   f"{chartc.n_of(len(marks), 'marker')}" if marks else ""))
        # a meter change inside the playing: a lead sheet reads one
        # meter, so Enter takes the demo chart, which reads them all
        mc = chartlead.meter_change_inside(dm, int(countin or 0))
        if mc is not None:
            said += (f". The meter changes at bar {dm.bar_of(mc)}, which "
                     "a lead sheet can't follow yet, so no is the "
                     "answer that works")
        lead = ask(f"{said}. Make a lead sheet: chord symbols where you "
                   "played them, the form from the markers and from what "
                   "you played twice, and what each marker says? yes or "
                   "no", "no" if mc is not None else "yes")
        if not lead.lower().startswith("n"):
            part = ask("Which instrument does the lead sheet print for",
                       "piano")
            part = chartc.canonical_instrument(part or "piano")
            if part not in chartc.HORNS:
                say(f"I don't know '{part}' as an instrument; it prints "
                    "for piano.")
                part = "piano"
            split = ask("Anyone to play your own figures from it? A bass "
                        "takes your lowest notes and you keep your "
                        "voicings; a guitar reads the changes. Name them, "
                        "like: bass, guitar. Say which kind if it "
                        "matters (five-string bass, seven-string guitar, "
                        "baritone guitar), and 'bass as played' to keep "
                        "the octave you played. Or none", "none")
            split = [] if split.strip().lower() in ("", "none", "no") \
                else [w.strip() for w in split.split(",") if w.strip()]
            # 2026-12-02, his note: a jazz chart's keys are the writer's
            # call (sus chords and extensions fool any key-finder), so
            # he says them, in his own words and his session's numbers
            kw = ask("Does the key change along the way? Say where in "
                     "your own words, with your session's bar numbers, "
                     "like: F from the top, 56 is A flat, 64 B flat, the "
                     "vamp is D flat. A section that comes back keeps its "
                     "keys. Or none", "none")
            keys = [] if kw.strip().lower() in ("", "none", "no") \
                else chartlead.key_changes(kw)
            if kw.strip().lower() not in ("", "none", "no") and not keys:
                say("I didn't hear a key in that; the chart stays in "
                    f"{key}. Keys are like F, A flat, B flat minor.")
            text, find = chartlead.lead_sheet(
                demo_path, out_path, title=title, composer=composer,
                key=key, tempo=tempo or None, part=part,
                chord_track=nm0 if dm.names.get(ti0) else None,
                countin=int(countin or 0), split=split, keys=keys)
            with open(out_path, 'w', encoding='utf-8') as fh:
                fh.write(text)
            nsec = text.count("\nsection ")
            say(f"Wrote {os.path.basename(out_path)}: a lead sheet, "
                f"{chartc.n_of(nsec, 'section')}. It is ready to build.")
            for line in find:
                say("  " + line)
            return
    dyn = ask("Dynamics: pedal reads your CC 11, by hand means you "
              "dictate", "pedal")

    band, notes_by_label = [], {}
    say(f"Now the band — {len(chartc.HORNS)} instruments from piccolo "
        "to bass voice to congas, and nicknames work (kit, vibes, "
        "upright bass, bone). Name each track's instrument, or leave "
        "one blank to skip that track.")
    for f, ti, name, notes in tracks:
        pitches = [n.pitch for n in notes]
        where = (f' in {os.path.basename(f)}' if len(files) > 1 else '')
        info = (f'Track "{name}"{where}: {len(notes)} notes, '
                f'{pname(min(pitches))} to {pname(max(pitches))}. '
                'Instrument')
        guess = guess_instrument(
            name, os.path.splitext(os.path.basename(f))[0], notes)
        while True:
            inst = ask(info, guess)
            if not inst:
                break
            inst = chartc.canonical_instrument(inst)
            if inst in chartc.HORNS:
                break
            # a typo asks again, for THIS track: skipping it used to
            # hand every later answer to the wrong track
            import difflib
            near = difflib.get_close_matches(
                inst, list(chartc.HORNS) + list(chartc.INSTRUMENT_ALIASES),
                n=1, cutoff=0.6)
            say(f"  I don't know '{inst}' as an instrument"
                + (f" — did you mean {near[0]}?" if near else ".")
                + " Say it again, or press Enter to leave this track out.")
            if ask.eof:
                inst = ""
                break
        if not inst:
            continue
        shift = sniff_octave(pitches, chartc.HORNS[inst]['fold'])
        if shift:
            keep = ask(f'  That track sits an octave '
                       f'{"high" if shift < 0 else "low"} for a '
                       f'{inst} — write octave {shift:+d}? yes or no',
                       "yes")
            if keep.lower().startswith('n'):
                shift = 0
        label = ask("  Part label", inst)
        # the resolver matches real track names; a display name invented
        # for an unnamed track must not land in the chart
        if label in notes_by_label:
            n = 2
            while f"{label} {n}" in notes_by_label:
                n += 1
            say(f"  There is already a {label}; this one is {label} {n}.")
            label = f"{label} {n}"
        if f == demo_path:
            src = dm.names.get(ti)
            if not src and len(dm.tracks) > 1:
                # an unnamed track among several: the chart names it by
                # number, or the build cannot tell which one is meant
                src = f"track {ti}"
        else:
            # its own file: the band line names the file, not a track
            # forward slashes: a chart written on Windows opens on a Mac
            src = os.path.relpath(f, os.path.dirname(
                os.path.abspath(out_path))).replace(os.sep, '/')
            if len(demos[f].tracks) > 1:
                say(f"  {os.path.basename(f)} has more than one track; "
                    f"{label} plays all of them.")
        band.append((label, inst, src, shift))
        notes_by_label[label] = (notes, name, barof_for(f))

    if not band:
        sys.exit("chart: no parts named, no chart written.")

    total = max(barof_for(f)(n.on)
                for f, _, _, ns in tracks for n in ns) - int(countin or 0)

    lines = [f"# {title} — started by the chart interview. It builds as",
             "# it is: every part plays its demo, one long section. To",
             "# shape it, split the section where the tune changes (verse,",
             "# chorus, solos) and add chords; the map below says who",
             "# plays which bars (demo numbering). CHART-WRITING.md is",
             "# the guide.",
             ""]
    for label, inst, tname, shift in band:
        notes, _, bo = notes_by_label[label]
        lines.append(f"# {label} plays demo bars "
                     f"{spans(notes, bo)}")
    lines += ["",
              f"title: {title}"]
    if composer:
        lines.append(f"composer: {composer}")
    # a count-in in its own meter (a 2/4 click before a 7/8 tune): the
    # song's meter is the one its first bar is in, not the click's
    if meter_events:
        m1 = tuple(dm.meter_of(int(countin or 0) + 1))
        if m1 != tuple(meter):
            meter = m1
    lines += [f"key: {key}",
              f"meter: {meter[0]}/{meter[1]}",
              f"tempo: {tempo}" if tempo else "# tempo: none stated",
              "demo: " + os.path.relpath(
                  demo_path, os.path.dirname(os.path.abspath(out_path))
              ).replace(os.sep, '/')]
    if int(countin or 0):
        lines.append(f"countin: {countin}")
    if dyn.lower().startswith("h") or "hand" in dyn.lower():
        lines.append("dynamics: by hand")
    lines += ["", "band:"]
    for label, inst, tname, shift in band:
        piece = f"  {label}" + (f" = {inst}" if label != inst else "")
        if tname:
            piece += f', demo "{tname}"'
        if shift:
            piece += f" octave {shift:+d}"
        lines.append(piece)
    marks_said = chartlead.read_markers(demo_path)[0]
    if marks_said and not meter_events:
        # the DAW's markers are the form: a section per section marker,
        # every part playing its own demo bars inside it
        ci = int(countin or 0)
        last_bar = ci + total
        secs, mfind = chartlead.form_from_markers(
            demo_path, dm.division, barof, ci + 1, last_bar)
        for i, sct in enumerate(secs):
            lo = sct["bar"]
            hi = secs[i + 1]["bar"] - 1 if i + 1 < len(secs) else last_bar
            n = hi - lo + 1
            pm = sct["pm"]
            lines += ["", chartlead.section_head(pm, n)]
            if pm["feel"]:
                lines.append(f"  feel: {pm['feel']}")
            lines.append(f"  chords: nc x{n}")
            for label, inst, tname, shift in band:
                ns_, _, bo = notes_by_label[label]
                played = [bo(x.on) for x in ns_ if lo <= bo(x.on) <= hi]
                if played:
                    lines.append(f"  {label}: from demo bars "
                                 f"{lo}-{hi}")
                else:
                    lines.append(f"  {label}: tacet")
            if pm["mode"] or pm["chords"]:
                # one demo, many players: who "hits" or "lays out" is
                # for the writer to say per part
                word = pm["mode"] or "no chords"
                lines.append(f'  at bar 1: text "{word}"')
                mfind.append(f'marker "{sct["text"]}": with several '
                             f'parts, say which one plays "{word}" at the '
                             "editing desk; it prints as words for now")
            more, said = chartlead.section_extras(sct, lo, n, ci + 1)
            lines += more
            mfind += said
        with open(out_path, 'w', encoding='utf-8') as f:
            f.write("\n".join(lines) + "\n")
        say(f"Wrote {os.path.basename(out_path)}: "
            f"{chartc.n_of(len(band), 'part')}, "
            f"{chartc.n_of(len(secs), 'section')} from the demo's "
            f"markers, {total} bars. It is ready to build.")
        for line in mfind:
            say("  " + line)
        return
    lines += ["",
              f"section A, {total} bars"]
    for b, (n, d) in meter_events:
        printed = b - int(countin or 0)
        if 2 <= printed <= total:
            lines.append(f"  at bar {printed}: meter {n}/{d}")
        elif printed < 2 and (n, d) == tuple(meter):
            pass        # the song's own first meter: the header says it
        else:
            lines.append(f"# the demo goes to {n}/{d} at its bar {b}, "
                         "outside this section's bars")
    lines.append(f"  chords: nc x{total}")
    # every part plays its whole demo, so the first build already has
    # pages, MusicXML and a listen — nothing to fill in by hand first
    ci = int(countin or 0)
    for label, inst, tname, shift in band:
        notes, _, bo = notes_by_label[label]
        lo = max(min(bo(n.on) for n in notes), ci + 1)
        hi = max(bo(n.on) for n in notes)
        if hi >= lo:
            # a figure never crosses a meter change: it is cut there
            # (the build reads each piece in its own meter)
            cuts = [b for b, _ in meter_events if lo < b <= hi]
            edges = [lo] + cuts + [hi + 1]
            # and a piece where the part rests throughout is left out:
            # the build refuses a figure with nothing in it
            played = {bo(n.on) for n in notes}
            pieces = [(a, z - 1) for a, z in zip(edges, edges[1:])
                      if any(a <= b_ <= z - 1 for b_ in played)]
            if pieces:
                lines.append(f"  {label}: " + ", ".join(
                    f"from demo bars {a}-{z}" if z > a
                    else f"from demo bars {a}" for a, z in pieces))
    with open(out_path, 'w', encoding='utf-8') as f:
        f.write("\n".join(lines) + "\n")
    say(f"Wrote {os.path.basename(out_path)}: {chartc.n_of(len(band), 'part')}, every "
        f"one playing its demo, {total} bars. It is ready to build.")
