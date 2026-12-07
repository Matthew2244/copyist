#!/usr/bin/env python3
"""chart — one command from a .chart file to everything a writer needs.

    chart.py <file.chart>                the whole pass: check, build,
                                         pages, the listen file, read-alouds
    chart.py <file.chart> check          compile and report, render nothing
    chart.py <file.chart> read           the form, spoken
    chart.py <file.chart> read --part X  one player's part, spoken
    chart.py <file.chart> parts          list the band

Built for ears first: one line per thing done, every failure in a
sentence that names the fix, and success measured by the files that
exist — never by an exit code (MuseScore's CLI crashes after writing,
and sometimes instead of it).
"""
import argparse
import glob
import os
import re
import subprocess
import sys

import chartaudio
import chartc
import chartengrave
import chartexcerpt
import chartdemo
import chartread


def verify_measures(files):
    """Every measure must sum to exactly one bar — the classic silent
    failure of note emission. Returns a list of one-sentence problems."""
    bad = []
    for f in files:
        if not f.endswith('.musicxml'):
            continue
        xml = re.sub(r'\s+/>', '/>', open(f, encoding='utf-8').read())
        for pid, body in re.findall(r'<part id="([^"]+)">(.*?)</part>',
                                    xml, re.S):
            div = 24
            tnum, tden = 4, 4
            for num, m in re.findall(
                    r'<measure [^>]*?number="([^"]+)"[^>]*>(.*?)</measure>',
                    body, re.S):
                dv = re.search(r'<divisions>(\d+)</divisions>', m)
                if dv:
                    div = int(dv.group(1))
                ts = re.search(r'<beats>(\d+)</beats>\s*'
                               r'<beat-type>(\d+)</beat-type>', m)
                if ts:
                    tnum, tden = int(ts.group(1)), int(ts.group(2))
                if num == '0':
                    continue               # a pickup is partial on purpose
                expect = div * 4 * tnum // tden
                # walk the bar in order and measure how far it reaches:
                # an engraving may step back after its last note to hang
                # a chord symbol or a word (every Sibelius export does),
                # and a bar is as long as its furthest note, not as
                # wherever the cursor happens to stop
                pos = total = 0
                for el in re.finditer(r'<(note|backup|forward)[ >](.*?)'
                                      r'</\1>', m, re.S):
                    kind, t = el.group(1), el.group(2)
                    d = re.search(r'<duration>(\d+)</duration>', t)
                    d = int(d.group(1)) if d else 0
                    if kind == 'backup':
                        pos -= d
                    elif kind == 'forward' or not (
                            re.search(r'<chord\s*/>', t) or '<grace' in t):
                        pos += d
                    total = max(total, pos)
                if total not in (0, expect):
                    bad.append(f"{os.path.basename(f)}, part {pid}, "
                               f"bar {num}: {total} of {expect} ticks")
    return bad


def parse_readaloud(path):
    """A read-aloud file -> ({bar_number: line}, [every other line])."""
    bars, other = {}, []
    if not os.path.exists(path):
        return None
    for line in open(path, encoding='utf-8'):
        line = line.strip()
        if not line:
            continue
        m = re.match(r'Bar (\d+): (.*)$', line)
        if m:
            bars[int(m.group(1))] = m.group(2)
        else:
            other.append(line)
    return bars, other


def _sentences(text):
    """A read-aloud line in its sentences (". " ends one)."""
    return [x for x in re.split(r'(?<=\.)\s+', text.strip()) if x]


def _was_now(old, new):
    """Two wordings of one section, said as what changed: the sentences
    they share are left out, so "Changes: no chord for 4 bars" against
    "Changes: F seven for 4 bars" is the whole news."""
    o, n = _sentences(old), _sentences(new)
    while o and n and o[0] == n[0]:
        o, n = o[1:], n[1:]
    while o and n and o[-1] == n[-1]:
        o, n = o[:-1], n[:-1]
    return " ".join(o) or "nothing", " ".join(n) or "nothing"


def _who(labels):
    return (", ".join(labels[:-1]) + " and " + labels[-1]
            if len(labels) > 1 else labels[0])


def chart_edits(before_path, now_path):
    """The chart's own lines edited since a build, in plain words and
    by section: "In section B: chords: F, C became chords: F7, C"."""
    import difflib
    try:
        old = open(before_path, encoding='utf-8').read().splitlines()
        new = open(now_path, encoding='utf-8').read().splitlines()
    except OSError:
        return []

    def where(lines, i):
        for j in range(min(i, len(lines) - 1), -1, -1):
            m = re.match(r'\s*section\s+([^,]+)', lines[j])
            if m:
                return f"In section {m.group(1).strip()}: "
        return "In the header: " if lines else ""
    out = []
    sm = difflib.SequenceMatcher(None, old, new, autojunk=False)
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op == 'equal':
            continue
        olds = [(k, old[k].strip()) for k in range(i1, i2)
                if old[k].strip()]
        news = [(k, new[k].strip()) for k in range(j1, j2)
                if new[k].strip()]
        if op == 'replace' and len(olds) == len(news):
            out += [f"{where(new, k)}{a_} became {b_}"
                    for (_i, a_), (k, b_) in zip(olds, news)]
        else:
            out += [f"{where(old, k)}took out {a_}" for k, a_ in olds]
            out += [f"{where(new, k)}added {b_}" for k, b_ in news]
    return out


def diff_readalouds(prev_dir, cur_dir, title, labels):
    """Compare the previous build's read-alouds with the current ones.
    Returns (sentences, had_previous). Spoken style: the writer's own
    bar numbers, was/now, and an explicit all-clear. A section whose
    wording changed is one sentence, was and now, saying only what
    changed; the same change in several parts is said once, naming
    them all (one chord change used to be 12 lines, piano and bass each
    with a 'removed' and an 'added')."""
    said = {}             # what changed -> the parts it changed in
    had_prev = False
    for label in labels:
        name = f"{title} — {label} part, read aloud.txt"
        old = parse_readaloud(os.path.join(prev_dir, name))
        new = parse_readaloud(os.path.join(cur_dir, name))
        if old is None or new is None:
            continue
        had_prev = True
        ob, oo = old
        nb, no = new
        mine = []
        for bar in sorted(set(ob) | set(nb)):
            if bar not in nb:
                mine.append(f"bar {bar} — the written material is gone. "
                            f"Was: {ob[bar]}")
            elif bar not in ob:
                mine.append(f"bar {bar} — new material: {nb[bar]}")
            elif ob[bar] != nb[bar]:
                mine.append(f"bar {bar} — was: {ob[bar]} Now: {nb[bar]}")
        if oo != no:
            import difflib
            gone, came = [], []
            for d in difflib.unified_diff(oo, no, lineterm='', n=0):
                if d.startswith('-') and not d.startswith('---'):
                    gone.append(d[1:])
                elif d.startswith('+') and not d.startswith('+++'):
                    came.append(d[1:])
            head = lambda t: (_sentences(t) or [t])[0]
            for g in gone:
                twin = next((c for c in came if head(c) == head(g)), None)
                if twin is not None:
                    came.remove(twin)
                    w, n_ = _was_now(g, twin)
                    mine.append(f"{head(g).rstrip('.')}: was {w} Now {n_}")
                else:
                    mine.append(f"wording removed: {g}")
            for c in came:
                mine.append(f"wording added: {c}")
        for m in mine:
            said.setdefault(m, []).append(label)
    return [f"{_who(who)} — {what}" for what, who in said.items()], had_prev


def subset_listen(listen_src, keep_labels, dst):
    """Cut the listening score down to the named parts — the isolated
    listen that settles 'which line is that' questions by ear."""
    xml = open(listen_src, encoding='utf-8').read()
    keep = {k.strip().lower() for k in keep_labels}
    ids = []
    for sp in re.findall(r'<score-part id="(P\d+)">.*?'
                         r'<part-name>([^<]*)</part-name>', xml, re.S):
        if sp[1].strip().lower() in keep:
            ids.append(sp[0])
    if not ids:
        return None
    def drop_scorepart(m):
        return m.group(0) if m.group(1) in ids else ''
    xml = re.sub(r'<score-part id="(P\d+)">.*?</score-part>\n?',
                 drop_scorepart, xml, flags=re.S)
    xml = re.sub(r'<part id="(P\d+)">.*?</part>\n?',
                 lambda m: m.group(0) if m.group(1) in ids else '',
                 xml, flags=re.S)
    with open(dst, 'w', encoding='utf-8') as f:
        f.write(xml)
    return dst

MSCORE_CANDIDATES = [
    "/Applications/MuseScore 4.app/Contents/MacOS/mscore",
    "/Applications/MuseScore 4.5.app/Contents/MacOS/mscore",
    r"C:\Program Files\MuseScore 4\bin\MuseScore4.exe",
    "mscore",
    "MuseScore4",
]


def say(line):
    """One write per thing said — a screen reader restarts on every write."""
    sys.stdout.write(line + "\n")
    sys.stdout.flush()


def progress(pct, what):
    """A machine-readable pulse for the apps' progress bars. Only when
    asked (COPYIST_PROGRESS=1), so the terminal stays a conversation."""
    if os.environ.get('COPYIST_PROGRESS') == '1':
        sys.stdout.write(f"progress: {int(pct)}% — {what}\n")
        sys.stdout.flush()


def dest_dir(cfg, key, default):
    """Where a kind of finished file lands: the setting when given
    (created if missing), else the build's own folder."""
    d = (cfg.get(key) or '').strip()
    if not d:
        return default
    d = os.path.expanduser(d)
    os.makedirs(d, exist_ok=True)
    return d


CONFIG = os.path.expanduser("~/.config/copyist/config.json")
SETTINGS = (
    ('composer', '', "the name every new chart offers to put on the "
                     "page — set it once, stop typing it"),
    ('look', '', "how pages dress when a chart has no look: line — "
                 "jazz, handwritten, engraved or plain"),
    ('notify', 'no', "a phone ping when a build lands — for the long "
                     "ones you walk away from"),
    ('open', 'no', "pop the score PDF open the moment a build lands"),
    ('pages_to', '', "a folder where finished PDF pages land — empty "
                     "keeps them in the build folder"),
    ('listens_to', '', "a folder where listen MP3s land — empty keeps "
                       "them with the build"),
    ('spoken_to', '', "a folder where the spoken read-alouds land — "
                      "empty keeps them next to the chart"),
    ('read_bars', 'daw', "the bar numbers the read-alouds say: daw "
                         "(your DAW's, count-in included, to find the "
                         "spot in your session) or page (the printed "
                         "page's, from one, as the players count)"),
    ('sounds', '', "the sample library the listen plays on — a "
                   "library's name or an .sf2 file's path; empty "
                   "plays the plain built-in synth"),
    ('use_samples', 'yes', "the listen plays the recorded instruments "
                           "on the shelf; no plays the plain built-in "
                           "synth"),
    ('sounds_dir', '', "where sample libraries live and download; "
                       "empty uses the standard spot for this "
                       "computer"),
    ('midi', '', "the folder your DAW exports land in — 'play "
                 "changes.mid' and every file picker starts there"),
    ('quant', '', "how Copyist reads the rhythms you played — "
                  "eighths, straight, sixteenths or triplets; empty "
                  "lets each chart decide"),
    ('countin', '', "count-in bars offered whenever a demo comes in "
                    "and nothing in the file says otherwise — any "
                    "number you like"),
    ('exports', 'pages, listen, braille, read-alouds',
     "what a build makes, any mix of: pages (the PDF charts), listen "
     "(the MP3), braille (a .brf file per part), braille pages (the "
     "braille drawn as dots, for sighted eyes), read-alouds — or all"),
    ('braille_to', '', "a folder where braille files land — empty keeps "
                       "them with the build"),
    ('braille_page', 'standard', "the braille paper: standard (40 cells "
                     "by 25 lines, 11 by 11.5 inch), letter (34 by 25), "
                     "a4 (35 by 28), or cells x lines like 32x25"),
    ('embosser', '', "the embosser emboss sends to — a printer name "
                     "from 'chart embossers'"),
    # what the listen makes up where the page leaves it to the band;
    # every one yes by default, each the writer's to turn off
    ('listen_grooves', 'yes', "the rhythm section plays what slashes "
                              "mean; no leaves slash bars silent"),
    ('listen_solos', 'yes', "a soloist plays where a line says solo and "
                            "nothing is played in; no, and they rest"),
    ('listen_backgrounds', 'yes', "horns make up backgrounds where a line "
                                  "just says backgrounds"),
    ('listen_endings', 'yes', "the band chooses an ending when the chart "
                              "names none; no stops where the notes stop"),
    ('listen_mutes', 'yes', "brass reach for mutes on made-up solos and "
                            "backgrounds; written mutes always play"),
    ('listen_brushes', 'yes', "the drummer takes brushes on a ballad when "
                              "the chart doesn't say; written words win"),
    ('listen_builds', 'yes', "the band builds through the tune: comping "
                             "opens up, the drummer marks sections and "
                             "fills; no keeps it even"),
    ('listen_feather', 'yes', "the drummer feathers the kick on every "
                              "beat when swinging; no keeps the kick for "
                              "bombs, setups and fills"),
    ('listen_take', 'new', "every build a fresh take of everything the "
                           "band makes up; same keeps one take every "
                           "time; a take number plays that take again"),
)
LISTEN_KEYS = ('listen_grooves', 'listen_solos', 'listen_backgrounds',
               'listen_endings', 'listen_mutes', 'listen_brushes',
               'listen_builds', 'listen_feather')

EXPORTS = (('pages', 'the PDF charts'), ('listen', 'the listen MP3'),
           ('braille', 'a braille file for each part'),
           ('braille pages', 'the braille drawn as dots'),
           ('read-alouds', 'the spoken read-alouds'),
           ('ireal', 'an iReal Pro link'),
           ('midi', 'the band as a MIDI file'),
           ('chords', 'a plain chord sheet'))
_EXPORT_WORDS = {
    'pages': 'pages', 'page': 'pages', 'pdf': 'pages', 'pdfs': 'pages',
    'charts': 'pages', 'listen': 'listen', 'mp3': 'listen',
    'audio': 'listen', 'braille': 'braille', 'brf': 'braille',
    'braille pages': 'braille pages', 'braille view': 'braille pages',
    'braille pdf': 'braille pages', 'read-alouds': 'read-alouds',
    'read alouds': 'read-alouds', 'readalouds': 'read-alouds',
    'read-aloud': 'read-alouds', 'read aloud': 'read-alouds',
    'readaloud': 'read-alouds',
    'spoken': 'read-alouds', 'text': 'read-alouds',
    'ireal': 'ireal', 'ireal pro': 'ireal', 'irealpro': 'ireal',
    'irealb': 'ireal', 'midi': 'midi', 'mid': 'midi',
    'band midi': 'midi', 'chords': 'chords', 'chord sheet': 'chords',
    'chordsheet': 'chords', 'lead sheet': 'chords'}


def par_map(fn, items):
    """fn over items on every core there is (forked, so the engine's
    state comes along), in order; one at a time where fork is missing
    (Windows) or there is only one item. A worker that dies is redone
    here, so a parallel hiccup never costs a part."""
    items = list(items)
    if len(items) < 2:
        return [fn(x) for x in items]
    try:
        import multiprocessing
        ctx = multiprocessing.get_context('fork')
    except ValueError:
        return [fn(x) for x in items]
    n = min(len(items), max(1, (os.cpu_count() or 2) - 1))
    try:
        with ctx.Pool(n) as pool:
            return pool.map(fn, items, chunksize=1)
    except Exception:
        return [fn(x) for x in items]


def _braille_one(job):
    """One part's braille, worked out and written: (part name, lines to
    say, a proofreading doubt, why there is none yet, the .brf path)."""
    import chartbraille
    src, title, where, ex, page = job
    base = os.path.basename(src)[:-len('.musicxml')]
    xml = open(src, encoding='utf-8').read()
    for pid, pname in chartbraille.document_parts(xml)[:1]:
        text, why = chartbraille.part_to_brf(xml, pid, title, pname,
                                             page=page)
        if text is None:
            return pname, [], None, '; '.join(why), None
        said = [f"Braille for {pname}: {w}." for w in why]
        problems = chartbraille.proofread(xml, pid, text)
        doubt = f"{pname}: {problems[0]}" if problems else None
        if 'braille' in ex:
            with open(os.path.join(where, base + '.brf'), 'wb') as f:
                f.write(text.encode('ascii', 'ignore'))
        if 'braille pages' in ex:
            chartbraille.brf_pages_pdf(
                text, os.path.join(where, base + ' (braille view).pdf'),
                f"{title} - {pname}", page=page)
        return pname, said, doubt, None, os.path.join(where, base + '.brf')
    return None


def make_braille(sources, title, where, ex, page=None):
    """A braille file (BRF, BANA music code) for every part that can be
    brailled, and/or the braille drawn as dots; each one read back by
    the proofreader and compared with the score before it is kept."""
    made, notyet, doubts, made_files = [], [], [], []
    # every part on its own core; said in the band's order afterwards
    jobs = [(src, title, where, ex, page) for src in sources
            if not is_score(src)]
    for got in par_map(_braille_one, jobs):
        if got is None:
            continue
        pname, said, doubt, why_not, brf = got
        if why_not is not None:
            notyet.append((pname, why_not))
            continue
        for line in said:
            say(line)
        if doubt:
            doubts.append(doubt)
        made.append(pname)
        made_files.append(brf)
    if made:
        what = {frozenset({'braille'}): "Braille files",
                frozenset({'braille pages'}): "Braille views (the dots "
                "drawn for sighted eyes)",
                frozenset({'braille', 'braille pages'}): "Braille files "
                "and braille views"}[frozenset(ex & {'braille',
                                                     'braille pages'})]
        say(f"{what} for {chartc.n_of(len(made), 'part')}: " + ", ".join(made) + ". "
            + ("Every one read back note for note against the score."
               if not doubts else ""))
    for d in doubts:
        say(f"The braille proofreader disagrees with the score in {d} — "
            "report that before anyone reads it.")
    if notyet:
        by = {}
        for name, why in notyet:
            by.setdefault(why, []).append(name)
        say("No braille yet for " + "; ".join(
            (", ".join(n[:-1]) + " and " + n[-1] if len(n) > 1 else n[0])
            + f" — {why}" for why, n in by.items()) + ".")
    return made_files, doubts


def embossers():
    """The printers this computer knows (CUPS), by name."""
    from shutil import which
    if not which('lpstat'):
        return None
    r = subprocess.run(['lpstat', '-e'], capture_output=True, text=True)
    return [l.strip() for l in r.stdout.splitlines() if l.strip()]


def emboss(files, printer, title):
    """Each BRF to the embosser as raw braille — the form Index,
    Enabling Technologies and other BRF embossers take — through the
    computer's own print system."""
    names = embossers()
    if names is None:
        sys.exit("chart: embossing from here needs the Mac's print system "
                 "(lp); on Windows, open the .brf files in the embosser's "
                 "own software.")
    if printer not in names:
        sys.exit(f"chart: no printer called '{printer}' — this computer "
                 "has " + (", ".join(names) or "none") + ".")
    sent = 0
    for f in files:
        r = subprocess.run(['lp', '-d', printer, '-o', 'raw', '-t',
                            os.path.basename(f)[:-4], f],
                           capture_output=True, text=True)
        if r.returncode == 0:
            sent += 1
        else:
            say(f"The embosser refused {os.path.basename(f)}: "
                + (r.stderr.strip() or 'no reason given') + ".")
    if sent:
        say(f"Sent {sent} braille file(s) to {printer}. The embosser "
            "takes it from there; its own settings decide single or "
            "double-sided.")


def select_parts(text, labels):
    """--parts: 'trumpet, alto', 'score', 'score and parts', 'all' ->
    {'score': bool, 'labels': [chosen labels] or None for every part}.
    A name matches its label exactly or as the one label containing it."""
    t = (text or '').strip().lower()
    if t in ('', 'all', 'everything', 'score and parts',
             'score and all parts', 'score, parts', 'score + parts'):
        return {'score': True, 'labels': None}
    if t in ('parts', 'all parts', 'just the parts'):
        return {'score': False, 'labels': None}
    want = {'score': False, 'labels': []}
    for w in re.split(r'\s*(?:,|\+|\band\b)\s*', t):
        w = w.strip()
        if not w:
            continue
        if w in ('score', 'the score', 'full score', 'conductor score'):
            want['score'] = True
            continue
        exact = [l for l in labels if l.lower() == w]
        hits = exact or [l for l in labels if w in l.lower()]
        if len(hits) != 1:
            sys.exit(f"chart: '{w}' is not one part — the band is "
                     + ", ".join(labels) + ", or score.")
        if hits[0] not in want['labels']:
            want['labels'].append(hits[0])
    if not want['labels'] and want['score']:
        want['labels'] = []
    return want


def is_score(path):
    return bool(re.search(r'— score( \(|\.|$)', os.path.basename(path)))


def picked(path, label_of, sel):
    """Is this built file one the picker asked for? Part files carry the
    score's part names; label_of maps each to its chart label."""
    if is_score(path):
        return sel['score']
    return sel['labels'] is None or label_of.get(path) in sel['labels']


def describe_pick(rng, sel):
    what = []
    if sel['score']:
        what.append('the score')
    if sel['labels'] is None:
        what.append('every part')
    else:
        what += sel['labels']
    bars = (f"bars {rng[0]} to {rng[1]}" if rng and rng[0] != rng[1]
            else f"bar {rng[0]}" if rng else "the whole song")
    names = (", ".join(what[:-1]) + " and " + what[-1]
             if len(what) > 1 else what[0] if what else "nothing")
    return f"{names}, {bars}"


def excerpt_file(src, rng, where):
    """The bars asked for, as their own MusicXML, named for them."""
    xml = open(src, encoding='utf-8').read()
    cut = chartexcerpt.excerpt(xml, rng[0], rng[1])
    if cut is None:
        return None
    base = os.path.basename(src)[:-len('.musicxml')]
    tag = (f"bars {rng[0]}-{rng[1]}" if rng[0] != rng[1]
           else f"bar {rng[0]}")
    out = os.path.join(where, f"{base} ({tag}).musicxml")
    with open(out, 'w', encoding='utf-8') as f:
        f.write(cut)
    return out


def listen_excerpt(listen_src, title, listen_dir, rng, sel, cfg, count_in,
                   player_of=None):
    """The listen for a pick: the chosen players alone, cut to the
    chosen bars from the whole performance, so repeats and road maps
    still play as written."""
    import shutil
    import tempfile
    who = " + ".join(sel['labels']) if sel['labels'] else "the band"
    only = [(player_of or {}).get(l.lower(), l)
            for l in sel['labels']] if sel['labels'] else None
    tag = ""
    if rng:
        tag = (f" (bars {rng[0]}-{rng[1]})" if rng[0] != rng[1]
               else f" (bar {rng[0]})")
    final = os.path.join(listen_dir, f"{title} — listen, {who}{tag}.mp3")
    tmp = os.path.join(tempfile.mkdtemp(), "whole.mp3")
    lead = [0.0]
    start = end = window = None
    if rng:
        start = chartaudio.first_bar_seconds(listen_src, rng[0])
        end = chartaudio.first_bar_seconds(listen_src, rng[1] + 1)
        if start is None:
            say(f"The pages have no bar {rng[0]}, so no listen for that "
                "range.")
            return
        # only those bars are played, not the whole song cut down
        window = (start, end if end is not None else float('inf'))
    if not render_listen(listen_src, tmp, say, only=only, count_in=count_in,
                         lead=lead, samples=resolve_sounds(cfg),
                         window=window):
        say("No listen this time — the render failed. Report this.")
        return
    if not rng:
        shutil.move(tmp, final)
        say(f"Listen ready: {who}.")
        return
    from shutil import which
    if which('ffmpeg') is None:
        say("No ffmpeg here to cut the listen — brew install ffmpeg "
            "gets it.")
        return
    cmd = ['ffmpeg', '-y', '-hide_banner', '-ss',
           f'{start + lead[0]:.2f}', '-i', tmp]
    if end is not None:
        cmd[5:5] = ['-to', f'{end + lead[0]:.2f}']
    subprocess.run(cmd + [final], capture_output=True)
    if os.path.exists(final):
        say(f"Listen ready: {who}, bars {rng[0]} to {rng[1]}.")
    else:
        say("ffmpeg refused the cut; no listen for that range.")


def where_it_all_is(title_dir, pages_dir, listen_dir, spoken_dir, title,
                    ex, base_dir=None, braille_dir=None):
    """Where the files landed, one sentence per folder, every kind named
    with its place (a braille reader wants the .brf most, and it used to
    go unsaid). The MusicXML is always made (it is what the pages are
    drawn from), and it is what MuseScore, Sibelius, Dorico and Finale
    open."""
    def count(d, end):
        try:
            return len([f for f in os.listdir(d)
                        if f.startswith(title) and f.endswith(end)
                        and '— for listening' not in f])
        except OSError:
            return 0
    home = os.path.expanduser('~')

    def nice(d):
        # said by ear, so the short way: where it sits beside the chart
        if base_dir and os.path.abspath(d) == os.path.abspath(base_dir):
            return "the chart's folder"
        if base_dir and os.path.abspath(d).startswith(
                os.path.abspath(base_dir) + os.sep):
            return ("the " + os.path.relpath(d, base_dir)
                    + " folder beside the chart")
        return d.replace(home, '~', 1) if d.startswith(home) else d
    braille_dir = braille_dir or title_dir
    places = {}

    def put(d, what):
        places.setdefault(os.path.abspath(d), [d, []])[1].append(what)
    xml = count(title_dir, '.musicxml')
    if xml:
        put(title_dir, chartc.n_of(xml, 'MusicXML file') +
            " for MuseScore, Sibelius, Dorico or Finale")
    pdf = (count(pages_dir, '.pdf') - count(pages_dir, '(braille view).pdf')
           if 'pages' in ex else 0)
    if pdf:
        put(pages_dir, chartc.n_of(pdf, 'PDF'))
    brf = count(braille_dir, '.brf') if 'braille' in ex else 0
    if brf:
        put(braille_dir, chartc.n_of(brf, 'braille file') + " (.brf)")
    mp3 = count(listen_dir, '.mp3') if 'listen' in ex else 0
    if mp3:
        put(listen_dir, "the listen MP3")
    if 'read-alouds' in ex:
        put(spoken_dir, "the read-alouds")
    if not places:
        return "Nothing was written this time."

    def listed(items):
        return items[0] if len(items) == 1 else \
            ", ".join(items[:-1]) + " and " + items[-1]
    return "Your files. " + " ".join(
        f"In {nice(d)}: {listed(items)}." for d, items in places.values())


def parse_exports(text):
    """'pages, braille' -> the set of exports; 'all' is every one. A
    word it does not know is refused by name."""
    text = (text or '').strip().lower()
    if text in ('all', 'everything'):
        return {k for k, _ in EXPORTS}
    out = set()
    for w in re.split(r'\s*(?:,|\+|\band\b)\s*', text):
        w = w.strip()
        if not w:
            continue
        if w not in _EXPORT_WORDS:
            sys.exit(f"chart: '{w}' is not an export — the choices are "
                     + ", ".join(k for k, _ in EXPORTS) + ", or all.")
        out.add(_EXPORT_WORDS[w])
    return out


def say_exports(ex):
    """The exports in a sentence, in their own order."""
    names = [k for k, _ in EXPORTS if k in ex]
    return (", ".join(names[:-1]) + " and " + names[-1]
            if len(names) > 1 else names[0] if names else "nothing")


def sounds_home(cfg=None):
    """Where sample libraries live: the setting when given, else the
    standard place on each platform."""
    if cfg and cfg.get('sounds_dir'):
        return os.path.expanduser(cfg['sounds_dir'])
    if sys.platform == 'darwin':
        return os.path.expanduser(
            '~/Library/Application Support/Copyist/Sounds')
    if sys.platform == 'win32':
        return os.path.join(os.environ.get('APPDATA', ''),
                            'Copyist', 'Sounds')
    return os.path.expanduser('~/.local/share/copyist/sounds')


_SHELF_WARNED = False


def resolve_sounds(cfg):
    """What the band plays, as a path — or None for the built-in
    synth. An empty setting plays the whole shelf (chartband picks the
    recorded player per instrument, GM SoundFont as the floor); the
    setting may also be an .sf2 path for one library, or a name
    matched loosely against the shelf's SoundFonts."""
    import glob as _g
    if cfg.get('use_samples', 'yes') == 'no':
        return None                     # the writer chose the synth
    want = (cfg.get('sounds') or '').strip()
    home = sounds_home(cfg)
    if cfg.get('sounds_dir') and not os.path.isdir(home):
        # the shelf lives on a drive that isn't there: say so once, and
        # the build still lands on the plain synth
        global _SHELF_WARNED
        if not _SHELF_WARNED:
            _SHELF_WARNED = True
            say(f"The sound shelf is set to {home}, which isn't there "
                "right now — is that drive plugged in? This listen plays "
                "the plain synth until it is.")
        return None
    floors = sorted(_g.glob(os.path.join(home, '*.sf2'))
                    + _g.glob(os.path.join(home, '*', '*.sf2')))
    if not want:
        if floors or _g.glob(os.path.join(home, '*', '*.sfz')) \
                or _g.glob(os.path.join(home, '*', '*', '*.sfz')):
            return home
        return None
    if want.lower() in ('shelf', 'band', 'all'):
        return home if os.path.isdir(home) else None
    p = os.path.expanduser(want)
    if os.path.exists(p) and p.lower().endswith('.sf2'):
        return p
    key = want.lower()
    for cand in floors:
        if key in os.path.basename(cand).lower():
            return cand
    return None


def load_cfg():
    cfg = {k: d for k, d, _ in SETTINGS}
    try:
        import json
        cfg.update({k: v for k, v in
                    json.load(open(CONFIG, encoding='utf-8')).items()
                    if k in cfg})
    except Exception:
        pass
    return cfg


def run_settings(argv):
    cfg = load_cfg()
    if not argv or argv[0] == 'settings':
        say("Copyist settings — every one says what it is set to now:")
        for k, _, desc in SETTINGS:
            say(f"  {k} (now: {cfg[k] or 'not set'}) — {desc}")
        say("Change one with: chart set key=value")
        import chartedit
        vocab = chartedit.load_vocab()
        if vocab:
            # what the desk was taught, said where settings are said
            say("Words you taught the desk: " + "; ".join(
                f"{w} means {m}" for w, m in sorted(vocab.items()))
                + ". Forget one with: chart forget WORD")
        return
    # chart set key=value
    pair = " ".join(argv[1:])
    if '=' not in pair:
        sys.exit("chart: set wants key=value, like: chart set look=jazz")
    k, v = pair.split('=', 1)
    k, v = k.strip().lower(), v.strip()
    if k not in {s[0] for s in SETTINGS}:
        sys.exit(f"chart: no setting called '{k}' — settings lists "
                 "the ones that exist.")
    if k in ('notify', 'open', 'use_samples') + LISTEN_KEYS:
        if v.lower() not in ('yes', 'no', 'on', 'off'):
            sys.exit(f"chart: {k} is yes or no.")
        v = 'yes' if v.lower() in ('yes', 'on') else 'no'
    if k == 'look' and v and not any(w in v.lower() for w in (
            'jazz', 'handwritten', 'engraved', 'plain')):
        sys.exit("chart: the looks are jazz, handwritten, engraved "
                 "and plain (or empty to let each chart decide).")
    if k == 'quant' and v and v.lower() not in (
            'eighths', 'straight', 'sixteenths', 'triplets',
            'eighth triplets', 'sixteenth triplets'):
        sys.exit("chart: the feels are eighths, straight, sixteenths, "
                 "triplets, eighth triplets and sixteenth triplets "
                 "(or empty to let each line decide).")
    if k == 'exports':
        v = ", ".join(k2 for k2, _ in EXPORTS if k2 in parse_exports(v))
        if not v:
            sys.exit("chart: exports needs at least one of "
                     + ", ".join(k2 for k2, _ in EXPORTS) + ".")
    if k == 'braille_page':
        import chartbraille
        try:
            chartbraille.paper(v)
        except ValueError as e:
            sys.exit(f"chart: {e}")
    if k == 'read_bars':
        v = {'daw': 'daw', 'session': 'daw', 'page': 'page',
             'pages': 'page', 'printed': 'page'}.get(v.lower(), '')
        if not v:
            sys.exit("chart: read_bars is daw or page.")
    if k == 'countin' and v and not v.isdigit():
        sys.exit("chart: countin is a number of bars, like 1 or 2 "
                 "(or empty for none).")
    cfg[k] = v
    import json
    os.makedirs(os.path.dirname(CONFIG), exist_ok=True)
    with open(CONFIG, 'w', encoding='utf-8') as f:
        json.dump(cfg, f, indent=1)
    lines = {
        'composer': f"composer is now {v or 'not set'} — every new "
                    "chart offers it on the page.",
        'look': (f"look is now {v} — every chart without its own look: "
                 "line dresses this way." if v else
                 "look is now unset — each chart decides for itself."),
        'notify': ("notify is on — your phone hears every build land."
                   if v == 'yes' else
                   "notify is off — builds finish quietly."),
        'open': ("open is on — the score pops up when a build lands."
                 if v == 'yes' else
                 "open is off — the pages wait in the build folder."),
    }
    if k == 'exports':
        lines[k] = (f"exports is now {v} — every build makes "
                    f"{say_exports(parse_exports(v))}.")
    if k == 'sounds':
        found = resolve_sounds(cfg)
        if not v:
            lines[k] = ("sounds is unset — the listen plays the "
                        "installed library if there is one, else the "
                        "plain synth.")
        elif found:
            lines[k] = (f"sounds is now {v} — found "
                        f"{os.path.basename(found)}; the listen plays "
                        "on it.")
        else:
            lines[k] = (f"sounds is now {v} — nothing by that name is "
                        "installed yet, so the listen plays the plain "
                        "synth until it is. 'chart sounds' shows the "
                        "shelf.")
    if k == 'sounds_dir':
        lines[k] = (f"sounds_dir is now {v or 'the standard spot'} — "
                    f"libraries live in {sounds_home(cfg)}.")
    if k == 'midi':
        if not v:
            lines[k] = ("midi is unset — files are looked for next "
                        "to the chart.")
        elif os.path.isdir(os.path.expanduser(v)):
            lines[k] = (f"midi is now {v} — 'play' and the pickers "
                        "start there.")
        else:
            lines[k] = (f"midi is now {v} — nothing at that path yet; "
                        "it's used the moment the folder exists.")
    if k == 'quant':
        lines[k] = (f"quant is now {v} — Copyist reads your played "
                    "rhythms that way unless a chart says otherwise."
                    if v else "quant is unset — each chart decides.")
    if k == 'countin':
        lines[k] = (f"countin is now {v} — offered whenever a demo "
                    "comes in and the file itself doesn't say."
                    if v else "countin is unset — read from each "
                    "demo's own first bar.")
    if k == 'read_bars':
        lines[k] = ("read_bars is page — the read-alouds say the printed "
                    "bar numbers, from one." if v == 'page' else
                    "read_bars is daw — the read-alouds say your DAW's "
                    "bar numbers, count-in included.")
    if k == 'listen_take':
        lines[k] = ("listen_take is new — every build a fresh take; the "
                    "findings name it, so you can keep one you like."
                    if v in ('', 'new') else
                    "listen_take is same — one take, every build." if
                    v == 'same' else
                    f"listen_take is {v} — that take, every build.")
    if k in LISTEN_KEYS:
        what = {'listen_grooves': "the rhythm section plays the slashes",
                'listen_solos': "made-up solos",
                'listen_backgrounds': "made-up backgrounds",
                'listen_endings': "the band's own ending",
                'listen_mutes': "mutes on the spot",
                'listen_brushes': "brushes on a ballad",
                'listen_builds': "the band building through the tune",
                'listen_feather': "a feathered kick when swinging"}[k]
        lines[k] = (f"{k} is on — {what}, in every listen."
                    if v == 'yes' else
                    f"{k} is off — no {what}; the next build leaves it "
                    "out and says so.")
    say(lines.get(k, f"{k} is now {v or 'not set'}."))


def run_sounds():
    """The sample shelf: which library the band plays, what else is
    installed, and where libraries live. Every line states what is,
    before anyone changes anything."""
    import glob as _g
    cfg = load_cfg()
    home = sounds_home(cfg)
    active = resolve_sounds(cfg)
    say("Copyist sounds — the band's sample shelf:")
    if active and os.path.isdir(active):
        import chartband
        shelf_obj = chartband.Shelf(active)
        n = sum(1 for frags, v in chartband._SFZ_VOICES
                for k, rel in v.items()
                if os.path.exists(os.path.join(active, rel)))
        say(f"  Playing now: the whole band shelf — {n} recorded "
            "instrument programs"
            + (", GM SoundFont as the floor"
               if shelf_obj.sf2 else "") + ".")
    elif active:
        say(f"  Playing now: "
            f"{os.path.splitext(os.path.basename(active))[0]}"
            + ("" if cfg.get('sounds') else
               " (the one installed library — nothing is set)"))
    else:
        if (cfg.get('sounds') or '').strip():
            say(f"  The sounds setting says "
                f"'{cfg['sounds']}' but nothing by that name is "
                "installed — the plain synth plays until it is.")
        else:
            say("  Playing now: the plain built-in synth — no sample "
                "library installed yet.")
    shelf = sorted(_g.glob(os.path.join(home, '*.sf2'))
                   + _g.glob(os.path.join(home, '*', '*.sf2')))
    libs = sorted(d for d in _g.glob(os.path.join(home, '*'))
                  if os.path.isdir(d)
                  and (_g.glob(os.path.join(d, '*.sfz'))
                       or _g.glob(os.path.join(d, '*', '*.sfz'))))
    if shelf or libs:
        say(f"  On the shelf in {home}:")
        for p in shelf:
            mb = os.path.getsize(p) / 1e6
            say(f"    {os.path.splitext(os.path.basename(p))[0]} "
                f"({mb:.0f} MB, General MIDI floor)")
        for d in libs:
            say(f"    {os.path.basename(d)} (recorded samples)")
    else:
        say(f"  The shelf is empty ({home}) — drop an .sf2 library "
            "there, or point the sounds setting at one anywhere on "
            "disk.")
    say("  Choose with: chart set sounds=<name or path>; back to the "
        "synth with: chart set sounds=")


def notify_build(title, line, failed=False):
    """A phone ping when a build lands; never the reason one fails."""
    from shutil import which
    po = which('pushover') or os.path.expanduser('~/bin/pushover')
    if not os.path.exists(po):
        return
    try:
        subprocess.run([po, 'send', '--title', f"Copyist: {title}",
                        '--priority', '0' if failed else '-1', line],
                       capture_output=True, timeout=15)
    except Exception:
        pass


def open_pages(title_dir):
    """Pop the score (or the first PDF) open, each platform its way."""
    import glob as _g
    pdfs = sorted(_g.glob(os.path.join(title_dir, "* — score.pdf"))) or \
        sorted(_g.glob(os.path.join(title_dir, "*.pdf")))
    if not pdfs:
        return
    try:
        if sys.platform == 'darwin':
            subprocess.run(['open', pdfs[0]], timeout=15)
        elif sys.platform == 'win32':
            os.startfile(pdfs[0])
        else:
            subprocess.run(['xdg-open', pdfs[0]], timeout=15)
    except Exception:
        pass


def find_mscore():
    for c in MSCORE_CANDIDATES:
        if os.path.sep in c:
            if os.path.exists(c):
                return c
        else:
            from shutil import which
            if which(c):
                return c
    return None


def render_listen(listen_src, mp3, say, only=None, count_in=None,
                  lead=None, samples=None, on_progress=None, window=None):
    """Copyist synthesizes the listening document itself, then encodes.
    True with the MP3 in place (or, without ffmpeg, the WAV and a
    sentence). With a sample library the band plays real recorded
    instruments; a library that fails mid-render falls back to the
    plain synth and says so, because a build must land either way."""
    wav = mp3[:-4] + ".wav"
    try:
        _, _, _, lead_s = chartaudio.render(listen_src, wav, only=only,
                                            count_in=count_in,
                                            samples=samples,
                                            on_progress=on_progress,
                                            window=window if samples
                                            else None)
        if lead is not None:
            lead[0] = lead_s
    except SystemExit:
        raise
    except Exception as e:
        if samples:
            say("The sample library balked mid-render "
                f"({os.path.basename(samples)}: {e}) — the plain synth "
                "is covering this one.")
            ok = render_listen(listen_src, mp3, say, only=only,
                               count_in=count_in, lead=lead,
                               on_progress=on_progress)
            # tell the caller: the closing words must not say samples
            return 'synth' if ok else ok
        say(f"Copyist hit a wall rendering its own audio: {e}")
        return False
    if chartaudio.to_mp3(wav, mp3):
        os.remove(wav)
    else:
        how = ("brew install ffmpeg" if sys.platform == "darwin"
               else "winget install ffmpeg" if sys.platform == "win32"
               else "your package manager's ffmpeg")
        say(f"No ffmpeg here, so the listen stays a WAV — {how} "
            "gets MP3s.")
    return True


FACES = ('titleFontFace', 'subTitleFontFace', 'composerFontFace',
         'lyricistFontFace', 'partNameFontFace', 'instrumentNameFontFace',
         'tempoFontFace', 'rehearsalMarkFontFace', 'measureNumberFontFace',
         'staffTextFontFace', 'systemTextFontFace', 'lyricsOddFontFace',
         'lyricsEvenFontFace', 'chordSymbolAFontFace', 'dynamicsFontFace',
         'expressionFontFace', 'metronomeFontFace')

LOOKS = {
    'jazz': ('MuseJazz', 'MuseJazz Text', 'MuseJazz Text'),
    'handwritten': ('MuseJazz', 'MuseJazz Text', 'MuseJazz Text'),
    'engraved': ('Leland', 'Leland Text', 'Edwin'),
}


def parse_look(text):
    """The look: header — how the pages dress. A preset (jazz,
    handwritten, engraved) plus adjustments: landscape, staff <size>,
    measure numbers. Validated here so `check` refuses nonsense."""
    opts = {'preset': None, 'landscape': False, 'staff': None,
            'numbers': False}
    for piece in (p.strip() for p in text.split(',')):
        if piece in LOOKS:
            opts['preset'] = piece
        elif piece == 'landscape':
            opts['landscape'] = True
        elif piece == 'measure numbers':
            opts['numbers'] = True
        elif re.fullmatch(r'fit (?:on )?\d+ pages?', piece):
            opts['fit'] = int(re.search(r'\d+', piece).group())
        else:
            m = re.match(r'staff ([\d.]+)$', piece)
            if m and 1.0 <= float(m.group(1)) <= 3.0:
                opts['staff'] = float(m.group(1))
            elif m:
                sys.exit("chart: look: staff size is in millimetres of "
                         "spatium, 1.0 to 3.0 — 1.75 is the usual, "
                         "bigger is easier to read")
            else:
                sys.exit(f"chart: look: cannot read '{piece}' — the "
                         "looks are jazz, handwritten and engraved, "
                         "plus landscape, staff <size>, and "
                         "measure numbers")
    return opts


def write_style(look_text, outdir):
    """look: -> a MuseScore style file applied at render (-S). One more
    thing the future engraver absorbs; until then the pages can at
    least dress the way the chart says."""
    o = parse_look(look_text)
    lines = []
    if o['preset']:
        sym, mtext, face = LOOKS[o['preset']]
        lines += [f'<musicalSymbolFont>{sym}</musicalSymbolFont>',
                  f'<musicalTextFont>{mtext}</musicalTextFont>']
        lines += [f'<{f}>{face}</{f}>' for f in FACES]
    if o['staff']:
        lines.append(f'<Spatium>{o["staff"]:g}</Spatium>')
    if o['landscape']:
        lines += ['<pageWidth>11</pageWidth>',
                  '<pageHeight>8.5</pageHeight>',
                  '<pagePrintableWidth>10.2</pagePrintableWidth>']
    if o['numbers']:
        lines += ['<showMeasureNumber>1</showMeasureNumber>',
                  '<showMeasureNumberOne>0</showMeasureNumberOne>',
                  '<measureNumberInterval>1</measureNumberInterval>',
                  '<measureNumberSystem>0</measureNumberSystem>']
    if not lines:
        return None
    path = os.path.join(outdir, 'look.mss')
    with open(path, 'w', encoding='utf-8') as f:
        f.write('<?xml version="1.0" encoding="UTF-8"?>\n'
                '<museScore version="4.40">\n  <Style>\n    '
                + '\n    '.join(lines) + '\n  </Style>\n</museScore>\n')
    return path


def render(mscore, src, dst, style=None):
    """Render src to dst, judging by the output file. One retry — the
    MuseScore CLI is crashy in ways that do not repeat."""
    for _ in range(2):
        if os.path.exists(dst):
            os.remove(dst)
        cmd = [mscore, src, "-o", dst]
        if style:
            cmd += ["-S", style]
        subprocess.run(cmd, capture_output=True, timeout=300)
        if os.path.exists(dst):
            return True
    return False


def list_instruments(want):
    """chart.py instruments [filter] — what can sit in the band?"""
    names = sorted(chartc.HORNS)
    if want:
        names = [n for n in names if want in n]
        aliased = sorted(a for a in chartc.INSTRUMENT_ALIASES
                         if want in a
                         or want in chartc.INSTRUMENT_ALIASES[a])
        if not names and not aliased:
            say(f'Nothing here matches "{want}" — but any word still '
                'prints verbatim through text, so nobody is blocked. '
                'Ask for the instrument to be added; it takes a minute.')
            return
        if names:
            say(f'{chartc.n_of(len(names), "instrument")} matching "{want}": '
                + ", ".join(names) + ".")
        if aliased:
            say("Nicknames that work: " + ", ".join(
                f"{a} (that is {chartc.INSTRUMENT_ALIASES[a]})"
                for a in aliased) + ".")
    else:
        say(f"{len(chartc.HORNS)} instruments, piccolo to spoons, every "
            "voice included. Narrow it down: chart.py instruments bell "
            "— or try sax, voice, drum, cymbal, cello.")


LOGIC_ARTIC = "/Applications/Logic Pro.app/Contents/Resources/" \
    "Articulation Settings"


def run_keyswitches(argv):
    """chart keyswitches: the saved maps that tell Copyist what each
    keyswitch in a patch means, so a demo's articulations print.

        chart keyswitches                      the saved maps
        chart keyswitches show NAME            one map, key by key
        chart keyswitches set NAME KEY WORDS   name a key (C1, or 24)
        chart keyswitches from-logic           Logic's articulation sets
    """
    import plistlib
    ksdir = chartc.KS_DIR
    os.makedirs(ksdir, exist_ok=True)

    def path_for(name):
        for fn in os.listdir(ksdir):
            if os.path.splitext(fn)[0].lower() == name.lower():
                return os.path.join(ksdir, fn)
        return os.path.join(ksdir, name + ".txt")

    def load(p):
        out = {}
        if os.path.exists(p):
            for i, ln in enumerate(open(p, encoding='utf-8'), 1):
                ln = ln.strip()
                if ln and not ln.startswith('#'):
                    k, w = chartc.parse_ks_line(ln, f"line {i}")
                    out[k] = w
        return out

    def save(p, m, note=''):
        with open(p, 'w', encoding='utf-8') as f:
            if note:
                f.write(f"# {note}\n")
            for k in sorted(m):
                f.write(f"{chartdemo.midi_name(k)} {m[k]}\n")

    if not argv:
        names = sorted(os.path.splitext(f)[0] for f in os.listdir(ksdir)
                       if f.endswith('.txt'))
        if not names:
            say("No keyswitch maps saved yet. 'chart keyswitches set "
                "\"My Violins\" C1 legato' starts one, and 'chart "
                "keyswitches from-logic' brings in Logic's.")
        else:
            say(f"{len(names)} keyswitch map(s): " + "; ".join(names)
                + ". A band line uses one with: keyswitches \"NAME\".")
        return
    cmd = argv[0]
    if cmd == 'show' and len(argv) > 1:
        p = path_for(argv[1])
        m = load(p)
        if not m:
            say(f'No map called "{argv[1]}".')
            sys.exit(1)
        say(f'"{os.path.splitext(os.path.basename(p))[0]}": '
            + "; ".join(f"{chartdemo.midi_name(k)} (MIDI {k}) {w}"
                        for k, w in sorted(m.items())) + ".")
        return
    if cmd == 'set' and len(argv) > 3:
        p = path_for(argv[1])
        m = load(p)
        k, w = chartc.parse_ks_line(argv[2] + " " + " ".join(argv[3:]),
                                    "the key")
        m[k] = w
        save(p, m)
        say(f'Saved: in "{os.path.splitext(os.path.basename(p))[0]}", '
            f"{chartdemo.midi_name(k)} (MIDI {k}) is {w}. Every chart "
            "whose band line names this map now marks it.")
        return
    if cmd == 'from-logic':
        if not os.path.isdir(LOGIC_ARTIC):
            say("Logic Pro's articulation sets aren't on this Mac.")
            sys.exit(1)
        made, skipped = 0, []
        for root, _d, files in os.walk(LOGIC_ARTIC):
            for fn in sorted(files):
                if not fn.endswith('.plist'):
                    continue
                pl = plistlib.load(open(os.path.join(root, fn), 'rb'))
                names = {}
                for i, a in enumerate(pl.get('Articulations', [])):
                    names[int(a.get('ID', 1001 + i))] = a.get('Name', '')
                off = 12 * int(pl.get('OctaveOffset') or 0)
                m = {}
                for i, sw in enumerate(pl.get('Switches', [])):
                    if str(sw.get('Status', '')).replace(' ', '') != \
                            'NoteOn' or 'MB1' not in sw:
                        continue
                    nm = names.get(int(sw.get('ID', 1001 + i)))
                    if nm:
                        m[int(sw['MB1']) + off] = nm
                title = "Logic " + os.path.basename(root) + " - " + \
                    os.path.splitext(fn)[0]
                if m:
                    save(os.path.join(ksdir, title + ".txt"), m,
                         f"from {fn}, Logic Pro's own articulation set")
                    made += 1
                else:
                    skipped.append(title)
        say(f"Brought in {made} of Logic's articulation sets as keyswitch "
            "maps." + (f" {len(skipped)} switch by something other than "
                       "notes and were left out: " + ", ".join(skipped)
                       + "." if skipped else ""))
        return
    say("chart keyswitches: show NAME, set NAME KEY WORDS (like set "
        "\"My Violins\" C1 legato), or from-logic.")
    sys.exit(2)


def _named_by_title(out, home, name):
    """The interview asks the title; the folder and file were named from
    the MIDI file before it did. Answered differently, they follow the
    title (same folder depth, so the chart's demo path still holds),
    unless that name is taken."""
    import chartimport
    try:
        m = re.search(r'^title:\s*(.+)$', open(out, encoding='utf-8').read(),
                      re.M)
    except OSError:
        return out
    if not m:
        return out
    want = chartimport.safe_name(m.group(1).strip())
    if not want or want == name or os.path.exists(os.path.join(home, want)):
        return out
    folder = os.path.join(home, want)
    try:
        os.rename(os.path.join(home, name), folder)
        new = os.path.join(folder, want + '.chart')
        os.rename(os.path.join(folder, name + '.chart'), new)
    except OSError:
        return out
    say(f"Named it {want}, after its title.")
    return new


def run_import(argv):
    """chart import FILE [--into CHART] [--to FOLDER]: anything a writer
    has, in; a MIDI demo goes on to the interview. The last line names
    the chart made, so the app can open it ("chart: <path>")."""
    import chartimport
    if not argv or argv[0] in ('-h', '--help'):
        say("chart import FILE: a score (MusicXML or .mxl), a MIDI demo, "
            "or any text (ChordPro, a chord sheet, ABC, an iReal Pro "
            "link, lyrics) from any format. --into CHART adds words to "
            "a chart you have; --to FOLDER picks where the new tune's "
            "folder goes.")
        return
    path, into, to, pick = argv[0], None, None, None
    rest = argv[1:]
    # more MIDI files after the first: one tune, a file per instrument
    more = []
    while rest and not rest[0].startswith('--') and \
            rest[0].lower().endswith(('.mid', '.midi', '.kar', '.smf')):
        more.append(rest.pop(0))
    build_after = True
    if rest and rest[0] == '--list':
        # every song a playlist link or songbook file holds, numbered
        import textformats
        text, _how = textformats.read_text(path)
        songs = textformats.parse_all(text, os.path.basename(path))
        say(f"{chartc.n_of(len(songs), 'song')} in {os.path.basename(path)}:")
        for i, sg in enumerate(songs, 1):
            say(f"  {i}. {sg.get('title') or 'Untitled'}")
        say("Bring one in with: chart import FILE --song NAME (or its "
            "number)")
        return
    while rest:
        if rest[0] == '--song' and len(rest) > 1:
            pick, rest = rest[1], rest[2:]
        elif rest[0] == '--into' and len(rest) > 1:
            into, rest = rest[1], rest[2:]
        elif rest[0] == '--to' and len(rest) > 1:
            to, rest = rest[1], rest[2:]
        elif rest[0] == '--no-build':
            build_after, rest = False, rest[1:]
        else:
            say(f"I don't know '{rest[0]}' here; --song, --list, --into, "
                "--to and --no-build are the words import takes.")
            sys.exit(2)
    try:
        chart, find = chartimport.import_file(path, to, say=say,
                                              into=into, pick=pick)
    except chartimport.ImportTrouble as e:
        say(str(e))
        sys.exit(1)
    if chart == 'interview':
        import chartnew
        demos = [os.path.abspath(p) for p in [path] + more]
        for p in demos[1:]:
            if not os.path.exists(p):
                say(f"No MIDI file at {p}.")
                sys.exit(1)
        base = chartimport.safe_name(chartnew.common_title(demos))
        home = to or chartimport.charts_folder()
        name, n = base, 2
        # a name already taken gets a number, never an overwrite
        while os.path.exists(os.path.join(home, name, name + '.chart')):
            name, n = f"{base} {n}", n + 1
        if name != base:
            say(f"There is already a chart called {base}; this one is "
                f"{name}.")
        folder = os.path.join(home, name)
        os.makedirs(folder, exist_ok=True)
        out = os.path.join(folder, name + '.chart')
        cfg = load_cfg()
        chartnew.interview(out, demos,
                           composer=cfg.get('composer', ''), cfg=cfg)
        out = _named_by_title(out, home, name)
        if build_after and os.path.exists(out):
            # demo in, everything out: the chart builds as written
            say("Building it now.")
            sys.stdout.flush()
            subprocess.run([sys.executable, os.path.abspath(__file__),
                            out, 'build'])
        say(f"chart: {out}")
        return
    for line in find:
        line = line.strip()
        say(line[0].upper() + line[1:]
            + ("" if line.endswith(('.', '!', '?')) else "."))
    if into:
        say("The words are in, as comments beside their sections; "
            "nothing printed changes until you place them.")
    elif any(f.startswith('words only') for f in find):
        say("Next: open it and tell me the tune.")
    else:
        say("Build it to hear it and see the pages, or tell me the "
            "tune to reshape the form.")
    say(f"chart: {chart}")


def main():
    if len(sys.argv) > 1 and sys.argv[1] == 'instruments':
        list_instruments(" ".join(sys.argv[2:]).strip().lower())
        return

    if len(sys.argv) == 1 or sys.argv[1].lower() in ('help', '?'):
        say("Copyist chart — a song from played demo to proofread "
            "parts, by ear.")
        say("Start with a chart file: 'chart my-tune.chart' builds "
            "everything; add 'check' to just prove it, 'read' to hear "
            "a part, 'parts' for the band, 'new --demo take.mid' to "
            "start one from your playing.")
        say("Brand new? 'chart first.chart new' (Enter at the demo "
            "question), then 'chart first.chart edit' and say the tune, "
            "like: blues in F, swing at 140, head twice, solos for "
            "everybody, head out. Then 'chart first.chart' builds it.")
        say("Without a chart: 'chart import score.musicxml' brings in "
            "a file, 'chart settings' shows your defaults, 'chart "
            "sounds' the sample shelf, 'chart instruments' the band "
            "list, 'chart keyswitches' your saved maps.")
        say("The writer's guide is CHART-WRITING.md, next to the code "
            "and in your Copyist Charts folder; 'chart --help' lists "
            "every option.")
        return
    try:
        sys.stdout.reconfigure(errors='replace')   # a Windows console
    except Exception:                              # never kills a build
        pass
    if len(sys.argv) > 1 and sys.argv[1] == 'forget':
        import chartedit
        vocab = chartedit.load_vocab()
        word = " ".join(sys.argv[2:]).strip().lower()
        if not word:
            sys.exit("chart: forget wants the word, like: chart forget "
                     "twice")
        if word not in vocab:
            say(f"The desk was never taught '{word}'"
                + (f"; it knows {', '.join(sorted(vocab))}." if vocab
                   else "."))
            return
        meaning = vocab.pop(word)
        chartedit.save_vocab(vocab)
        say(f"Forgotten: '{word}' no longer means '{meaning}'.")
        return
    if len(sys.argv) > 1 and sys.argv[1] in ('settings', 'set'):
        run_settings(sys.argv[1:])
        return
    if len(sys.argv) > 1 and sys.argv[1] == 'sounds':
        sub = sys.argv[2] if len(sys.argv) > 2 else ''
        if sub in ('list', 'catalog', 'install', 'remove'):
            import chartsounds
            cfg = load_cfg()
            home = sounds_home(cfg)
            rest = " ".join(a for a in sys.argv[3:] if a != '--yes')
            if sub in ('list', 'catalog'):
                say(f"The sound catalog — the shelf lives in {home}:")
                for line in chartsounds.catalog_lines(home):
                    say(line)
                say("Install with: chart sounds install band (or all, or "
                    "names); change the place with chart set sounds_dir=")
            elif sub == 'install':
                chartsounds.install(rest or 'band', home)
            else:
                chartsounds.remove(rest, home, '--yes' in sys.argv)
            return
        run_sounds()
        return
    if len(sys.argv) > 1 and sys.argv[1] in ('import', 'i'):
        run_import(sys.argv[2:])
        return
    if len(sys.argv) > 1 and sys.argv[1] == 'embossers':
        names = embossers()
        if names is None:
            say("Embossing from Copyist needs the Mac's print system; on "
                "Windows, use the embosser's own software with the .brf.")
        elif not names:
            say("No printers on this computer yet. Add the embosser in "
                "System Settings, Printers and Scanners, then set it with "
                "chart set embosser=its name.")
        else:
            say("Printers this computer knows: " + ", ".join(names)
                + ". Pick the embosser with chart set embosser=its name.")
        return
    if len(sys.argv) > 1 and sys.argv[1] in ('keyswitches', 'ks'):
        run_keyswitches(sys.argv[2:])
        return
    class Parser(argparse.ArgumentParser):
        """One plain sentence for a typo, not a usage wall."""
        def error(self, message):
            import difflib
            verbs = [v for v in verb_arg.choices if len(v) > 1]
            m = re.search(r"invalid choice: '([^']*)'", message)
            if m:
                bad = m.group(1)
                # "chekc tune.chart": the typo landed where the chart goes
                words = [w for w in sys.argv[1:] if not w.startswith('-')]
                guess = bad
                if bad.lower().endswith('.chart') and words:
                    guess = words[0]
                near = difflib.get_close_matches(guess.lower(), verbs, n=1,
                                                 cutoff=0.5)
                sys.exit(f"chart: I don't know the command '{guess}'"
                         + (f" — did you mean {near[0]}?" if near else ".")
                         + " The commands: " + ", ".join(verbs) + ".")
            sys.exit(f"chart: {message}. 'chart.py --help' lists "
                     "everything.")

    ap = Parser(
        description="Compile a chart and make everything a writer "
                    "needs. 'chart import FILE' brings in a score, a "
                    "MIDI demo or words and chords; 'chart settings' "
                    "shows the defaults desk.")
    ap.add_argument('chart', help="the .chart file")
    verb_arg = ap.add_argument('command', nargs='?', default='build',
                    choices=['build', 'check', 'read', 'parts', 'diff',
                             'listen', 'braille', 'emboss', 'preview',
                             'new', 'edit',
                             'keys',
                             'drums', 'fold',
                             'b', 'c', 'r', 'p', 'd', 'l', 'n', 'e'],
                    help="build (default): everything; check: compile "
                         "only; read: speak the chart; parts: list the "
                         "band; diff: what changed since the last build; "
                         "listen: just the MP3; braille: just the braille; "
                         "new: interview a starter "
                         "chart into existence; edit: the roadmap "
                         "conversation — describe the tune, Copyist "
                         "writes the sections; fold: print twice-played "
                         "bars once, as repeats and a D.S. (--write puts "
                         "it in the chart). Each has a one-letter "
                         "shortcut: b c r p d l n e")
    ap.add_argument('--part', help='with read: one part, e.g. "trumpet 1"')
    ap.add_argument('--write', action='store_true',
                    help="with fold: write the folded road map into the "
                         "chart (the old chart is kept beside it)")
    ap.add_argument('--section', help="with read: just this section")
    ap.add_argument('--outdir', help="where the built files go "
                                     "(default: build, beside the chart)")
    ap.add_argument('--no-pages', action='store_true',
                    help="skip the PDFs")
    ap.add_argument('--no-listen', action='store_true',
                    help="skip the listening MP3")
    ap.add_argument('--look',
                    help='how the pages dress for this build: jazz, '
                         'handwritten, engraved or plain, plus any '
                         'adjustments a look: line takes')
    ap.add_argument('--paper',
                    help='braille paper for this build: standard, letter, '
                         'a4, or cells x lines like 32x25')
    ap.add_argument('--printer',
                    help='with emboss: the embosser, overriding the '
                         'setting')
    ap.add_argument('--bars',
                    help='only these bars, as printed: e.g. --bars 9-24; '
                         'all (the default) is the whole song')
    ap.add_argument('--parts',
                    help='only these: part names, score, "score and '
                         'parts", or parts — e.g. --parts "trumpet, alto"')
    ap.add_argument('--exports',
                    help='what this build makes, overriding the setting '
                         'once: any of pages, listen, braille, "braille '
                         'pages", read-alouds, or all — e.g. --exports '
                         '"pages, braille"')
    ap.add_argument('--solo',
                    help='also bounce an isolated listen of just these '
                         'parts, e.g. --solo "bari,trombone"')
    ap.add_argument('--count-in', type=int, nargs='?', const=1,
                    dest='count_in', metavar='BARS',
                    help="start the listen MP3 with this many bars of "
                         "click (default 1) — play along like a session")
    ap.add_argument('--from-bar', type=int, dest='from_bar',
                    help="also cut a listen MP3 starting at this bar "
                         "(your DAW's numbering) — no waiting through "
                         "the whole tune to proof the ending")
    ap.add_argument('--demo', action='append',
                    help="with new: the demo MIDI to scaffold the chart "
                         "around; say it again for each file when your "
                         "DAW exported one file per instrument")
    ap.add_argument('--labels', action='store_true',
                    help="with parts: one part label per line, for the "
                         "apps' pick lists")
    # "chart check song.chart" is how people say it too: the verb first.
    # Take either order rather than answering with a usage dump.
    verbs = verb_arg.choices
    argv = sys.argv[1:]
    words = [i for i, w in enumerate(argv) if not w.startswith('-')]
    if len(words) >= 2 and argv[words[0]] in verbs \
            and argv[words[1]] not in verbs:
        i, j = words[0], words[1]
        argv[i], argv[j] = argv[j], argv[i]
    args = ap.parse_args(argv)
    if args.exports:
        parse_exports(args.exports)     # a typo stops it before any work
    args.command = {'b': 'build', 'c': 'check', 'r': 'read',
                    'p': 'parts', 'd': 'diff', 'l': 'listen',
                    'n': 'new', 'e': 'edit'}.get(args.command,
                                                 args.command)
    cfg = load_cfg()
    # findings and read-alouds speak one numbering, the writer's choice
    chartc.SPOKEN = cfg.get('read_bars') or 'daw'

    if args.command == 'new':
        import chartnew
        chartnew.interview(args.chart, args.demo,
                           composer=cfg['composer'], cfg=cfg)
        # no demo: the band is named and the form isn't, so the roadmap
        # conversation goes on in the same breath rather than sending
        # the writer off to run 'edit'
        if os.path.exists(args.chart) and not re.search(
                r'^section ', open(args.chart, encoding='utf-8').read(),
                re.M):
            import chartedit
            chartedit.edit(args.chart, composer=cfg['composer'], cfg=cfg)
        return

    if args.command == 'keys':
        import chartkeys
        sys.exit(chartkeys.name_keys(args.chart))

    if args.command == 'fold':
        import chartfold
        if not os.path.exists(args.chart):
            sys.exit(f"chart: no file at '{args.chart}'.")
        chartfold.fold(args.chart, write=args.write, say=say)
        return

    if args.command == 'drums':
        import chartdrums
        sys.exit(chartdrums.name_drums(args.chart))

    if args.command == 'edit':
        import chartedit
        chartedit.edit(args.chart,
                       demo=args.demo[0] if args.demo else None,
                       composer=cfg['composer'], cfg=cfg)
        return

    path = args.chart
    if not os.path.exists(path):
        sys.exit(f"chart: no file at '{path}'.")
    # a demo or a score where a chart goes: say which door it takes,
    # never "something broke inside"
    low = path.lower()
    if low.endswith(('.mid', '.midi', '.kar', '.smf')):
        sys.exit(f"chart: {os.path.basename(path)} is a MIDI demo, not a "
                 "chart. Bring it in and it becomes one: chart.py import "
                 f"\"{path}\" (a few questions, then it builds).")
    if low.endswith(('.musicxml', '.xml', '.mxl', '.mscz')):
        sys.exit(f"chart: {os.path.basename(path)} is a score, not a "
                 f"chart. Bring it in: chart.py import \"{path}\".")
    base_dir = os.path.dirname(os.path.abspath(path))
    title_dir = args.outdir or os.path.join(base_dir, "build")
    spoken_dir = dest_dir(cfg, 'spoken_to', base_dir)
    pages_dir = dest_dir(cfg, 'pages_to', title_dir)
    listen_dir = dest_dir(cfg, 'listens_to', title_dir)

    if args.command == 'parts':
        chart = chartc.parse_chart(path)
        if args.labels:
            print("\n".join(b['label'] for b in chart['band']))
            return
        bits = []
        for b in chart['band']:
            inst = chartc.canonical_instrument(b['instrument'])
            name = (b['label'] if b['label'].lower() == inst
                    else f"{b['label']} ({inst})")
            if b.get('demo'):
                name += ", on the demo"
            bits.append(name)
        say(f"The band — {len(bits)} chairs: " + "; ".join(bits) + ".")
        return

    if args.command == 'read':
        argv = [path] + (['--part', args.part] if args.part else []) \
            + (['--section', args.section] if args.section else []) \
            + ['--bars', load_cfg().get('read_bars') or 'daw']
        sys.argv = ['chartread'] + argv
        chartread.main()
        return

    chart = chartc.parse_chart(path)
    # the same file-safe title the compiler writes its files under
    title = re.sub(r'\s*[/\\:]\s*', ' - ',
                   chart['header'].get('title', 'chart'))
    labels = [b['label'] for b in chart['band']]
    prev_dir = os.path.join(title_dir, "previous read-alouds")

    if args.command == 'diff':
        # first, what's been edited since the last build: the chart now
        # against the text that build was made from — what a rebuild
        # would change, said before you make it
        edits = chart_edits(os.path.join(title_dir, "built from.chart"),
                            path)
        if edits:
            say(f"Since the last build you've changed {len(edits)} "
                f"{'line' if len(edits) == 1 else 'lines'} of the chart; "
                "build to hear and see them:")
            for e_ in edits:
                say(e_)
        sentences, had = diff_readalouds(prev_dir, base_dir, title, labels)
        if edits:
            if had and sentences:
                say("And between the last two builds:")
                for s_ in sentences:
                    say(s_)
            return
        if not had:
            say("Nothing to compare yet — the diff needs two builds.")
        elif not sentences:
            say("Nothing changed since the last build.")
        else:
            say(f"{len(sentences)} "
                f"{'change' if len(sentences) == 1 else 'changes'} "
                "since the last build:")
            for s in sentences:
                say(s)
        return

    # what this build makes: the setting, or --exports for this once;
    # listen and braille are the one-thing commands
    ex = parse_exports(args.exports or cfg['exports'])
    if args.no_pages:
        ex.discard('pages')
    if args.no_listen:
        ex.discard('listen')
    if args.command == 'listen':
        ex = {'listen'}
    elif args.command == 'preview':
        ex = set()
    elif args.command == 'braille':
        ex = {'braille'} | ({'braille pages'} & parse_exports(
            args.exports or cfg['exports']))
    elif args.command == 'emboss':
        if not (args.printer or cfg['embosser']):
            sys.exit("chart: which embosser? 'chart embossers' lists the "
                     "printers; set one with chart set embosser=NAME, or "
                     "pass --printer.")
        ex = {'braille'}
    do_reads = 'read-alouds' in ex

    # remember which chart text produced the previous build, so a source
    # diff is always possible
    built_from = os.path.join(title_dir, "built from.chart")
    os.makedirs(title_dir, exist_ok=True)
    import shutil
    # the snapshot is a nicety for the diff — a cloud file that is not
    # local yet (or any copy hiccup) must never kill the build itself
    try:
        if os.path.exists(built_from):
            os.makedirs(prev_dir, exist_ok=True)
            shutil.copy2(built_from,
                         os.path.join(prev_dir,
                                      "previous built from.chart"))
    except OSError as e:
        say(f"Could not snapshot the previous source ({e}) — "
            "the build carries on; only the diff loses its memory.")

    # ---- check / build: compile first, loudly, then prove the arithmetic
    chartc.LISTEN_OPTS.update({k[7:]: cfg.get(k, 'yes') != 'no'
                               for k in LISTEN_KEYS})
    tk = str(cfg.get('listen_take', 'new') or 'new').strip().lower()
    if tk == 'same':
        chartc.TAKE = ''
    elif tk.isdigit():
        chartc.TAKE = tk
    else:
        import secrets
        chartc.TAKE = str(1 + secrets.randbelow(9999))
    chartc.TAKE_KEPT = tk.isdigit()
    chartc.LISTENING = ('listen' in ex and args.command
                        not in ('check', 'preview'))
    written = chartc.compile_chart(path, title_dir)
    try:
        shutil.copy2(path, built_from)
    except OSError as e:
        say(f"Could not snapshot the chart source ({e}) — "
            "the build carries on.")
    bad = verify_measures(written)
    if bad:
        for b in bad[:10]:
            say("broken measure: " + b)
        sys.exit(f"chart: {chartc.n_of(len(bad), 'measure')} do not add up — that is a "
                 "converter bug, not your chart. Report the lines above.")
    try:
        import chartfold
        hint = chartfold.hint(path, written)
    except Exception:
        hint = None             # a hint never stops a build
    if hint:
        say(hint)
    if chart['header'].get('look'):
        parse_look(chart['header']['look'])   # refuse nonsense in check
    if args.command == 'check':
        say("The chart compiles and every measure adds up. Nothing "
            "rendered — that was a check.")
        stale = [f for f in glob.glob(
                     os.path.join(dest_dir(cfg, 'spoken_to', base_dir),
                                  f"{title} — *read aloud.txt"))
                 if os.path.getmtime(f) < os.path.getmtime(path)]
        if stale:
            say("Heads up: the saved read-alouds are older than this "
                "chart — 'read' speaks the current version, and a "
                "build refreshes the files.")
        return

    # ---- the export picker: parts and bars, for this build
    try:
        rng = chartexcerpt.bar_range(args.bars)
    except ValueError as e:
        sys.exit(f"chart: {e}")
    if rng:
        # bars past the end used to "export" nothing and report success
        score = next((w for w in written if is_score(w)), None)
        try:
            xml = open(score, encoding='utf-8').read() if score else ''
            part = re.search(r'<part\b.*?</part>', xml, re.S)
            # the last printed number: a chart numbered like its demo
            # starts past one (numbering: demo)
            nums = [int(n) for n in re.findall(
                r'<measure\b[^>]*\bnumber="(\d+)"', part.group(0))] \
                if part else []
            last = max(nums, default=0)
        except OSError:
            last = 0
        if last and rng[0] > last:
            sys.exit(f"chart: the chart has {last} bars, so there is no "
                     f"bar {rng[0]} to start from.")
        if last and rng[1] > last:
            say(f"The chart ends at bar {last}, so this exports bars "
                f"{rng[0]} to {last}.")
            rng = (rng[0], last)
    sel = select_parts(args.parts, labels)
    import tempfile
    excerpt_dir = tempfile.mkdtemp(prefix='copyist-excerpt-')
    if args.command != 'preview' and (rng or sel['labels'] is not None
                                      or not sel['score']):
        say("Exporting " + describe_pick(rng, sel) + ".")

    # ---- read-alouds, next to the chart where the writer lives.
    # snapshot the outgoing read-alouds so the new build has something
    # to answer "what changed?" against
    if do_reads:
        for label in labels:
            cur = os.path.join(spoken_dir,
                               f"{title} — {label} part, read aloud.txt")
            if os.path.exists(cur):
                # made only when there is something to keep: a first
                # build left an empty folder behind
                os.makedirs(prev_dir, exist_ok=True)
                shutil.copy2(cur, prev_dir)

    read_list = ([l for l in labels if sel['labels'] is None
                  or l in sel['labels']]
                 + ([None] if sel['score'] else [])) if do_reads else []
    for ri, label in enumerate(read_list):
        progress(2 + 10 * ri / max(len(read_list), 1),
                 f"speaking the {label} part" if label
                 else "speaking the form")
        argv = [path] + (['--part', label] if label else []) \
            + ['--bars', cfg.get('read_bars') or 'daw']
        name = (f"{title} — {label} part, read aloud.txt" if label
                else f"{title} — form, read aloud.txt")
        out = os.path.join(spoken_dir, name)
        old_stdout, sys.stdout = sys.stdout, open(out, 'w', encoding='utf-8')
        try:
            sys.argv = ['chartread'] + argv
            chartread.main()
        finally:
            sys.stdout.close()
            sys.stdout = old_stdout
    if do_reads:
        say("Read-alouds written for " + (
            "the part" if len(labels) == 1 else
            f"all {len(labels)} parts") + " and the form.")

    # ---- the blast radius: what did this build change?
    sentences, had = ((diff_readalouds(prev_dir, spoken_dir, title,
                                       labels))
                      if do_reads else ([], False))
    if had:
        if not sentences:
            say("Nothing changed since the last build.")
        elif len(sentences) <= 12:
            say(f"{len(sentences)} "
                f"{'change' if len(sentences) == 1 else 'changes'} "
                "since the last build:")
            for s in sentences:
                say(s)
        else:
            say(f"{len(sentences)} changes since the last build — run "
                "the diff command for the full list.")

    # ---- pages and the listen file, both Copyist's own. MuseScore,
    # when a machine happens to have it, is only a quiet net under an
    # engraver crash; nobody is told they need it, because they don't.
    mscore = find_mscore()

    look = args.look or chart['header'].get('look') or cfg['look'] or None
    # 'pages: 5' — the writer's page target for every part: the engraver
    # brings the staff down until each part fits, and says so
    want_pages = chart['header'].get('pages')
    if want_pages:
        m_ = re.fullmatch(r'(\d+)(?:\s*pages?)?', want_pages.strip())
        if not m_ or int(m_.group(1)) < 1:
            sys.exit(f"chart: pages: '{want_pages}' — say how many pages a "
                     "part may take, like 'pages: 5'")
        look = ((look + ', ') if look else '') + f"fit {m_.group(1)} pages"
    if args.look:
        parse_look(args.look)                  # refuse nonsense early
    look_style = write_style(look, title_dir) if look else None
    if 'pages' in ex:
        say("Drawing the pages.")
    pages = 0
    borrowed = []
    failed = []
    listen_src = None
    to_draw = [w for w in written if w.endswith('.musicxml')
               and '— for listening' not in w]
    listen_src = next((w for w in written if w.endswith('.musicxml')
                       and '— for listening' in w), None)
    # the export picker: which parts, which bars
    # the compiler writes the part files in band order, so each one
    # maps to its chart label by place
    part_files = [w for w in to_draw if not is_score(w)]
    label_of = (dict(zip(part_files, labels))
                if len(part_files) == len(labels) else {})
    to_draw = [w for w in to_draw if picked(w, label_of, sel)]
    # the listening file names its players as the parts do
    player_of = {}
    for f, lab in label_of.items():
        try:
            import chartbraille
            names = chartbraille.document_parts(
                open(f, encoding='utf-8').read())
            if names:
                player_of[lab.lower()] = names[0][1]
        except OSError:
            pass
    if rng:
        to_draw = [excerpt_file(w, rng, excerpt_dir) for w in to_draw]
        to_draw = [w for w in to_draw if w]
    def page_of(src):
        return os.path.join(pages_dir,
                            os.path.basename(src)[:-len('.musicxml')]
                            + '.pdf')

    def draw(src):
        try:
            return chartengrave.engrave(src, page_of(src), look=look)
        except Exception as e:
            return False, f"engraver error: {e} (report that)"
    # every part drawn on its own core at once
    drawn = {}
    if 'pages' in ex and to_draw:
        progress(12, f"drawing {len(to_draw)} page file(s)")
        drawn = dict(zip(to_draw, par_map(draw, to_draw)))
    for src in to_draw:
        if 'pages' not in ex:
            continue
        progress(12 + 13 * pages / max(len(to_draw), 1),
                 "drawing " + os.path.basename(src)
                 .replace('.musicxml', ''))
        dst = page_of(src)
        ok, why = drawn.get(src) or draw(src)
        if ok:
            pages += 1
            if why:
                say(os.path.basename(src).replace('.musicxml', '')
                    .split(' — ')[-1] + ": " + why + ".")
            continue
        if mscore and render(mscore, src, dst, style=look_style):
            pages += 1
            borrowed.append((os.path.basename(src)
                             .replace('.musicxml', ''), why))
        else:
            failed.append(os.path.basename(src) + f" ({why})"
                          if why else os.path.basename(src))
    if 'pages' in ex:
        # a PDF is not a page: count the sheets (it said "8 pages" for
        # eight PDFs holding 24)
        sheets = 0
        for src in to_draw:
            try:
                sheets += len(re.findall(rb'/Type /Page\b(?!s)',
                                         open(page_of(src), 'rb').read()))
            except OSError:
                pass
        said = (f"{chartc.n_of(pages, 'PDF')}, "
                f"{chartc.n_of(sheets, 'page')} in all" if sheets
                else chartc.n_of(pages, 'PDF'))
        if borrowed:
            say(f"{said} — Copyist drew "
                f"{pages - len(borrowed)} itself; MuseScore covered "
                + ", ".join(f"{n} — {w}" for n, w in borrowed) + ".")
        else:
            say(f"{said}, every one Copyist's own ink — no "
                "MuseScore anywhere in this build.")
        if failed:
            say("No page for " + ", ".join(failed) + ".")

    if args.command == 'preview':
        # a sample page in a look, to choose by seeing it: the first
        # few bars of the first thing picked
        first = to_draw[0] if to_draw else None
        if first and not rng:
            first = excerpt_file(first, (1, 8), excerpt_dir) or first
        name = (look or 'the chart\'s own look').split(',')[0].strip()
        dst = os.path.join(pages_dir, f"{title} — look preview, {name}.pdf")
        ok, why = (chartengrave.engrave(first, dst, look=look)
                   if first else (False, "nothing picked"))
        if ok:
            say(f"Sample page in the {name} look: {dst}")
        else:
            say(f"No sample page — {why}.")
        return

    if ex & {'braille', 'braille pages'}:
        import chartbraille
        try:
            page = chartbraille.paper(args.paper or cfg['braille_page'])
        except ValueError as e:
            sys.exit(f"chart: {e}")
        made, doubts = make_braille(to_draw, title,
                                    dest_dir(cfg, 'braille_to', title_dir),
                                    ex, page=page)
        if args.command == 'emboss':
            bad = {d.split(':')[0] for d in doubts}
            if bad:
                say("Holding back from the embosser what the proofreader "
                    "disagrees with — no wasted paper.")
            emboss([f for f in made if not any(
                        os.path.basename(f).endswith(f' — {b}.brf')
                        for b in bad)],
                   args.printer or cfg['embosser'], title)

    extra = ex & {'ireal', 'midi', 'chords'}
    if extra:
        # out to what musicians pass around: iReal Pro, a DAW, paper
        import chartexport
        made_x = []
        try:
            if 'ireal' in extra:
                made_x += chartexport.write_ireal(chart, title_dir, title)
            if 'chords' in extra:
                made_x += chartexport.write_chords(chart, title_dir, title)
            if 'midi' in extra and listen_src:
                made_x += chartexport.write_midi(listen_src, title_dir,
                                                 title)
        except Exception as e:
            say(f"An export stumbled ({e}); the rest of the build stands.")
        words = {'ireal': "an iReal Pro link (open the .html on your phone "
                          "and tap it)",
                 'midi': "the band as MIDI, one track per player",
                 'chords': "a chord sheet"}
        if made_x:
            say("Also made " + ", ".join(words[k] for k in
                                           ('ireal', 'midi', 'chords')
                                           if k in extra) + ".")

    if 'listen' in ex and listen_src and (rng or sel['labels']):
        listen_excerpt(listen_src, title, listen_dir, rng, sel, cfg,
                       args.count_in, player_of)
    elif 'listen' in ex and listen_src:
        band = resolve_sounds(cfg)
        robot = os.path.join(listen_dir,
                             f"{title} — chart as written "
                             "(robot horns).mp3")
        played = os.path.join(listen_dir,
                              f"{title} — chart as written.mp3")
        mp3 = played if band else robot
        stale = robot if band else played
        lead = [0.0]
        got = render_listen(listen_src, mp3, say, count_in=args.count_in,
                            lead=lead, samples=band,
                            on_progress=lambda f, w:
                            progress(25 + 70 * f, w))
        if got == 'synth':
            # the shelf failed mid-render: say so plainly at the end too,
            # never "real recorded instruments" over the synth
            band = None
        if got:
            if os.path.exists(stale) and os.path.exists(mp3):
                os.remove(stale)       # the other band's old take
            countin_words = (f", after {chartc.n_of(args.count_in, 'bar')} of "
                             "count-in" if args.count_in else "")
            # under "as played" slashes the listen plays the take, not
            # the page: say so, or "the page is wrong" sends him hunting
            take = bool(chartc.LISTEN_ONLY and any(
                chartc.LISTEN_ONLY.values()))
            what = ("your own take under the slashes, and exactly what "
                    "the pages say everywhere else" if take else
                    "exactly what the pages say")
            if band:
                played_on = ("the sample shelf" if os.path.isdir(band)
                             else os.path.splitext(
                                 os.path.basename(band))[0])
                say("The listen file is ready — the band plays real "
                    f"recorded instruments ({played_on}), "
                    + what + countin_words
                    + ". Anywhere a written part sounds wrong, the page "
                    "is wrong.")
            elif got == 'synth':
                say("The listen file is ready, but on the plain synth: "
                    "the sample shelf failed partway (the reason is "
                    "above). That's a Copyist bug; report it.")
            else:
                say("The listen file is ready — Copyist's own robot "
                    "horns playing exactly what the pages say"
                    + countin_words
                    + ". Anywhere it sounds wrong, the page is wrong.")
        elif mscore and render(mscore, listen_src, mp3):
            say("Copyist's own render failed (report that), so MuseScore "
                "played this one — the old robot horns.")
        else:
            say("No listen MP3 this time — Copyist's render failed and "
                "MuseScore is not here to cover it. Report this.")

        # a trimmed listen: proof the ending without the commute
        if args.from_bar and os.path.exists(mp3):
            from shutil import which
            if which('ffmpeg') is None:
                say("No ffmpeg here, so no trimmed listen — brew install "
                    "ffmpeg gets it.")
            else:
                countin = int(chart['header'].get('countin', 0))
                off = chartc.page_offset(chart['header']) or 0
                printed = max(1 + off, args.from_bar - countin + off)
                # the player's own walk: repeats and voltas included,
                # and by construction it matches the rendered audio
                seconds = chartaudio.first_bar_seconds(listen_src,
                                                       printed)
                if seconds is not None:
                    seconds += lead[0]
                if seconds is None:
                    say(f"The pages have no bar {printed}, so no trim — "
                        "the full MP3 stands.")
                    return
                cut = os.path.join(
                    listen_dir, f"{title} — listen from bar "
                               f"{args.from_bar}.mp3")
                subprocess.run(['ffmpeg', '-y', '-hide_banner',
                                '-ss', f'{seconds:.2f}', '-i', mp3, cut],
                               capture_output=True)
                if os.path.exists(cut):
                    say(f"Trimmed listen ready, starting at bar "
                        f"{args.from_bar}.")
                else:
                    say("ffmpeg refused the trim; the full MP3 stands.")

    if args.solo and listen_src:
        wanted = [w.strip() for w in args.solo.split(',') if w.strip()]
        nice = " + ".join(wanted)
        wanted = [player_of.get(w.lower(), w) for w in wanted]
        mp3 = os.path.join(listen_dir,
                           f"{title} — listen, {nice}.mp3")
        try:
            if render_listen(listen_src, mp3, say, only=wanted,
                             samples=resolve_sounds(cfg)):
                say(f"Isolated listen ready: {nice}, alone.")
        except SystemExit:
            say(f'No parts matched --solo "{args.solo}" — '
                "try the parts command for the exact names.")

    if args.command == 'build':
        say(where_it_all_is(title_dir, pages_dir, listen_dir, spoken_dir,
                            title, ex, base_dir,
                            dest_dir(cfg, 'braille_to', title_dir)))
    say("Done. Proof it by ear before a single player sees it.")
    tname = os.path.splitext(os.path.basename(path))[0]
    if cfg['notify'] == 'yes':
        notify_build(tname, f"Built: {say_exports(ex)}.")
    progress(100, "done")
    if cfg['open'] == 'yes' and pages:
        open_pages(pages_dir)
    marker = os.path.expanduser("~/.config/copyist/welcomed")
    if args.command == 'build' and not os.path.exists(marker):
        try:
            os.makedirs(os.path.dirname(marker), exist_ok=True)
            open(marker, "w").write("hello\n")
            say("And since that was your first full build: 'read' "
                "speaks any part any time, the findings file next to "
                "the pages keeps everything I noticed, and every "
                "rebuild tells you exactly what changed. Welcome to "
                "the copy desk.")
        except OSError:
            pass


if __name__ == '__main__':
    try:
        main()
    except (SystemExit, KeyboardInterrupt):
        raise
    except Exception as e:
        # the house rule: every error is one sentence. The whole story
        # goes to a file for whoever chases it.
        import traceback
        spot = os.path.expanduser('~/.config/copyist/last-error.txt')
        where = ""
        try:
            os.makedirs(os.path.dirname(spot), exist_ok=True)
            with open(spot, 'w', encoding='utf-8') as f:
                f.write(traceback.format_exc())
            where = f" The full story is in {spot}."
        except OSError:
            pass
        sys.exit(f"chart: something broke inside — "
                 f"{type(e).__name__}: {e}.{where} That is a bug in "
                 "Copyist, not in your chart.")
