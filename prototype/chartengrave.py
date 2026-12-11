#!/usr/bin/env python3
"""chartengrave — Copyist draws its own pages.

Stage two of the MuseScore exit: a PDF engraver for the bounded
MusicXML subset Copyist itself emits. Version one takes every
single-staff part — clefs, keys, meters and their mid-chart changes,
beams, ties, slurs, tuplets, articulations, ghosts in parentheses,
slash and kick notation, cue-size notes, lyrics with melisma lines,
chord symbols, dynamics, texts, rehearsal boxes, repeats with volta
brackets, multirests with their counts — and declines, in a sentence,
what it cannot yet draw (grand staves, and material lifted from someone
else's engraving). Pure stdlib; the PDF is written by hand, words in
the PDF's own standard fonts, music glyphs as vector paths.

The quality bar is a page a player reads without comment. The beauty
bar comes with iteration — this file is where fonts, spacing and every
"how it looks" question become Copyist settings instead of another
program's style sheet.
"""
import os
import re
import zlib

# ------------------------------------------------------------ geometry

SP = 5.0                    # spatium: half the gap ladder of everything
STAFF = 4 * SP              # five lines
PAGE_W, PAGE_H = 612, 792   # letter, points
MARGIN = 46
SYS_GAP = 13 * SP           # lyrics below one staff, headers above the next
LYRIC_Y = 4.8 * SP          # verse 1's baseline under the staff
LYRIC_SIZE = 10.0           # words a singer reads at a glance (was 8.5)
VERSE_STEP = 2.4 * SP       # each later verse a line further down
TITLE_H = 70

STEPS = {'C': 0, 'D': 1, 'E': 2, 'F': 3, 'G': 4, 'A': 5, 'B': 6}

# staff position (line/space index from bottom line, in half-spaces) of
# middle C for each clef
CLEF_C4 = {'G': -2, 'G8': 5, 'F': 10, 'C': 4, 'C4': 6, 'percussion': -2}

DUR_HEADS = {'whole': 'whole', 'half': 'half'}
FLAGS = {'eighth': 1, '16th': 2, '32nd': 3, '64th': 4}
TYPE_ORDER = ['whole', 'half', 'quarter', 'eighth', '16th', '32nd', '64th']


def step_pos(step, octave, clef):
    """Vertical position in half-spaces above the bottom line."""
    return CLEF_C4.get(clef, -2) + (octave - 4) * 7 + STEPS[step]


# ------------------------------------------------------------ the font

# SMuFL names -> codepoints. One em is four staff spaces, glyphs are
# registered to their staff lines — the font was designed for exactly
# this use.
SMUFL = {
    'gClef': 0xE050, 'gClef8vb': 0xE052, 'cClef': 0xE05C, 'fClef': 0xE062, 'percClef': 0xE069,
    'metNoteQuarterUp': 0xECA5, 'metNoteHalfUp': 0xECA3,
    'metNote8thUp': 0xECA7, 'metNote16thUp': 0xECA9, 'metAugmentationDot': 0xECB7,
    'flat': 0xE260, 'natural': 0xE261, 'sharp': 0xE262,
    'dblSharp': 0xE263, 'dblFlat': 0xE264,
    'wholeHead': 0xE0A2, 'halfHead': 0xE0A3, 'blackHead': 0xE0A4,
    'xHead': 0xE0A9, 'circleXHead': 0xE0B3, 'diamondHead': 0xE0DB,
    'triangleHead': 0xE0BE, 'slashedHead': 0xE0CF,
    'restW': 0xE4E3, 'restH': 0xE4E4, 'restQ': 0xE4E5,
    'rest8': 0xE4E6, 'rest16': 0xE4E7, 'rest32': 0xE4E8,
    'flag8U': 0xE240, 'flag8D': 0xE241,
    'flag16U': 0xE242, 'flag16D': 0xE243,
    'flag32U': 0xE244, 'flag32D': 0xE245,
    'brace': 0xE000, 'dot': 0xE1E7, 'repeat1Bar': 0xE500,
    'marcato': 0xE4AC, 'accent': 0xE4A0, 'stacc': 0xE4A2,
    'fermata': 0xE4C0,
    'ornamentTrill': 0xE566, 'wiggleTrill': 0xEAA4,
    'staccatissimo': 0xE4A6, 'loure': 0xE4B2, 'spiccato': 0xE4A8,
    'upBow': 0xE612, 'downBow': 0xE610, 'openMark': 0xE5E7,
    'stoppedMark': 0xE5E5, 'harmonic': 0xE614,
    'breath': 0xE4CE, 'caesura': 0xE4D1,
    'mordent': 0xE56D, 'shortTrill': 0xE56C,
    'turn': 0xE567, 'turnInverted': 0xE568,
    'dyn_p': 0xE520, 'dyn_m': 0xE521, 'dyn_f': 0xE522, 'dyn_r': 0xE523,
    'dyn_s': 0xE524, 'dyn_z': 0xE525, 'dyn_n': 0xE526,
    'pedalPed': 0xE650, 'pedalUp': 0xE655,
    'segno': 0xE047, 'coda': 0xE048,
    'tremolo1': 0xE220, 'tremolo2': 0xE221, 'tremolo3': 0xE222,
    'tenuto': 0xE4A4,
    'dynP': 0xE520, 'dynF': 0xE522, 'dynMP': 0xE52C, 'dynMF': 0xE52D,
    'dynPP': 0xE52B, 'dynFF': 0xE52F, 'dynSFZ': 0xE539, 'dynFP': 0xE534,
}
for _d in range(10):
    SMUFL[f'ts{_d}'] = 0xE080 + _d

import struct


class MusicFont:
    """A SMuFL OpenType font, whole-file embedded: cmap for glyph ids,
    hmtx for widths, the em taken from head."""

    def __init__(self, path):
        self.data = open(path, 'rb').read()
        n = struct.unpack('>H', self.data[4:6])[0]
        self.tables = {}
        for i in range(n):
            off = 12 + 16 * i
            tag = self.data[off:off + 4].decode('latin-1')
            toff, tlen = struct.unpack('>II', self.data[off + 8:off + 16])
            self.tables[tag] = (toff, tlen)
        h = self.tables['head'][0]
        self.upem = struct.unpack('>H', self.data[h + 18:h + 20])[0]
        self.cmap = self._cmap()
        self.adv = self._hmtx()
        self.gids = {name: self.cmap.get(cp)
                     for name, cp in SMUFL.items()}

    def _cmap(self):
        data = self.data
        off, _ = self.tables['cmap']
        n = struct.unpack('>H', data[off + 2:off + 4])[0]
        best = None
        for i in range(n):
            pid, eid, sub = struct.unpack(
                '>HHI', data[off + 4 + 8 * i:off + 12 + 8 * i])
            fmt = struct.unpack('>H', data[off + sub:off + sub + 2])[0]
            if fmt in (4, 12):
                best = (fmt, off + sub)
                if fmt == 12:
                    break
        cmap = {}
        fmt, s = best
        if fmt == 12:
            ngroups = struct.unpack('>I', data[s + 12:s + 16])[0]
            for g in range(ngroups):
                a, b, gid = struct.unpack(
                    '>III', data[s + 16 + 12 * g:s + 28 + 12 * g])
                for cp in range(a, b + 1):
                    cmap[cp] = gid + (cp - a)
        else:
            segx2 = struct.unpack('>H', data[s + 6:s + 8])[0]
            segs = segx2 // 2
            ends = struct.unpack(f'>{segs}H', data[s + 14:s + 14 + segx2])
            starts = struct.unpack(
                f'>{segs}H', data[s + 16 + segx2:s + 16 + 2 * segx2])
            deltas = struct.unpack(
                f'>{segs}h', data[s + 16 + 2 * segx2:s + 16 + 3 * segx2])
            rpos = s + 16 + 3 * segx2
            rngs = struct.unpack(f'>{segs}H', data[rpos:rpos + segx2])
            for i in range(segs):
                for cp in range(starts[i], min(ends[i], 0xFFFF) + 1):
                    if rngs[i] == 0:
                        gid = (cp + deltas[i]) & 0xFFFF
                    else:
                        ga = rpos + 2 * i + rngs[i] + 2 * (cp - starts[i])
                        gid = struct.unpack('>H', data[ga:ga + 2])[0]
                        if gid:
                            gid = (gid + deltas[i]) & 0xFFFF
                    if gid:
                        cmap[cp] = gid
        return cmap

    def _hmtx(self):
        hh = self.tables['hhea'][0]
        nm = struct.unpack('>H', self.data[hh + 34:hh + 36])[0]
        off = self.tables['hmtx'][0]
        return [struct.unpack('>H', self.data[off + 4 * i:off + 4 * i + 2])[0]
                for i in range(nm)]

    def width(self, name, size):
        gid = self.gids.get(name)
        if gid is None:
            return 0
        adv = self.adv[gid] if gid < len(self.adv) else self.adv[-1]
        return adv * size / self.upem


_FONT_CACHE = {}


def load_font(fname):
    """An OTF by file name, from the repo's fonts/ first, else the
    MuseScore bundle; None means the fallback carries on."""
    if fname in _FONT_CACHE:
        return _FONT_CACHE[fname]
    here = os.path.dirname(os.path.abspath(__file__))
    for p in (os.path.join(here, '..', 'fonts', fname),
              '/Applications/MuseScore 4.app/Contents/Resources/fonts/'
              + fname):
        if os.path.exists(p):
            try:
                _FONT_CACHE[fname] = MusicFont(p)
            except Exception:
                _FONT_CACHE[fname] = None
            return _FONT_CACHE[fname]
    _FONT_CACHE[fname] = None
    return None


def music_font():
    return load_font('Leland.otf')


# every look dresses the words in its own hand: Edwin is Leland's
# own text companion (the default and the engraved look), MuseJazz
# Text is the classic jazz chart hand, Petaluma Script the looser
# handwritten one. 'plain' keeps the built-in Helvetica.
FACE_FAMILIES = {
    'edwin': ('Edwin-Roman.otf', 'Edwin-Bold.otf', 'Edwin-Italic.otf'),
    'jazz': ('MuseJazzText.otf',) * 3,
    'handwritten': ('PetalumaScript.otf',) * 3,
}


def text_faces(look):
    words = (look or '').lower()
    if 'plain' in words:
        return {}
    fam = 'edwin'
    if 'jazz' in words:
        fam = 'jazz'
    if 'handwritten' in words:
        fam = 'handwritten'
    reg, bold, ital = FACE_FAMILIES[fam]
    faces = {}
    for tag, fn in (('H', reg), ('HB', bold), ('HO', ital),
                    ('TB', bold), ('TBI', ital)):
        f = load_font(fn)
        if f:
            faces[tag] = f
    return faces


# ------------------------------------------------------------ pdf bones


class Pdf:
    """A hand-rolled multi-page PDF: standard fonts, path graphics."""

    FONTS = {'H': 'Helvetica', 'HB': 'Helvetica-Bold',
             'HO': 'Helvetica-Oblique', 'TI': 'Times-Italic',
             'TB': 'Times-Bold', 'TBI': 'Times-BoldItalic'}

    def __init__(self, scale=1.0, music=None, faces=None,
                 page=(PAGE_W, PAGE_H)):
        self.page = page
        self.pages = []
        self.buf = []
        self.scale = scale
        self.music = music
        self.faces = faces or {}
        self.face_res = {}          # font object -> /FE<n> resource
        for f in self.faces.values():
            if id(f) not in self.face_res:
                self.face_res[id(f)] = f"FE{len(self.face_res)}"

    _jp_cache = []          # loaded once per process, shared

    def _jp(self):
        """The CJK fallback face (Noto Sans JP, OFL, in fonts/) —
        loaded only the first time a page actually needs it, so a
        chart that never sings in kana never pays for it."""
        if not Pdf._jp_cache:
            Pdf._jp_cache.append(load_font('NotoSansJP-Regular.otf'))
        return Pdf._jp_cache[0]

    def _face_for(self, face, cp):
        """The face that can draw this codepoint: the look's own face,
        else the CJK fallback — a singer's kana must never silently
        vanish from the page (the Baka Mitai lesson, 2026-09-22)."""
        if face.cmap.get(cp):
            return face
        if cp >= 0x2E80:
            jp = self._jp()
            if jp and jp.cmap.get(cp):
                if id(jp) not in self.face_res:
                    self.face_res[id(jp)] = f"FE{len(self.face_res)}"
                    self.faces['JPFALL'] = jp
                return jp
        return face

    def tw(self, s, size, font='H'):
        """The real width of s in the embedded face, or the built-in
        estimate."""
        face = self.faces.get(font)
        if face:
            total = 0.0
            for c in s:
                f = self._face_for(face, ord(c))
                total += f.adv[min(f.cmap.get(ord(c), 0),
                                   len(f.adv) - 1)] * size / f.upem
            return total
        return 0.52 * size * len(s)

    def glyph(self, x, y, name, size, spoken=False):
        """One SMuFL glyph at its registration point. True if drawn.
        Music glyphs are silent to a screen reader and to copy; a
        `spoken` one (a chord symbol's flat or sharp) reads as the real
        character, through the same font with a text layer."""
        gid = self.music.gids.get(name) if self.music else None
        if gid is None:
            return False
        self._w(f"BT /{'FMT' if spoken else 'FM'} {size:.2f} Tf "
                f"{x:.2f} {y:.2f} Td <{gid:04X}> Tj ET")
        return True

    def gw(self, name, size):
        return self.music.width(name, size) if self.music else 0

    def page_count(self):
        return len(self.pages) + (1 if self.buf else 0)

    def new_page(self):
        if self.buf:
            self.pages.append("".join(self.buf))
        self.buf = []

    def _w(self, s):
        self.buf.append(s + "\n")

    def line(self, x1, y1, x2, y2, w=1.0):
        self._w(f"{w:.2f} w {x1:.2f} {y1:.2f} m {x2:.2f} {y2:.2f} l S")

    def poly(self, pts, close=True, fill=True, w=1.0):
        ops = [f"{pts[0][0]:.2f} {pts[0][1]:.2f} m"]
        for x, y in pts[1:]:
            ops.append(f"{x:.2f} {y:.2f} l")
        ops.append("f" if fill else ("s" if close else "S"))
        self._w(f"{w:.2f} w " + " ".join(ops))

    def bez(self, segs, fill=False, w=1.1):
        """segs: [(x, y), (c1, c2, end), ...] — a path of curves."""
        x, y = segs[0]
        ops = [f"{x:.2f} {y:.2f} m"]
        for c1, c2, e in segs[1:]:
            ops.append(f"{c1[0]:.2f} {c1[1]:.2f} {c2[0]:.2f} {c2[1]:.2f} "
                       f"{e[0]:.2f} {e[1]:.2f} c")
        ops.append("f" if fill else "S")
        self._w(f"{w:.2f} w " + " ".join(ops))

    def text(self, x, y, s, size=9, font='H', center=False, right=False):
        face = self.faces.get(font)
        # escaped text from the file prints as the writer typed it
        s = s.replace('&lt;', '<').replace('&gt;', '>')
        if center or right:
            est = self.tw(s, size, font)
            x -= est / 2 if center else est
        if face:
            # runs by the face that can draw each character; a font
            # switch inside one BT keeps the text point moving
            runs = []
            for c in s:
                f = self._face_for(face, ord(c))
                if runs and runs[-1][0] is f:
                    runs[-1][1].append(c)
                else:
                    runs.append([f, [c]])
            out = [f"BT {x:.2f} {y:.2f} Td"]
            for f, chars in runs:
                gids = "".join(f"{f.cmap.get(ord(c), 0):04X}"
                               for c in chars)
                out.append(f"/{self.face_res[id(f)]} {size:.1f} Tf "
                           f"<{gids}> Tj")
            self._w(" ".join(out) + " ET")
            return x
        s = s.replace('\\', r'\\').replace('(', r'\(').replace(')', r'\)')
        self._w(f"BT /{'F' + font} {size:.1f} Tf "
                f"{x:.2f} {y:.2f} Td ({s}) Tj ET")
        return x

    def save(self, path):
        self.new_page()
        objs = []

        def add(body):
            objs.append(body)
            return len(objs)

        font_ids = {}
        for tag, name in self.FONTS.items():
            font_ids[tag] = add(f"<< /Type /Font /Subtype /Type1 "
                                f"/BaseFont /{name} >>")
        def to_unicode(font, music, silent=False):
            """The text behind the glyphs, so VoiceOver in Preview, Find
            and copy read words, not glyph numbers (2026-10-27: the
            pages read as '1LJKW7UDLQ'). A text face maps every glyph to
            its character; the music font maps only the accidentals a
            chord symbol uses, to the real flat, sharp and natural."""
            if silent:
                # notation reads as nothing (a space) — except the
                # tempo mark's note, so it reads "quarter = 150"
                said = {0xECA5: 0x2669, 0xECA7: 0x266A, 0xECA3: 0x1D15E,
                        0xECA2: 0x1D15D, 0xECB7: 0x2E}
                pairs = {g: said.get(cp, 0x20)
                         for cp, g in font.cmap.items() if g}
            elif music:
                pairs = {font.cmap[cp]: uni for cp, uni in (
                    (0xE260, 0x266D), (0xE261, 0x266E), (0xE262, 0x266F),
                    (0xE263, 0x1D12A), (0xE264, 0x1D12B))
                    if cp in font.cmap}
            else:
                pairs = {}
                for cp in sorted(font.cmap):
                    g = font.cmap[cp]
                    if g and g not in pairs:
                        pairs[g] = cp
            items = sorted(pairs.items())

            def utf16(cp):
                if cp > 0xFFFF:
                    cp -= 0x10000
                    return (f"{0xD800 + (cp >> 10):04X}"
                            f"{0xDC00 + (cp & 0x3FF):04X}")
                return f"{cp:04X}"
            body = ["/CIDInit /ProcSet findresource begin",
                    "12 dict begin", "begincmap",
                    "/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) "
                    "/Supplement 0 >> def",
                    "/CMapName /Adobe-Identity-UCS def", "/CMapType 2 def",
                    "1 begincodespacerange", "<0000> <FFFF>",
                    "endcodespacerange"]
            for i in range(0, len(items), 100):
                chunk = items[i:i + 100]
                body.append(f"{len(chunk)} beginbfchar")
                body += [f"<{g:04X}> <{utf16(u)}>" for g, u in chunk]
                body.append("endbfchar")
            body += ["endcmap", "CMapName currentdict /CMap defineresource "
                     "pop", "end", "end"]
            data = zlib.compress("\n".join(body).encode('latin-1'))
            return add(f"<< /Length {len(data)} /Filter /FlateDecode >>"
                       "\nstream\n" + data.decode('latin-1')
                       + "\nendstream")

        def embed_otf(font, psname):
            fdata = zlib.compress(font.data)
            ff = add(f"<< /Length {len(fdata)} /Filter /FlateDecode "
                     "/Subtype /OpenType >>\nstream\n"
                     + fdata.decode('latin-1') + "\nendstream")
            fd = add(f"<< /Type /FontDescriptor /FontName /{psname} "
                     "/Flags 4 /FontBBox [-1000 -1200 3000 1500] "
                     "/ItalicAngle 0 /Ascent 1000 /Descent -300 "
                     "/CapHeight 800 /StemV 50 "
                     f"/FontFile3 {ff} 0 R >>")
            # glyph advances, 1000/em — text is unreadable without
            ws = " ".join(str(round(a * 1000 / font.upem))
                          for a in font.adv)
            cid = add(f"<< /Type /Font /Subtype /CIDFontType0 "
                      f"/BaseFont /{psname} /CIDSystemInfo "
                      "<< /Registry (Adobe) /Ordering (Identity) "
                      "/Supplement 0 >> "
                      f"/FontDescriptor {fd} 0 R "
                      f"/DW {round(font.adv[-1] * 1000 / font.upem)} "
                      f"/W [0 [{ws}]] >>")
            if psname == 'Leland':
                # the notation itself carries no text; its twin, used
                # only for a chord symbol's accidentals, says them
                tu = to_unicode(font, True)
                quiet = to_unicode(font, True, silent=True)
                return (add(f"<< /Type /Font /Subtype /Type0 "
                            f"/BaseFont /{psname} /Encoding /Identity-H "
                            f"/DescendantFonts [{cid} 0 R] "
                            f"/ToUnicode {quiet} 0 R >>"),
                        add(f"<< /Type /Font /Subtype /Type0 "
                            f"/BaseFont /{psname} /Encoding /Identity-H "
                            f"/DescendantFonts [{cid} 0 R] "
                            f"/ToUnicode {tu} 0 R >>"))
            tu = to_unicode(font, False)
            return add(f"<< /Type /Font /Subtype /Type0 "
                       f"/BaseFont /{psname} /Encoding /Identity-H "
                       f"/DescendantFonts [{cid} 0 R] "
                       f"/ToUnicode {tu} 0 R >>")

        face_refs = ""
        seen = {}
        for f in self.faces.values():
            if id(f) in seen:
                continue
            seen[id(f)] = embed_otf(f, f"Face{len(seen)}")
            face_refs += f" /{self.face_res[id(f)]} {seen[id(f)]} 0 R"
        music_ref = ""
        if self.music:
            silent, said = embed_otf(self.music, 'Leland')
            music_ref = f" /FM {silent} 0 R /FMT {said} 0 R"
        res = ("<< /Font << "
               + " ".join(f"/F{t} {i} 0 R" for t, i in font_ids.items())
               + music_ref + face_refs + " >> >>")
        page_ids = []
        kids_id = len(objs) + 2 * len(self.pages) + 1
        for content in self.pages:
            if self.scale != 1.0:
                content = (f"q {self.scale:.4f} 0 0 {self.scale:.4f} "
                           "0 0 cm\n" + content + "Q\n")
            data = zlib.compress(content.encode('latin-1', 'replace'))
            cid = add(f"<< /Length {len(data)} /Filter /FlateDecode >>"
                      + "\nstream\n" + data.decode('latin-1')
                      + "\nendstream")
            page_ids.append(add(
                f"<< /Type /Page /Parent {kids_id} 0 R "
                f"/MediaBox [0 0 {self.page[0]} {self.page[1]}] "
                f"/Resources {res} /Contents {cid} 0 R >>"))
        pages_id = add("<< /Type /Pages /Kids ["
                       + " ".join(f"{i} 0 R" for i in page_ids)
                       + f"] /Count {len(page_ids)} >>")
        assert pages_id == kids_id
        cat_id = add(f"<< /Type /Catalog /Pages {pages_id} 0 R >>")
        out = ["%PDF-1.4"]
        offsets = [0]
        pos = len(out[0]) + 1
        for i, body in enumerate(objs, 1):
            obj = f"{i} 0 obj\n{body}\nendobj"
            offsets.append(pos)
            out.append(obj)
            pos += len(obj.encode('latin-1', 'replace')) + 1
        xref = pos
        out.append(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f ")
        for o in offsets[1:]:
            out.append(f"{o:010d} 00000 n ")
        out.append(f"trailer\n<< /Size {len(objs) + 1} "
                   f"/Root {cat_id} 0 R >>\nstartxref\n{xref}\n%%EOF")
        with open(path, 'wb') as f:
            f.write("\n".join(out).encode('latin-1', 'replace'))


# ------------------------------------------------------------ glyphs


def head_half(pdf, scale=1.0, kind='black'):
    """Half the width of the head actually drawn. Stems, ledger lines,
    dots and a second's flipped head all measure from it: Leland's head
    is half as wide as the fallback oval, and stems spaced for the oval
    floated off Leland's heads (his Fresh Air part, 2026-10-28)."""
    if kind in ('slash', 'slash-open'):
        return 0.9 * SP * scale
    w = pdf.gw('blackHead', 4 * SP * scale) if pdf.music else 0
    return w / 2 if w else 1.28 * SP * scale


def notehead(pdf, x, y, kind='black', scale=1.0, parens=False):
    """An oval head — Leland's when the font is here, our bezier when
    not; a parallelogram for slashes either way."""
    rx, ry = 1.28 * SP * scale, 0.92 * SP * scale
    if kind not in ('slash', 'slash-open') and pdf.music:
        name = {'black': 'blackHead', 'half': 'halfHead',
                'whole': 'wholeHead', 'x': 'xHead',
                'circle-x': 'circleXHead', 'diamond': 'diamondHead',
                'triangle': 'triangleHead',
                'slashed': 'slashedHead'}.get(kind, 'blackHead')
        size = 4 * SP * scale
        hw = pdf.gw(name, size)
        if pdf.glyph(x - hw / 2, y, name, size):
            if parens:
                for sx, side in ((x - hw / 2 - 2.4, 1),
                                 (x + hw / 2 + 2.4, -1)):
                    pdf.bez([(sx + side * 1.2, y + 1.7 * SP),
                             ((sx - side * 0.8, y + 0.8 * SP),
                              (sx - side * 0.8, y - 0.8 * SP),
                              (sx + side * 1.2, y - 1.7 * SP))], w=0.9)
            return
    if kind in ('open', 'half', 'whole'):
        kind = 'open'
    if kind in ('slash', 'slash-open'):
        # a half or whole slash is hollow, the way a half's head is:
        # filled, a half-note kick read as a quarter (2026-12-11)
        s = SP * scale
        pdf.poly([(x - 0.9 * s, y - s), (x + 0.35 * s, y + s),
                  (x + 0.9 * s, y + s), (x - 0.35 * s, y - s)],
                 fill=kind == 'slash', w=1.2 * scale)
        return
    tilt = 0.35 * ry
    segs = [(x - rx, y - tilt),
            ((x - rx, y + ry - tilt), (x - 0.3 * rx, y + ry + tilt * 0.6),
             (x + 0.35 * rx, y + ry * 0.55 + tilt * 0.4)),
            ((x + rx * 1.05, y + ry * 0.1), (x + rx, y - ry + tilt),
             (x + 0.3 * rx, y - ry - tilt * 0.4)),
            ((x - 0.5 * rx, y - ry - tilt * 0.2), (x - rx, y - ry + tilt),
             (x - rx, y - tilt))]
    pdf.bez(segs, fill=(kind == 'black'), w=1.35)
    if kind == 'open' and False:
        pass
    if parens:
        for sx, side in ((x - rx - 2.4, 1), (x + rx + 2.4, -1)):
            pdf.bez([(sx + side * 1.2, y + 1.7 * SP),
                     ((sx - side * 0.8, y + 0.8 * SP),
                      (sx - side * 0.8, y - 0.8 * SP),
                      (sx + side * 1.2, y - 1.7 * SP))], w=0.9)


def draw_flag(pdf, x, y, up, n, scale=1.0):
    if pdf.music:
        name = {1: 'flag8', 2: 'flag16', 3: 'flag32'}.get(min(n, 3))
        # a SMuFL flag's origin is the stem's left edge, not its centre
        if name and pdf.glyph(x - 0.55 * scale, y,
                              name + ('U' if up else 'D'), 4 * SP * scale):
            return
    for i in range(n):
        dy = -i * 2.4 * (1 if up else -1)
        y0 = y + dy
        d = 1 if up else -1
        pdf.bez([(x, y0),
                 ((x + 0.2 * SP, y0 - d * 1.2 * SP),
                  (x + 1.7 * SP, y0 - d * 1.6 * SP),
                  (x + 1.1 * SP, y0 - d * 3.2 * SP)),
                 ((x + 1.5 * SP, y0 - d * 1.9 * SP),
                  (x + 0.4 * SP, y0 - d * 1.5 * SP),
                  (x, y0 - d * 0.9 * SP))], fill=True)


def draw_clef(pdf, x, top, clef):
    mid = top - STAFF / 2
    if clef == 'G8' and not (pdf.music and pdf.music.gids.get('gClef8vb')):
        draw_clef(pdf, x, top, 'G')
        pdf.text(x + 0.2 * SP, top - STAFF - 2.6 * SP, '8', size=7,
                 font='TI', center=True)
        return
    if clef == 'C4':
        # the tenor clef is the alto clef a line higher: its centre on
        # the fourth line, which is middle C
        mid = top - SP
    if pdf.music:
        name, yy = {'G': ('gClef', top - 3 * SP),
                    'G8': ('gClef8vb', top - 3 * SP),
                    'F': ('fClef', top - SP),
                    'C': ('cClef', mid),
                    'C4': ('cClef', mid),
                    'percussion': ('percClef', mid)}.get(
            clef, ('gClef', top - 3 * SP))
        if name and pdf.glyph(x - SP, yy, name, 4 * SP):
            return
    if clef in ('C', 'C4'):             # plain C clef: bars + wings
        pdf.line(x - SP, top, x - SP, top - STAFF, w=2.4)
        pdf.line(x + 0.1 * SP, top, x + 0.1 * SP, top - STAFF, w=0.9)
        for d in (1, -1):
            pdf.bez([(x + 0.3 * SP, mid),
                     ((x + 1.7 * SP, mid + d * 0.4 * SP),
                      (x + 1.7 * SP, mid + d * 1.8 * SP),
                      (x + 0.5 * SP, mid + d * 1.8 * SP))], w=1.3)
        return
    if clef == 'G':
        g = top - 3 * SP            # the G line
        s = SP
        # the spiral, wound onto the G line
        pdf.bez([(x + 1.55 * s, g + 1.55 * s),
                 ((x + 0.6 * s, g + 2.6 * s), (x - 1.5 * s, g + 1.9 * s),
                  (x - 1.5 * s, g + 0.4 * s)),
                 ((x - 1.5 * s, g - 1.1 * s), (x - 0.4 * s, g - 1.85 * s),
                  (x + 0.5 * s, g - 1.55 * s)),
                 ((x + 1.5 * s, g - 1.2 * s), (x + 1.6 * s, g + 0.3 * s),
                  (x + 0.65 * s, g + 0.7 * s)),
                 ((x - 0.1 * s, g + 1.0 * s), (x - 0.5 * s, g + 0.4 * s),
                  (x - 0.35 * s, g - 0.1 * s))], w=2.1)
        # the tall loop above, lean and closing back across the stem
        pdf.bez([(x + 1.55 * s, g + 1.55 * s),
                 ((x + 0.1 * s, g + 3.2 * s), (x - 0.6 * s, g + 4.4 * s),
                  (x - 0.45 * s, g + 5.6 * s)),
                 ((x - 0.35 * s, g + 6.6 * s), (x + 0.5 * s, g + 6.7 * s),
                  (x + 0.55 * s, g + 5.5 * s)),
                 ((x + 0.6 * s, g + 4.0 * s), (x + 0.0 * s, g + 2.4 * s),
                  (x - 0.45 * s, g + 1.2 * s))], w=1.9)
        # the stem falls straight through to the tail
        pdf.line(x + 0.02 * s, g + 5.6 * s, x + 0.32 * s, g - 2.5 * s,
                 w=1.5)
        pdf.bez([(x + 0.32 * s, g - 2.5 * s),
                 ((x + 0.3 * s, g - 3.3 * s), (x - 0.9 * s, g - 3.4 * s),
                  (x - 1.0 * s, g - 2.6 * s))], w=1.4)
        _dot(pdf, x - 0.72 * s, g - 2.65 * s)
    elif clef == 'F':
        s = SP
        b = top - SP            # the F line
        pdf.bez([(x - 0.6 * s, b - 2.6 * s),
                 ((x + 1.6 * s, b - 1.2 * s), (x + 1.8 * s, b + 0.8 * s),
                  (x + 0.4 * s, b + 1.0 * s)),
                 ((x - 0.8 * s, b + 1.2 * s), (x - 1.0 * s, b - 0.2 * s),
                  (x - 0.1 * s, b - 0.1 * s))], w=1.7)
        for dy in (0.4, -0.9):
            yy = b + dy * s
            pdf.poly([(x + 2.4 * s, yy), (x + 3.1 * s, yy),
                      (x + 3.1 * s, yy + 0.6 * s),
                      (x + 2.4 * s, yy + 0.6 * s)], fill=True)
    elif clef == 'percussion':
        for dx in (0, 1.5 * SP):
            pdf.poly([(x + dx, mid - SP), (x + dx + 0.8 * SP, mid - SP),
                      (x + dx + 0.8 * SP, mid + SP),
                      (x + dx, mid + SP)], fill=True)
    else:                       # C clef: two bold verticals + curls, plain
        pdf.line(x, top, x, top - STAFF, w=2.4)
        pdf.line(x + 1.2 * SP, top, x + 1.2 * SP, top - STAFF, w=1.0)
        pdf.text(x + 1.6 * SP, mid - 3, "C", size=2.4 * SP, font='TB')


def draw_accidental(pdf, x, y, alter, scale=1.0, spoken=False):
    s = SP * scale
    if pdf.music:
        name = {1: 'sharp', -1: 'flat', 0: 'natural',
                2: 'dblSharp', -2: 'dblFlat'}.get(alter)
        size = 4 * SP * scale
        if name and pdf.glyph(x - pdf.gw(name, size) * 0.6, y, name,
                              size, spoken=spoken):
            return
    if alter == 1:              # sharp
        for dx in (-0.45 * s, 0.45 * s):
            pdf.line(x + dx, y - 1.5 * s, x + dx, y + 1.5 * s, w=0.9)
        for dy in (-0.55 * s, 0.55 * s):
            pdf.line(x - s, y + dy - 0.2 * s, x + s, y + dy + 0.2 * s,
                     w=1.8)
    elif alter == -1:           # flat
        pdf.line(x - 0.4 * s, y + 2.4 * s, x - 0.4 * s, y - 0.9 * s, w=1.0)
        pdf.bez([(x - 0.4 * s, y + 0.7 * s),
                 ((x + 1.1 * s, y + 0.9 * s), (x + 1.2 * s, y - 0.2 * s),
                  (x - 0.4 * s, y - 0.9 * s))], w=1.4)
    else:                       # natural
        pdf.line(x - 0.5 * s, y + 1.7 * s, x - 0.5 * s, y - 0.9 * s, w=0.9)
        pdf.line(x + 0.5 * s, y + 0.9 * s, x + 0.5 * s, y - 1.7 * s, w=0.9)
        for dy in (0.55 * s, -0.55 * s):
            pdf.line(x - 0.5 * s, y + dy - 0.15 * s,
                     x + 0.5 * s, y + dy + 0.15 * s, w=1.6)


def draw_rest(pdf, x, top, rtype, dy=0):
    top = top + dy
    mid = top - STAFF / 2
    if pdf.music:
        name, yy = {'whole': ('restW', top - SP),
                    'measure': ('restW', top - SP),
                    'half': ('restH', top - 2 * SP),
                    'quarter': ('restQ', mid), 'eighth': ('rest8', mid),
                    '16th': ('rest16', mid), '32nd': ('rest32', mid),
                    '64th': ('rest32', mid)}.get(rtype, ('restQ', mid))
        if pdf.glyph(x - pdf.gw(name, 4 * SP) / 2, yy, name, 4 * SP):
            return
    if rtype in ('whole', 'measure'):
        pdf.poly([(x - 1.4 * SP, top - SP), (x + 1.4 * SP, top - SP),
                  (x + 1.4 * SP, top - 1.55 * SP),
                  (x - 1.4 * SP, top - 1.55 * SP)], fill=True)
    elif rtype == 'half':
        pdf.poly([(x - 1.4 * SP, top - 2 * SP + 0.55 * SP),
                  (x + 1.4 * SP, top - 2 * SP + 0.55 * SP),
                  (x + 1.4 * SP, top - 2 * SP),
                  (x - 1.4 * SP, top - 2 * SP)], fill=True)
    elif rtype == 'quarter':
        pdf.bez([(x - 0.45 * SP, mid + 1.9 * SP),
                 ((x + 0.55 * SP, mid + 1.0 * SP),
                  (x + 0.6 * SP, mid + 0.9 * SP),
                  (x - 0.35 * SP, mid - 0.05 * SP))], w=2.6)
        pdf.bez([(x - 0.35 * SP, mid - 0.05 * SP),
                 ((x + 0.75 * SP, mid - 0.7 * SP),
                  (x + 0.8 * SP, mid - 0.75 * SP),
                  (x + 0.5 * SP, mid - 1.0 * SP))], w=2.2)
        pdf.bez([(x + 0.5 * SP, mid - 1.0 * SP),
                 ((x - 0.6 * SP, mid - 1.15 * SP),
                  (x - 0.5 * SP, mid - 1.9 * SP),
                  (x + 0.35 * SP, mid - 2.05 * SP))], w=1.5)
    else:
        n = FLAGS.get(rtype, 1)
        for i in range(n):
            yy = mid + SP - i * 2 * SP
            pdf.bez([(x + 0.8 * SP, yy + 0.8 * SP),
                     ((x + 0.1 * SP, yy - 0.1 * SP),
                      (x - 0.5 * SP, yy + 0.9 * SP),
                      (x - 0.9 * SP, yy + 0.4 * SP))], w=1.2)
            pdf.bez([(x - 0.9 * SP, yy + 0.4 * SP),
                     ((x - 0.5 * SP, yy + 0.2 * SP),
                      (x - 0.4 * SP, yy + 0.2 * SP),
                      (x - 0.75 * SP, yy + 0.55 * SP))], fill=True)
        pdf.line(x + 0.8 * SP, mid + 1.2 * SP,
                 x - 0.1 * SP - 0.3 * SP * n, mid - 1.4 * SP, w=1.1)


# ------------------------------------------------------------ parsing


class Note:
    __slots__ = ('show_acc',
                 'rest', 'step', 'alter', 'octave', 'dur', 'ntype',
                 'dots', 'chord', 'tie_start', 'tie_stop', 'slur_start',
                 'slur_stop', 'artic', 'slash', 'kick', 'head', 'parens',
                 'cue',
                 'lyric', 'lyrics', 'vfirst', 'ext_stop', 'fermata',
                 'tmod', 'tnorm', 'measure_rest',
                 'grace', 'grace_slash', 'graces',
                 'trill', 'trill_acc', 'trill_to', 'wavy', 'trem',
                 'trem2', 'marks', 'arp', 'gliss', 'gliss_to', 'ott')


def _parse_note(t):
    n = Note()
    n.rest = '<rest' in t
    n.measure_rest = 'rest measure="yes"' in t
    n.chord = bool(re.search(r'<chord\s*/>', t))
    # a drum note sits where its display-step says: kick low, snare
    # third space, cymbals on top - read as one line, a kit is a pile
    m = re.search(r'<(?:display-)?step>(\w)</(?:display-)?step>', t)
    n.step = m.group(1) if m else 'B'
    m = re.search(r'<alter>(-?\d+)</alter>', t)
    n.alter = int(m.group(1)) if m else 0
    m = re.search(r'<(?:display-)?octave>(\d+)</(?:display-)?octave>', t)
    n.octave = int(m.group(1)) if m else 4
    m = re.search(r'<duration>(\d+)</duration>', t)
    n.dur = int(m.group(1)) if m else 0
    m = re.search(r'<type[^>]*>([\w]+)</type>', t)
    n.ntype = m.group(1) if m else 'quarter'
    # attribute-tolerant throughout: an engraving writes
    # <tied type="stop" orientation="under"/> and <accent default-x=.../>
    n.dots = len(re.findall(r'<dot[\s/>]', t))
    n.tie_start = bool(re.search(r'<tied [^>]*type="start"', t))
    n.tie_stop = bool(re.search(r'<tied [^>]*type="stop"', t))
    n.slur_start = bool(re.search(r'<slur [^>]*type="start"', t))
    n.slur_stop = bool(re.search(r'<slur [^>]*type="stop"', t))
    n.artic = None
    n.fermata = '<fermata' in t
    for a in ('strong-accent', 'accent', 'staccato', 'tenuto',
              'falloff', 'doit', 'scoop', 'plop'):
        if re.search(r'<%s[\s/>]' % a, t):
            n.artic = a
            break
    if n.artic == 'doit' and re.search(r'<doit [^>]*line-length="short"',
                                       t):
        n.artic = 'doit-short'      # a bend up off the note
    n.slash = bool(re.search(r'<notehead[^>]*>slash<', t))
    # a kick is a slash with a stem: rhythm to play, not time to keep
    n.kick = n.slash and '<stem>none</stem>' not in t
    m = re.search(r'<notehead[^>]*>([\w-]+)</notehead>', t)
    n.head = m.group(1) if m else None
    n.parens = 'parentheses="yes"' in t
    n.cue = '<cue/>' in t
    # every verse: {number: (syllabic, text, extends)}; a lyric with no
    # number is verse 1, and "verse2"-style names count by their digits
    n.lyrics = {}
    n.ext_stop = set()
    for la, lb in re.findall(r'<lyric\b([^>]*)>(.*?)</lyric>', t, re.S):
        m = re.search(r'<text[^>]*>([^<]*)</text>', lb)
        num = re.search(r'number="[^"]*?(\d+)"', la)
        v = int(num.group(1)) if num else 1
        if not m:
            if re.search(r'<extend[^>]*type="stop"', lb):
                n.ext_stop.add(v)        # a held syllable's line ends here
            continue
        if v in n.lyrics:
            continue
        sy = re.search(r'<syllabic>(\w+)</syllabic>', lb)
        n.lyrics[v] = (sy.group(1) if sy else 'single', m.group(1),
                       bool(re.search(r'<extend(?![^>]*type="stop")'
                                      r'[^>]*/?>', lb)))
    n.lyric = n.lyrics.get(1)
    n.vfirst = ()
    m = re.search(r'<actual-notes>(\d+)</actual-notes>', t)
    n.tmod = int(m.group(1)) if m else None
    m = re.search(r'<normal-notes>(\d+)</normal-notes>', t)
    n.tnorm = int(m.group(1)) if m else None
    nt = re.search(r'<notations>(.*?)</notations>', t, re.S)
    body = nt.group(1) if nt else ''
    n.marks = [m for m in re.findall(r'<([a-z-]+)[ />]', body)
               if m in MARK_TAGS]
    n.marks = list(dict.fromkeys(n.marks))
    if 'doit' in n.marks and re.search(r'<doit [^>]*line-length="short"',
                                       body):
        # the bend up: the short hook, not a doit's long rise
        n.marks[n.marks.index('doit')] = 'doit-short'
    n.arp = '<arpeggiate' in body
    m = re.search(r'<(glissando|slide)[^>]*type="(start|stop)"', body)
    n.gliss = m.group(2) if m else None
    n.gliss_to = None
    n.ott = None
    n.trill = '<trill-mark' in t
    m = re.search(r'<accidental-mark[^>]*>([\w-]+)</accidental-mark>', t)
    n.trill_acc = ({'sharp': 1, 'flat': -1, 'natural': 0,
                    'double-sharp': 2, 'sharp-sharp': 2,
                    'flat-flat': -2}.get(m.group(1)) if m else None)
    m = re.search(r'<other-ornament[^>]*>\(([A-G])(bb|b|#|x)?(\d)\)', t)
    n.trill_to = ((m.group(1), {'bb': -2, 'b': -1, '#': 1,
                                'x': 2}.get(m.group(2), 0),
                   int(m.group(3))) if m else None)
    n.wavy = '<wavy-line' in t
    m = re.search(r'<tremolo type="single">(\d)', t)
    n.trem = int(m.group(1)) if m else 0
    m = re.search(r'<tremolo type="(start|stop)">(\d)', t)
    n.trem2 = (m.group(1), int(m.group(2))) if m else None
    n.grace = '<grace' in t
    n.grace_slash = bool(re.search(r'<grace[^>]*slash="yes"', t))
    n.graces = []
    return n


REFUSE = ()

# every small mark the real books put on a note (the survey of his 52
# files, 2026-09-27): near the head, above the note, or after it
NEAR_MARKS = ('staccato', 'staccatissimo', 'tenuto', 'detached-legato',
              'spiccato')
ABOVE_MARKS = ('accent', 'strong-accent', 'up-bow', 'down-bow',
               'open-string', 'stopped', 'harmonic', 'mordent',
               'inverted-mordent', 'turn', 'inverted-turn')
AFTER_MARKS = ('breath-mark', 'caesura')
BEND_MARKS = ('falloff', 'doit', 'doit-short', 'scoop', 'plop')
MARK_TAGS = NEAR_MARKS + ABOVE_MARKS + AFTER_MARKS + BEND_MARKS


KEY_STEPS_SHARP = ['F', 'C', 'G', 'D', 'A', 'E', 'B']
KEY_STEPS_FLAT = ['B', 'E', 'A', 'D', 'G', 'C', 'F']


def mark_accidentals(meas, state):
    """Decide which notes print an accidental: only where the pitch
    departs from the key and the bar's running state. That includes
    the natural that cancels — a bare F after the key says F-sharp
    would be read sharp. A tie into a bar restates nothing; a slash
    and a percussion staff have no pitch to alter."""
    fifths = state['fifths']
    if fifths > 0:
        base = {s: 1 for s in KEY_STEPS_SHARP[:fifths]}
    elif fifths < 0:
        base = {s: -1 for s in KEY_STEPS_FLAT[:-fifths]}
    else:
        base = {}
    cur = {}                     # (staff, step, octave) -> alter in force
    held = {}                    # tied in from the last bar: its alter
    # the last bar's departures from the key: the first plain F after a
    # bar with F# in it prints its natural anyway, a courtesy every
    # player expects across the barline
    was = state.get('_acc_prev') or {}
    for pos, notes, staff, voice in sorted(
            meas['events'], key=lambda e: (e[0], e[2], e[3])):
        perc = state['clefs'].get(staff) == 'percussion'
        for n in [g for grp in notes[0].graces for g in grp] + notes:
            n.show_acc = None
            if n.rest or n.slash or perc:
                continue
            k = (staff, n.step, n.octave)
            want = n.alter or 0
            if n.tie_stop and k not in cur:
                # tied in from the last bar: the tie carries the
                # accidental for this note only, so a later note on the
                # same line shows its own again (Gould) — and says so
                # too where it differs from the one just held over
                held[k] = want
                continue
            if (want != cur.get(k, base.get(n.step, 0)) or
                    (k in held and want != held[k])) and not n.tie_stop:
                n.show_acc = want
            elif k not in cur and k in was and was[k] != want \
                    and not n.tie_stop:
                n.show_acc = want        # the courtesy
            held.pop(k, None)
            cur[k] = want
    state['_acc_prev'] = {k: a for k, a in cur.items()
                          if a != base.get(k[1], 0)}


def parse_part(xml, pid):
    """One part of a document -> measures ready to draw, or a sentence
    naming why this part cannot be drawn."""
    body = re.search(r'<part id="%s">(.*?)</part>' % pid, xml, re.S)
    body = re.sub(r'\s+/>', '/>', body.group(1))
    for tag in REFUSE:
        if tag in body:
            what = {'<grace': 'grace notes'}[tag]
            return None, f"{what} (still MuseScore's for now)"
    measures = []
    state = {'clefs': {1: 'G'}, 'staves': 1, 'fifths': 0,
             'time': (4, 4), 'div': 24}
    for num, m in re.findall(r'<measure [^>]*?number="([^"]+)"[^>]*>(.*?)'
                             r'</measure>', body, re.S):
        meas = {'num': num, 'events': [], 'show': dict(),
                'texts': [], 'chords': [], 'dyn': [], 'metronome': None,
                'rehearsal': None, 'left': None, 'right': None,
                'wedges': [], 'pedals': [], 'signs': [],
                'ending': [], 'multi': 0}
        mm = re.search(r'<multiple-rest>(\d+)</multiple-rest>', m)
        if mm:
            meas['multi'] = int(mm.group(1))
        dv = re.search(r'<divisions>(\d+)</divisions>', m)
        if dv and int(dv.group(1)) != state['div']:
            state['div'] = int(dv.group(1))
        ts = re.search(r'<beats>(\d+)</beats>\s*'
                       r'<beat-type>(\d+)</beat-type>', m)
        if ts:
            new = (int(ts.group(1)), int(ts.group(2)))
            if new != state['time'] or not measures:
                meas['show']['time'] = new
            state['time'] = new
        ky = re.search(r'<fifths>(-?\d+)</fifths>', m)
        if ky:
            old = state['fifths']
            state['fifths'] = int(ky.group(1))
            meas['show']['key'] = state['fifths']
            gone = cancelled(old, state['fifths']) if measures else 0
            if gone:
                meas['show']['cancel'] = (old, gone)
        sv = re.search(r'<staves>(\d+)</staves>', m)
        if sv:
            state['staves'] = int(sv.group(1))
        for cnum, sign, body_ in re.findall(
                r'<clef(?:\s+number="(\d+)")?[^>]*>\s*<sign>(\w+)</sign>'
                r'(.*?)</clef>', m, re.S):
            # a treble clef an octave down (the tenor voice's) keeps its
            # 8 and its staff positions
            if sign == 'G' and re.search(
                    r'<clef-octave-change>-1</clef-octave-change>', body_):
                sign = 'G8'
            # a C clef on the fourth line is the tenor clef; on the
            # third (or unsaid) the alto
            if sign == 'C' and re.search(r'<line>4</line>', body_):
                sign = 'C4'
            state['clefs'][int(cnum or 1)] = (
                'percussion' if sign == 'percussion' else sign)
            meas['show']['clef'] = dict(state['clefs'])
        pos = 0
        hi_pos = 0
        pend_grace = {}
        last_voice = {}
        ottava = state.setdefault('ottava', {})
        ott_end = {}
        for el in re.finditer(r'<note[ >].*?</note>|<forward>.*?</forward>'
                              r'|<backup>.*?</backup>'
                              r'|<direction[ >].*?</direction>'
                              r'|<harmony[^>]*>.*?</harmony>'
                              r'|<barline[^>]*>.*?</barline>', m, re.S):
            t = el.group(0)
            if t.startswith('<forward'):
                pos += int(re.search(r'<duration>(\d+)</duration>',
                                     t).group(1))
                continue
            if t.startswith('<backup'):
                pos -= int(re.search(r'<duration>(\d+)</duration>',
                                     t).group(1))
                continue
            if t.startswith('<harmony'):
                r = re.search(r'<root-step>(\w)</root-step>', t)
                a = re.search(r'<root-alter>(-?\d+)</root-alter>', t)
                kd = re.search(r'<kind text="([^"]*)"', t)
                off = re.search(r'<offset>(-?\d+)</offset>', t)
                bs = re.search(r'<bass-step>(\w)</bass-step>', t)
                ba = re.search(r'<bass-alter>(-?\d+)</bass-alter>', t)
                if kd and re.search(r'>none</kind>', t):
                    meas['chords'].append(
                        (pos + (int(off.group(1)) if off else 0), 'N.C.'))
                elif r:
                    sym = r.group(1) + acc_text(a) + (
                        kd.group(1) if kd else '')
                    if bs:
                        sym += "/" + bs.group(1) + acc_text(ba)
                    meas['chords'].append(
                        (pos + (int(off.group(1)) if off else 0), sym))
                continue
            if t.startswith('<barline'):
                left = 'location="left"' in t
                style = re.search(r'<bar-style>([\w-]+)</bar-style>', t)
                rep = re.search(r'<repeat direction="(\w+)"', t)
                end = re.search(r'<ending number="([\d, ]+)" type="(\w+)"', t)
                d = {'style': style.group(1) if style else None,
                     'repeat': rep.group(1) if rep else None}
                if end:
                    meas['ending'].append((end.group(1).strip(),
                                           end.group(2), left))
                if d['style'] or d['repeat']:
                    meas['left' if left else 'right'] = d
                continue
            if t.startswith('<direction'):
                rh = re.search(r'<rehearsal[^>]*>([^<]+)</rehearsal>', t)
                if rh:
                    meas['rehearsal'] = rh.group(1)
                w = re.search(r'<words[^>]*>([^<]+)</words>', t)
                if w and 'print-object="no"' not in t:
                    if re.search(r'<sound [^>]*(?:tocoda|dalsegno|dacapo|'
                                 r'fine)=', t):
                        # a jump is taken at the end of its bar: the
                        # words sit at the barline the player leaves by
                        meas.setdefault('jumps', []).append(w.group(1))
                    else:
                        meas['texts'].append((pos, w.group(1)))
                for sg in re.findall(r'<(segno|coda)[\s/>]', t):
                    meas['signs'].append(sg)
                pd = re.search(r'<pedal [^>]*type="(\w+)"', t)
                if pd:
                    meas['pedals'].append((pos, pd.group(1)))
                osh = re.search(r'<octave-shift [^>]*/?>', t)
                if osh:
                    ok_ = re.search(r'type="(\w+)"', osh.group(0)).group(1)
                    sz = re.search(r'size="(\d+)"', osh.group(0))
                    sz = int(sz.group(1)) if sz else 8
                    stv = re.search(r'<staff>(\d+)</staff>', t)
                    stn = int(stv.group(1)) if stv else 1
                    if ok_ == 'stop':
                        # a stop sits at the last covered note's own
                        # position (how Sibelius writes it): the note
                        # starting here is still under the line
                        if stn in ottava:
                            ott_end[stn] = pos
                    else:
                        # type="down": printed lower than it sounds —
                        # 8va; "up" is 8vb. 15 is two octaves.
                        k = 2 if sz >= 15 else 1
                        ottava[stn] = (k if ok_ == 'down' else -k,
                                       ('15ma' if k == 2 else '8va')
                                       if ok_ == 'down' else
                                       ('15mb' if k == 2 else '8vb'))
                wg = re.search(r'<wedge type="(\w+)"', t)
                if wg:
                    off = re.search(r'<offset>(-?\d+)</offset>', t)
                    meas['wedges'].append(
                        (pos + (int(off.group(1)) if off else 0),
                         wg.group(1)))
                dyn = re.search(r'<dynamics[^>]*>\s*<([a-z]+)\s*/>', t)
                if dyn:
                    off = re.search(r'<offset>(-?\d+)</offset>', t)
                    meas['dyn'].append(
                        (pos + (int(off.group(1)) if off else 0),
                         dyn.group(1)))
                    # the staff it belongs to, kept beside the list so
                    # its (position, mark) shape stays what readers know
                    dst = re.search(r'<staff>(\d+)</staff>', t)
                    meas.setdefault('dyn_staff', []).append(
                        int(dst.group(1)) if dst else None)
                met = re.search(r'<beat-unit>(\w+)</beat-unit>\s*'
                                r'(<beat-unit-dot/>)?\s*'
                                r'<per-minute>([\d.]+)</per-minute>', t)
                if met:
                    meas['metronome'] = (bool(met.group(2)), met.group(3),
                                         met.group(1))
                continue
            n = _parse_note(t)
            sv = re.search(r'<staff>(\d+)</staff>', t)
            n_staff = int(sv.group(1)) if sv else 1
            if n_staff in ott_end and not n.chord \
                    and pos > ott_end[n_staff]:
                ottava.pop(n_staff, None)
                ott_end.pop(n_staff)
            if n_staff in ottava and not n.rest:
                # under an 8va line the head sits an octave below its
                # sounding pitch: fewer ledger lines, the line says why
                n.octave -= ottava[n_staff][0]
                n.ott = ottava[n_staff][1]
            vv = re.search(r'<voice>(\d+)</voice>', t)
            n_voice = int(vv.group(1)) if vv else 1
            if n.chord and not vv:
                # a chord member may leave its voice out: it belongs to
                # the note before it (the Sibelius books do this; the
                # upper notes of a voice-4 chord were being dropped)
                n_voice = last_voice.get(n_staff, n_voice)
            elif not n.grace:
                last_voice[n_staff] = n_voice
            if n.grace:
                # a grace takes no time: it waits for the note it
                # leans on, in its own staff and voice; a grace chord
                # stacks on the grace before it
                waiting = pend_grace.setdefault((n_staff, n_voice), [])
                if n.chord and waiting:
                    waiting[-1].append(n)
                else:
                    waiting.append([n])
                continue
            waiting = pend_grace.pop((n_staff, n_voice), None)
            if waiting and not n.chord:
                n.graces = waiting
            elif waiting:
                pend_grace[(n_staff, n_voice)] = waiting
            if n.chord:
                for p2, ns2, st2, vo2 in reversed(meas['events']):
                    if st2 == n_staff and vo2 == n_voice and \
                            not ns2[-1].rest:
                        ns2.append(n)
                        break
                continue
            meas['events'].append((pos, [n], n_staff, n_voice))
            pos += n.dur
            hi_pos = max(hi_pos, pos)
        for stn in list(ott_end):
            ottava.pop(stn, None)
        ott_end.clear()
        mark_accidentals(meas, state)
        meas['state'] = {'clefs': dict(state['clefs']),
                         'staves': state['staves'],
                         'fifths': state['fifths'],
                         'time': state['time'], 'div': state['div']}
        meas['len'] = hi_pos
        measures.append(meas)

    # a slide or glissando that crosses the barline: its first note
    # learns where it lands, so the line can head for that note
    open_g = {}
    for meas in measures:
        for _pos, notes, staff, voice in meas['events']:
            n = notes[0]
            if n.gliss == 'stop' and (staff, voice) in open_g:
                open_g.pop((staff, voice)).gliss_to = (n.step, n.octave)
            if n.gliss == 'start':
                open_g[(staff, voice)] = n

    # The groove economy every drum book uses: a bar identical to the
    # one before it prints as the one-bar repeat sign. Only plain bars
    # qualify — nothing shown, said, tied or sung — and only real
    # playing repeats, never rests or slash regions (those have their
    # own economies).
    def _content(meas):
        # the bar's musical content alone — a rehearsal mark or shown
        # clef on the SOURCE bar never stops the next bar repeating it
        evs = []
        playing = False
        for pos, notes, staff, voice in meas['events']:
            row = []
            for n in notes:
                if (n.tie_start or n.tie_stop or n.lyrics or n.cue
                        or n.slash):
                    return None
                if not n.rest:
                    playing = True
                row.append((n.rest, n.measure_rest, n.step, n.octave,
                            n.alter, n.ntype, n.dots, n.head, n.parens,
                            n.artic, tuple((g.step, g.octave, g.alter)
                                           for grp in n.graces
                                           for g in grp),
                            n.trill, n.trill_acc, n.trill_to, n.wavy,
                            n.trem, n.trem2, tuple(n.marks), n.arp))
            evs.append((pos, staff, voice, tuple(row)))
        return tuple(evs) if playing else None

    def _plain(meas):
        # only the REPEATING bar must carry nothing of its own
        return not (meas['show'] or meas['rehearsal'] or meas['texts']
                    or meas.get('jumps') or meas['chords'] or meas['dyn'] or meas['wedges']
                    or meas['metronome'] or meas['ending']
                    or meas.get('signs')
                    or meas['multi'] or meas['left'] or meas['right'])
    run = 1
    for prev, meas in zip(measures, measures[1:]):
        cb = _content(meas)
        if cb is not None and cb == _content(prev) and _plain(meas):
            run += 1
            meas['simile'] = run
        else:
            run = 1
    # more than one verse: each verse's first syllable carries its
    # number, "1." "2.", the way a hymnal starts its stanzas
    seen = {}
    for meas in measures:
        for _pos, notes, _st, _vo in sorted(meas['events'],
                                            key=lambda e: e[0]):
            for v in notes[0].lyrics or {}:
                seen.setdefault(v, notes[0])
    if len(seen) > 1:
        for v, n in seen.items():
            n.vfirst = tuple(sorted(set(n.vfirst) | {v}))
    # a choir in closed score (chartc.close_choir): soprano and alto as
    # voices 1 and 2 on the upper staff, tenor and bass as 3 and 4 on
    # the lower. Its dynamics go under their own staff and every
    # voice's rests are drawn, words or no words.
    sv = {(st, v) for m in measures for _p, _n, st, v in m['events']}
    if sv == {(1, 1), (1, 2), (2, 3), (2, 4)}:
        for m in measures:
            m['_satb'] = True
    return measures, None


def verse_count(measures):
    """How many lyric lines a part's page needs under its staff."""
    return max((max(n.lyrics) for m in measures
                for _p, ns, _s, _v in m['events'] for n in ns
                if n.lyrics), default=1)


def acc_text(m):
    if not m:
        return ''
    return {'-1': 'b', '1': '#', '0': ''}.get(m.group(1), '')


# ------------------------------------------------------------ layout


KEY_SHARPS = [8, 5, 9, 6, 3, 7, 4]      # F C G D A E B, treble positions
KEY_FLATS = [4, 7, 3, 6, 2, 5, 1]


INK_GAP = 0.65 * SP     # air an engraver leaves between one onset's
                        # ink and the next, beyond the rhythm's share


def spaced_needs(meas):
    """ink_needs with the chord names in: a change needs its name's
    room before the next onset, wherever that falls, so the eighth that
    holds a push grows rather than the whole bar (the even-time model
    this replaces widened a bar eight-fold to fit a name on the and of
    four). The last change needs only what does not hang over the
    barline or shift back into its beat."""
    needs = dict(ink_needs(meas))
    ch = sorted(meas['chords'])
    total = max(meas.get('len') or 0, 1)
    for i, (pos, sym) in enumerate(ch):
        if pos >= total:
            continue
        room = chord_room(sym) - INK_GAP
        if i + 1 == len(ch):
            room -= 3 * SP + meas.get('_spill', 0.0)
        l, r = needs.get(pos, (0.0, 0.0))
        needs[pos] = (l, max(r, room))
    return needs


def ink_needs(meas):
    """pos -> (left, right): how far each onset's ink actually reaches
    either side of its center — accidental columns, offset seconds,
    dots, flags, scoops. Optical spacing keeps neighbours at least
    this far apart, whatever the rhythm says."""
    needs = {}
    accs_at = {}
    for pos, notes, staff, voice in meas['events']:
        accs_at[(pos, staff)] = accs_at.get((pos, staff), 0) + sum(
            1 for n in notes if getattr(n, 'show_acc', None) is not None
            and not n.rest)
    for pos, notes, staff, voice in meas['events']:
        n0 = notes[0]
        s = 0.68 if n0.cue else 1.0
        if n0.rest:
            l, r = 1.5 * SP, 1.5 * SP
        else:
            l = r = 1.35 * SP * s
            # every voice's signs on this staff at this onset share
            # the columns to the left
            naccs = accs_at.get((pos, staff), 0)
            if naccs:
                l = max(l, (2.1 + 1.7 * (naccs - 1) + 1.7) * SP)
            # seconds flip a head across the stem; count them the way
            # draw_stream will (intervals only, so any clef serves)
            ps = sorted(step_pos(n.step, n.octave, 'G') for n in notes)
            if any(b - a == 1 for a, b in zip(ps, ps[1:])):
                r += 2.15 * SP * s
            if FLAGS.get(n0.ntype, 0):
                r = max(r, 2.5 * SP * s)
        if n0.dots:
            r = max(r, (1.9 + 0.7 * n0.dots) * SP)
        # the words under a note need their own room: half the widest
        # syllable either side, plus a hyphen's gap (spacing had never
        # looked at the words, and syllables ran into each other)
        lw = max((LYRIC_SIZE * 0.5 * len(txt) + (
            LYRIC_SIZE * 0.9 if syl not in ('single', 'end') else 0.0)
            for syl, txt, _e in (n0.lyrics or {}).values()), default=0)
        if lw:
            l = max(l, lw / 2 - INK_GAP / 2 + 1)
            r = max(r, lw / 2 - INK_GAP / 2 + 1)
        if n0.graces:
            l += grace_room(n0)
        if getattr(n0, 'trill_to', None):
            r = max(r, 4.2 * SP)
        if n0.artic in ('scoop', 'plop'):
            l += 3.6 * SP
        elif n0.artic in ('falloff', 'doit'):
            r = max(r, 3.8 * SP)
        pl, pr = needs.get(pos, (0.0, 0.0))
        needs[pos] = (max(pl, l), max(pr, r))
    return needs


GRACE_SCALE = 0.62
GRACE_STEP = 2.1 * SP        # one small head and the air after it


def grace_room(n0):
    """How far a note's graces reach left of its own accidentals."""
    accs = sum(1 for grp in n0.graces for g in grp
               if g.show_acc is not None)
    return len(n0.graces) * GRACE_STEP + accs * 1.2 * SP + 0.6 * SP


def draw_trill(pdf, n0, cx, ys, top, clef, end_x):
    """tr over the note (an accidental above it when the upper note
    leaves the key), a wavy line to the note's end, and — for a trill
    wider than a second — its target as a small head in parentheses
    just after the note."""
    ty = max(top + 1.4 * SP, max(ys) + 2.8 * SP)
    if n0.artic in ('strong-accent', 'accent'):
        ty += 2.0 * SP
    x = cx - 1.0 * SP
    if n0.trill:
        if not pdf.glyph(x, ty, 'ornamentTrill', 4 * SP):
            pdf.text(x, ty, 'tr', size=11, font='HB')
        if n0.trill_acc is not None:
            draw_accidental(pdf, cx + 0.2 * SP, ty + 2.6 * SP,
                            n0.trill_acc, scale=0.6)
        x += 3.0 * SP
    # the wavy line runs on to the note's end, ties included
    if end_x - x > 2.0 * SP:
        wy = ty + 0.5 * SP
        pts, k, xx = [], 0, x
        while xx < end_x - 2.4 * SP:
            pts.append((xx, wy + (0.35 * SP if k % 2 else -0.35 * SP)))
            xx += 0.55 * SP
            k += 1
        if len(pts) > 1:
            for a, b in zip(pts, pts[1:]):
                pdf.line(a[0], a[1], b[0], b[1], w=0.9)
    if n0.trill_to:
        st, al, oc = n0.trill_to
        yy = top - STAFF + step_pos(st, oc, clef) * SP / 2
        hx = cx + 3.0 * SP
        if al:
            draw_accidental(pdf, hx - 1.3 * SP, yy, al, scale=0.62)
            hx += 0.4 * SP
        notehead(pdf, hx, yy, 'black', scale=0.62, parens=True)


def draw_graces(pdf, n0, right_x, top, clef):
    """The small notes before a main note, drawn right to left from
    `right_x`: stems up, a single grace flagged (and slashed when it is
    crushed, an acciaccatura), a run of them under one or two beams."""
    s = GRACE_SCALE
    groups = n0.graces
    xs = []
    x = right_x
    for grp in reversed(groups):
        acc = any(g.show_acc is not None for g in grp)
        xs.append(x)
        x -= GRACE_STEP + (1.2 * SP if acc else 0)
    xs.reverse()
    tips = []
    for gx, grp in zip(xs, groups):
        ps = [step_pos(g.step, g.octave, clef) for g in grp]
        ys = [top - STAFF + p * SP / 2 for p in ps]
        for p in ps:
            for lp in (range(-2, p - 1, -2) if p < -1 else
                       range(10, p + 1, 2) if p > 9 else ()):
                gl = head_half(pdf, s) + 0.45 * SP * s
                pdf.line(gx - gl, top - STAFF + lp * SP / 2,
                         gx + gl, top - STAFF + lp * SP / 2, w=0.6)
        ax = gx - 1.5 * SP
        for g, yy in zip(grp, ys):
            if g.show_acc is not None:
                draw_accidental(pdf, ax, yy, g.show_acc, scale=s)
        for yy in ys:
            notehead(pdf, gx, yy, 'black', scale=s)
        sx = gx + head_half(pdf, s) - 0.4 * s
        tip = max(ys) + 3.0 * SP * s
        pdf.line(sx, min(ys), sx, tip, w=0.8)
        tips.append((sx, tip))
    nflags = min(max(FLAGS.get(groups[0][0].ntype, 1), 1), 2)
    if len(tips) == 1:
        sx, tip = tips[0]
        draw_flag_small = pdf.glyph(sx, tip, ('flag8U' if nflags == 1
                                              else 'flag16U'),
                                    4 * SP * s)
        if not draw_flag_small:
            draw_flag(pdf, sx, tip, True, nflags)
    else:
        top_tip = max(t for _, t in tips)
        for sx, tip in tips:
            pdf.line(sx, tip, sx, top_tip, w=0.8)
        for k in range(nflags):
            by = top_tip - k * 1.2 * SP * s
            pdf.poly([(tips[0][0], by), (tips[-1][0], by),
                      (tips[-1][0], by - 0.5 * SP * s),
                      (tips[0][0], by - 0.5 * SP * s)], fill=True)
    if n0.graces and groups[0][0].grace_slash:
        sx, tip = tips[0]
        pdf.line(sx - 1.0 * SP * s, tip - 2.2 * SP * s,
                 sx + 1.4 * SP * s, tip - 0.4 * SP * s, w=0.8)


def header_width(meas):
    """How much of the header lane this bar's own marks fill: the
    rehearsal box, the tempo mark and its words, generously estimated
    (the lane is shared, so a bar narrower than its header pushes the
    next section's box off its own downbeat — Night Story's HEAD,
    2026-09-27)."""
    w = 5.4 * SP * len(meas.get('signs', ()))
    if meas['rehearsal']:
        w += 11 * 0.72 * len(meas['rehearsal']) + 14
    if meas['metronome']:
        w += 2.2 * SP + 8.5 * 0.6 * (len(meas['metronome'][1]) + 4) + 6
    for words in [t for _p, t in meas['texts']] + meas.get('jumps', []):
        w += 8.5 * 0.55 * len(words) + 6
    return w


_MEASURER = []


def chord_room(sym):
    """A change's printed width plus the air before the next one,
    measured in the face it prints in. The flat 6.2 points a letter it
    replaces ran a third wide on every name ("Gbmaj7#11" 64 points for
    49 of ink), and four bars of changes never fit a line."""
    if sym not in _CHORD_ROOM:
        try:
            if not _MEASURER:
                _MEASURER.append(Pdf(music=music_font(),
                                     faces=text_faces(None)))
            _CHORD_ROOM[sym] = draw_chord_symbol(
                _MEASURER[0], 0, 0, sym, measure=True) + 1.4 * SP
        except Exception:
            _CHORD_ROOM[sym] = 6.2 * len(sym) + 8
    return _CHORD_ROOM[sym]


_CHORD_ROOM = {}


def measure_width(meas):
    """The width a bar is comfortable at."""
    return _bar_widths(meas)[0]


def measure_floor(meas):
    """The least a bar can take before its ink collides: the notes'
    own ink, the chord names, the header. The line planner fits four
    bars by these and then shares the line out by the comfortable
    widths, so a bar is squeezed only as far as it can bear."""
    return _bar_widths(meas)[1]


def _bar_widths(meas):
    w = 3.2 * SP
    if meas['multi']:
        v = max(16 * SP, header_width(meas) + 2 * SP)
        return v, v
    if meas.get('simile'):
        return 9 * SP, 9 * SP
    if 'clef' in meas['show']:
        w += 7 * SP
    if 'key' in meas['show']:
        w += key_width(meas)
    if 'time' in meas['show']:
        w += 5 * SP
    per = {}
    # durations at Copyist's own resolution (24 a quarter): a Sibelius
    # export counts 256 a quarter, and its rests were spacing ten times
    # too wide — one or two bars a line on every lifted page
    unit = 24.0 / max(meas['state'].get('div', 24), 1)
    # a bar of slashes and kicks carries no accidentals, ledger lines or
    # chords of noteheads: it spaces like a lead sheet, about four bars
    # a line, and its chord symbols claim their own room below (two a
    # line was every slash part's lot, and bar 1 sat alone)
    slashy = bool(meas['events']) and all(
        x.slash or x.rest for _p, ns, _s, _v in meas['events'] for x in ns)
    base, grow = (1.2 * SP, 0.65 * SP) if slashy else (2.4 * SP, 1.15 * SP)
    for pos, notes, staff, voice in meas['events']:
        n = notes[0]
        per[(staff, voice)] = per.get((staff, voice), 0) + (
            base + grow * (max(n.dur * unit, 2) ** 0.5)
            + (1.6 * SP if any(x.alter and not x.rest
                               for x in notes) else 0))
    # the optical floor: every onset's ink plus the gap, end to end
    opt = sum(l + r + INK_GAP for l, r in spaced_needs(meas).values())
    # chord symbols need their letters' room too — two changes in an
    # empty bar must not print on top of each other
    cw = sum(chord_room(s) for _, s in meas['chords'])
    # a push that may hang over the barline (the line planner allows it
    # when the next bar on the same line starts without a change of its
    # own) needs only what does not hang over
    spill = meas.get('_spill', 0.0)
    cw = max(cw - spill, 0.0)
    # and each change must fit before the next one's beat, or the names
    # shove each other right and sit off the beats they belong to (A
    # Flower's "Ab7b9b13 Db13sus@3 Db/F@4" put Db/F most of a beat late):
    # the bar grows until every name ends before the next change's beat
    total = max(meas.get('len') or 0, 1)
    ch = sorted(meas['chords'])
    beat_room = 0.0
    for i, (pos, sym) in enumerate(ch):
        nxt = ch[i + 1][0] if i + 1 < len(ch) else total
        frac = max((nxt - pos) / total, 0.125)
        need = chord_room(sym)
        if i + 1 == len(ch):
            # the bar's last change may sit up to 3 spaces left of its
            # beat (draw_measure does exactly that for a push), so it
            # needs only the rest of its name: a push on the and of four
            # had widened its bar to a third of the line, every bar
            # (2026-12-02, a swing chart full of pushes ran 77 pages)
            need = max(need - 3 * SP - spill, 0.0)
        beat_room = max(beat_room, need / frac)
    if len(ch) > 1:
        beat_room += 3.6 * SP
    else:
        beat_room = 0.0
    floor = max(w + opt + 2 * SP, w + cw, 8 * SP,
                header_width(meas) + 2 * SP)
    return max(floor, w + max(per.values(), default=0), 12 * SP), floor


# ------------------------------------------------------------ the lines
#
# Four bars a line, the way the books are laid out. Measured 2026-12-06
# on the books Matthew pointed at: Charlie Rosen's P5 rhythm-section
# parts print 1,328 of their ~2,000 lines at exactly four bars, David
# Sneider's Uplift parts 178 of ~390, Matthew's own Sibelius lead sheets
# nearly every line; the runner-up everywhere is two (dense writing),
# never three. Every rehearsal letter starts a line; a section's odd
# bars end it on a short line of their own rather than spilling into
# the next section. The greedy fill this replaces printed What The
# Elder's Said at two and three bars a line, sections starting
# mid-line, 18 pages of piano.

LINE_BARS = 4
# a floor keeps about five spaces of air at each bar's edges; a full
# line of four can give a tenth of its room back from that air (the
# bar's own spacing squeezes it in), which is what kept the walking
# bass of What The Elder's Said at two bars a line by two points
LINE_GIVE = 1.1
_SECTION_BARS = ('light-light', 'light-heavy', 'heavy-light',
                 'heavy-heavy')


def starts_phrase(prev, meas):
    """Does this bar begin a new line of thought: a section letter, a
    double bar or repeat, an ending, a key or time change, a sign."""
    if prev is None:
        return True
    if meas['rehearsal'] or meas.get('signs'):
        return True
    pr = prev.get('right') or {}
    if pr.get('style') in _SECTION_BARS or pr.get('repeat') == 'backward':
        return True
    lf = meas.get('left') or {}
    if lf.get('repeat') == 'forward' or lf.get('style') in _SECTION_BARS:
        return True
    if any(t == 'start' for _n, t, _l in meas.get('ending') or ()):
        return True
    if 'key' in meas['show'] or 'time' in meas['show']:
        return True
    return False


def _set_spill(bars):
    """A pushed change at the end of a bar may hang over the barline
    into the next bar when that bar, on the same line, has no change on
    its downbeat: how a printed chart writes the and-of-four push. Never
    at a line's end, where it would run off the staff."""
    for a, b in zip(bars, bars[1:]):
        room = 0.0
        if a['chords'] and not b['multi'] and not b.get('ending') \
                and not b['rehearsal']:
            firsts = [pos for pos, _ in b['chords']]
            total = max(b.get('len') or 0, 1)
            lead = min(firsts) / total if firsts else 1.0
            if lead > 0:
                room = min(6 * SP, lead * 20 * SP)
        a['_spill'] = room
    if bars:
        bars[-1]['_spill'] = 0.0


def plan_lines(seq, avail, floor_of=None, rows=None, per_line=LINE_BARS):
    """Bars -> lines (lists of indexes into seq), four a line counted
    from each section start. A group that cannot fit even squeezed to
    its floors halves (two and two, never three and one); a section's
    single odd bar joins its last line when the five still fit, and
    otherwise the last two lines share them three and two."""
    floor_of = floor_of or (lambda i: measure_floor(seq[i]))
    rows = rows or [seq]

    def spill(idx):
        for row in rows:
            _set_spill([row[i] for i in idx])

    def fits(idx):
        spill(idx)
        return sum(floor_of(i) for i in idx) <= avail * LINE_GIVE

    def split(idx):
        if len(idx) == 1 or fits(idx):
            return [idx]
        half = (len(idx) + 1) // 2
        return split(idx[:half]) + split(idx[half:])

    phrases = []
    for i, m in enumerate(seq):
        if starts_phrase(seq[i - 1] if i else None, m) or not phrases:
            phrases.append([])
        phrases[-1].append(i)
    # a lone opening bar before the first letter (a pickup, the count,
    # a drum fill) rides on the intro's first line, as David Sneider's
    # Felt Like It and Better Days print it
    if len(phrases) > 1 and len(phrases[0]) == 1 \
            and not seq[phrases[0][0]]['rehearsal'] \
            and fits(phrases[0] + phrases[1][:per_line]):
        phrases[1:2] = [phrases[0] + phrases[1][:per_line],
                        phrases[1][per_line:]]
        phrases = [ph for ph in phrases[1:] if ph]
        lead = phrases[0]
    else:
        lead = None
    lines = []
    for ph in phrases:
        if ph is lead:
            lines.append(ph)
            continue
        chunks = [ph[k:k + per_line] for k in range(0, len(ph), per_line)]
        if len(chunks) > 1 and len(chunks[-1]) == 1 \
                and fits(chunks[-2] + chunks[-1]):
            chunks[-2:] = [chunks[-2] + chunks[-1]]
        elif len(chunks) > 1 and len(chunks[-1]) == 1 \
                and len(chunks[-2]) >= 3:
            # five won't fit: three and two, never a bar alone on its
            # line (What The Elder's Said's last bar, 2026-12-11)
            chunks[-2:] = [chunks[-2][:-1], chunks[-2][-1:] + chunks[-1]]
        for c in chunks:
            lines.extend(split(c))
    for ln in lines:
        spill(ln)
    return lines


def share_line(naturals, floors, room):
    """Share a line's room among its bars: by their comfortable widths
    when those fit, otherwise squeezed in proportion, but no bar below
    its floor."""
    tot = sum(naturals)
    if tot <= room or not naturals:
        k = room / tot if tot else 1.0
        return [n * k for n in naturals]
    fixed = set()
    while True:
        free = [i for i in range(len(naturals)) if i not in fixed]
        left = room - sum(floors[i] for i in fixed)
        nat = sum(naturals[i] for i in free)
        if not free or nat <= 0:
            break
        k = left / nat
        newly = {i for i in free if naturals[i] * k < floors[i]}
        if not newly:
            return [floors[i] if i in fixed else naturals[i] * k
                    for i in range(len(naturals))]
        fixed |= newly
    # the floors themselves overrun (by at most LINE_GIVE): squeeze
    # them evenly, the bar's own spacing absorbs it
    k = room / sum(floors) if sum(floors) else 1.0
    return [f * min(k, 1.0) for f in floors]


def lower_resting(system, staves):
    """True when a two-staff keyboard line's lower staff holds nothing
    but rests in every bar: no note, no clef or key news of its own.
    A choir's staves never fold (each carries its own singers)."""
    if staves != 2:
        return False
    for m, _w in system:
        if m.get('_choir') or m.get('_satb') or m['multi']:
            return False
        if 2 in (m['show'].get('clef') or {}):
            return False
        for _p, ns, st, _v in m['events']:
            if st >= 2 and any(not n.rest for n in ns):
                return False
    return True


def upper_only(meas):
    """The bar as a one-staff line draws it: the lower staff's rests
    gone, everything else (chords, dynamics, pedal) left in place."""
    m = dict(meas)
    m['events'] = [e for e in meas['events'] if e[2] == 1]
    return m


def engrave(xml_path, pdf_path, look=None):
    """One of our documents -> a PDF, or (False, why). A single part
    gets the part treatment; several parts get the conductor score.
    `look` picks the text hand (jazz, handwritten, engraved, plain)."""
    # `<chord />` and `<dot />`, as every Sibelius export writes them,
    # must read exactly like our own compact form
    xml = re.sub(r'\s+/>', '/>', open(xml_path, encoding='utf-8').read())
    # text is escaped in the file (& as &amp;); the page prints it plain
    xml = xml.replace('&amp;', '&')
    pids = re.findall(r'<score-part id="([^"]+)">', xml)
    names = dict(re.findall(r'<score-part id="([^"]+)">.*?<part-name[^>]*>'
                            r'([^<]*)</part-name>', xml, re.S))
    if len(pids) != 1:
        return engrave_score(xml, pids, names, pdf_path, look=look)
    measures, why = parse_part(xml, pids[0])
    if measures is None:
        return False, why
    title = re.search(r'<work-title>([^<]*)</work-title>', xml)
    composer = re.search(r'<creator type="composer">([^<]*)</creator>', xml)

    size, fit = look_sizing(look)
    base = size or 1.0
    pdf = _draw_part(xml, pids, names, measures, look, base)
    note = None
    if fit and pdf.page_count() > fit:
        # the writer asked for N pages: the staff comes down a step at
        # a time, never under FIT_FLOOR, the music itself untouched
        want, got, s = fit, pdf.page_count(), base
        best = pdf
        while best.page_count() > want and s - FIT_STEP >= FIT_FLOOR - 1e-9:
            s = round(s - FIT_STEP, 3)
            best = _draw_part(xml, pids, names,
                              parse_part(xml, pids[0])[0], look, s)
        pdf = best
        if pdf.page_count() <= want:
            note = (f"fit on {pdf.page_count()} pages (asked {want}) with "
                    f"the staff at {round(100 * s)}% of the usual size, "
                    f"from {got}")
        else:
            note = (f"{pdf.page_count()} pages, not {want}: the staff is "
                    f"at its smallest readable size "
                    f"({round(100 * FIT_FLOOR)}%); fold repeats "
                    "('chart <file> fold') or cut bars to go further")
    pdf.save(pdf_path)
    return True, note


FIT_STEP = 0.03
FIT_FLOOR = 0.76     # a 5.4 mm staff: the smallest a part goes for a page
                     # target; real books sit near 6 mm, so this is the edge


def look_sizing(look):
    """(staff scale or None, pages wanted or None) from the look's own
    words: 'staff 1.5' (millimetres of spatium, 1.76 is our usual) and
    'fit 5 pages'."""
    words = (look or '').lower()
    size = None
    m = re.search(r'\bstaff ([\d.]+)', words)
    if m:
        size = max(0.5, min(2.0, float(m.group(1)) / (SP * 25.4 / 72)))
    m = re.search(r'\bfit (?:on )?(\d+) pages?\b', words)
    return size, int(m.group(1)) if m else None


def _draw_part(xml, pids, names, measures, look, scale=1.0):
    """One part laid out at a staff size: the whole layout happens on a
    virtual page 1/scale as big, which the PDF shrinks back to letter."""
    pdf = Pdf(scale=scale, music=music_font(), faces=text_faces(look))
    W, H, M = PAGE_W / scale, PAGE_H / scale, MARGIN / scale
    top_y = H - M - TITLE_H / scale
    first_page = True

    # skip the hidden bars a multirest already counts
    seq, skip = [], 0
    for meas in measures:
        if skip:
            skip -= 1
            continue
        if meas['multi']:
            skip = meas['multi'] - 1
        seq.append(meas)

    # the system head (clef and key) comes off every line's room
    head = 6.5 * SP + abs(seq[0]['state']['fifths'] if seq else 0) \
        * 2 * SP + 2 * SP
    avail = W - 2 * M - head
    carry = {}
    wedge_run = {}
    systems = [[(seq[i], measure_width(seq[i])) for i in ln]
               for ln in plan_lines(seq, avail,
                                    lambda i: measure_floor(seq[i]))]

    low = title_block(pdf, xml, W, H, M, k=1 / scale)
    y = under_credits(top_y, low)
    if low is not None and systems and any(
            m.get('signs') for m, _ in systems[0]):
        # a segno or coda stands taller than a rehearsal box: on the
        # first system it had printed over the composer's name
        y = min(y, low - HEAD_CLEAR - 3.6 * SP)
    pname = keyed_name(names.get(pids[0], ''), xml, pids[0])
    staves = measures[0]['state']['staves'] if measures else 1
    gap = staff_gap(measures)
    below = words_below(measures)
    ph = part_height(staves, gap, below)

    for si, system in enumerate(systems):
        # a piano line whose left hand only rests (the slash sections
        # of a comping part) prints on one staff, the way the books
        # hide an empty staff; the first system keeps both so the
        # player sees the whole instrument once
        solo = si > 0 and lower_resting(system, staves)
        if solo:
            system = [(upper_only(m), w) for m, w in system]
        nst = 1 if solo else staves
        sph = part_height(nst, gap, below)
        # a bar whose changes climb over a high note lifts its header
        # lane too; the system comes down the page by the same amount
        # so the lift never lands in the system above
        lift = max((chord_height(m, 0.0, m['state']) - 1.5 * SP
                    for m, _ in system), default=0.0)
        # every verse past the first takes a lyric line of its own,
        # and the system below moves down to make the room
        extra = (verse_count([m for m, _ in system]) - 1) * VERSE_STEP
        if y - lift - (sph + SYS_GAP + extra) < M - SYS_GAP:
            pdf.new_page()
            y = H - M - 2 * SP
            first_page = False
        y -= lift
        tops = staff_tops(y, nst, gap)
        if nst > 1:
            draw_brace(pdf, M - 2, tops[0], tops[-1] - STAFF)
            pdf.line(M, tops[0], M, tops[-1] - STAFF, w=1.2)
        if si == 0:
            draw_part_name(pdf, M - (14 if nst > 1 else 4),
                           (tops[0] + tops[-1] - STAFF) / 2 - 3, pname)
        x = M
        state = system[0][0]['state']
        xk = x
        for st, stop in enumerate(tops, 1):
            draw_clef(pdf, x + 1.2 * SP, stop, state['clefs'].get(st, 'G'))
            xk = max(xk, draw_key(pdf, x + 6.5 * SP, stop,
                                  state['fifths'],
                                  state['clefs'].get(st, 'G'),
                                  system[0][0]))
        x = xk
        room = W - M - x
        if si == len(systems) - 1:
            # the last system never gapes
            room = min(room, 1.15 * sum(w for _, w in system))
        ws = share_line([w for _, w in system],
                        [measure_floor(m) for m, _ in system], room)
        # the staff ends at the last barline: on a short last system the
        # lines had run on, empty, to the margin
        end_x = min(W - M, x + sum(ws))
        for stop in tops:
            for i in range(5):
                pdf.line(M, stop - i * SP, end_x, stop - i * SP,
                         w=0.7)
        for mi, ((meas, _w), w) in enumerate(zip(system, ws)):
            x = draw_measure(pdf, meas, x, tops, w,
                             first_in_system=(mi == 0), carry=carry,
                             wedge_run=wedge_run)
        drain_ties(pdf, carry, W - M - 0.5 * SP)
        if wedge_run.get('open') and wedge_run['open'][0] is not None:
            xw, wk, res = wedge_run['open']
            draw_wedge(pdf, xw, W - M - 0.5 * SP,
                       tops[-1] - STAFF - 2.6 * SP + 3, wk,
                       open_left=res, open_right=True)
            wedge_run['open'] = (None, wk, True)
        y = tops[-1] - STAFF - SYS_GAP - extra
    pdf.new_page()
    return pdf


# ------------------------------------------------------------ the score

SCORE_GAP = 9 * SP          # between one part's staff and the next
SYS_HEAD = 7 * SP           # the top part's header band


SCORE_FAMS = (('wind', 'winds'), ('brass', 'brass'),
              ('strings', 'strings'), ('voice', 'voices'))


def _score_family(sound):
    s = (sound or '').lower()
    for pre, fam in SCORE_FAMS:
        if s.startswith(pre):
            return fam
    return 'rhythm'


# the short names a working score uses on its later systems
SHORT_NAMES = {
    'soprano': 'Sop.', 'alto': 'Alto', 'tenor': 'Ten.', 'bass': 'Bass',
    'baritone': 'Bari.', 'bari': 'Bari.', 'mezzo': 'Mez.',
    'saxophone': 'Sax.', 'sax': 'Sax.', 'clarinet': 'Cl.',
    'flute': 'Fl.', 'piccolo': 'Picc.', 'oboe': 'Ob.',
    'bassoon': 'Bsn.', 'trumpet': 'Tpt.', 'flugelhorn': 'Flgh.',
    'flugel': 'Flgh.', 'cornet': 'Cor.', 'trombone': 'Tbn.',
    'bone': 'Tbn.', 'horn': 'Hn.', 'tuba': 'Tba.',
    'euphonium': 'Euph.', 'guitar': 'Gtr.', 'piano': 'Pno.',
    'keyboard': 'Kbd.', 'keyboards': 'Kbd.', 'keys': 'Kbd.',
    'organ': 'Org.', 'synth': 'Synth', 'synthesizer': 'Synth',
    'drums': 'Dr.', 'drum': 'Dr.', 'kit': 'Dr.',
    'percussion': 'Perc.', 'vibraphone': 'Vib.', 'vibes': 'Vib.',
    'marimba': 'Mar.', 'xylophone': 'Xyl.', 'glockenspiel': 'Glock.',
    'bells': 'Glock.', 'violin': 'Vln.', 'viola': 'Vla.',
    'cello': 'Vc.', 'violoncello': 'Vc.', 'contrabass': 'Cb.',
    'harp': 'Hp.', 'voice': 'Vox', 'vocal': 'Vox', 'vocals': 'Vox',
    'lead': 'Ld.', 'electric': 'El.', 'acoustic': 'Ac.',
    'upright': 'Upr.', 'choir': 'Choir',
}


def _abbrev(name):
    """A continuation-page staff name: 'bass trombone 2' -> 'Bass
    Tbn. 2' — the full names live on page one, the way a working
    score prints them, in the abbreviations players know (it had cut
    every long word at four letters: "Teno.", "Sopr.")."""
    out = []
    for w in name.split():
        low = w.lower()
        if w.isdigit() or low == 'in' or w[0] in '(':
            out.append(w)       # "Alto in Eb", "(4-string)", never "In"
        elif low in SHORT_NAMES:
            out.append(SHORT_NAMES[low])
        elif len(w) > 4:
            # through the first consonant after the first vowel
            k = next((i for i, c in enumerate(low)
                      if c in 'aeiouy'), 0)
            k = next((i for i in range(k + 1, len(low))
                      if low[i] not in 'aeiouy'), len(low) - 1)
            out.append(w[:k + 1].capitalize() + '.')
        else:
            out.append(w.capitalize())
    return ' '.join(out)


def display_name(pdf, name):
    """A part's name as a stand shows it: "Trumpet in B♭", not
    "trumpet in Bb" — each word capitalized (the writer's own
    lowercase is fine for files and speech, not for ink), the key a
    real flat or sharp when the face can draw one."""
    words = []
    for w in name.split(' '):
        if w and w[0].islower() and w not in ('in', 'and', 'of', 'the',
                                             'a', 'or'):
            w = w[0].upper() + w[1:]
        words.append(w)
    out = ' '.join(words)
    face = getattr(pdf, 'faces', {}).get('H')
    if face and face.cmap.get(0x266D):
        out = re.sub(r'\b(in [A-G])b\b', '\\1\u266d', out)
        out = re.sub(r'\b(in [A-G])#', '\\1\u266f', out)
    return out


def engrave_score(xml, pids, names, pdf_path, look=None):
    """Every part, stacked and synchronized — the conductor's page,
    drawn at score size: the whole layout happens on a virtual page and
    one PDF transform shrinks it, the way real scores drop the staff
    size rather than the music."""
    parts = []
    for pid in pids:
        measures, why = parse_part(xml, pid)
        if measures is None:
            return False, f"{names.get(pid, pid)} needs {why}"
        staves = measures[0]['state']['staves'] if measures else 1
        parts.append((keyed_name(names.get(pid, pid), xml, pid), measures,
                      staves))
    sounds = {}
    for pid, body in re.findall(r'<score-part id="([^"]+)">(.*?)'
                                r'</score-part>', xml, re.S):
        sn = re.search(r'<instrument-sound>([^<]*)</instrument-sound>',
                       body)
        sounds[pid] = sn.group(1) if sn else ''
    fams = [_score_family(sounds.get(pid)) for pid in pids]
    # consecutive same-family parts share a bracket and a barline
    spans, i = [], 0
    while i < len(fams):
        j = i
        while j + 1 < len(fams) and fams[j + 1] == fams[i]:
            j += 1
        spans.append((i, j))
        i = j + 1
    for _, ms, _ in parts:
        for m in ms:
            m['_score'] = True
    counts = {len(m) for _, m, _ in parts}
    if len(counts) != 1:
        return False, "parts of different lengths (report that)"
    nmeas = counts.pop()
    title = re.search(r'<work-title>([^<]*)</work-title>', xml)
    composer = re.search(r'<creator type="composer">([^<]*)</creator>', xml)

    widths = [max(measure_width(m[j]) for _, m, _ in parts)
              for j in range(nmeas)]

    gaps = [staff_gap(m) for _, m, _ in parts]
    # a part singing more than one verse needs a lyric line per verse,
    # beside any room a closed score's own lines of words take
    belows = [words_below(m) + (verse_count(m) - 1) * VERSE_STEP
              for _, m, _ in parts]
    sys_h = (sum(part_height(s, g, b) for (_, _, s), g, b
                 in zip(parts, gaps, belows))
             + (len(parts) - 1) * SCORE_GAP)
    per_sys = sys_h + SYS_HEAD + 4 * SP
    want = 2 if len(parts) > 3 else 3
    # a conductor's page is landscape — every working score is
    pw, ph = PAGE_H, PAGE_W
    scale = max(0.38, min(0.75,
                (ph - 2 * MARGIN - TITLE_H) / (want * per_sys)))
    pdf = Pdf(scale=scale, music=music_font(), faces=text_faces(look),
              page=(pw, ph))
    W, H, M = pw / scale, ph / scale, MARGIN / scale

    low = title_block(pdf, xml, W, H, M, k=1 / scale)
    y = under_credits(H - M - TITLE_H / scale - SYS_HEAD, low)
    if low is not None and any(m.get('signs')
                               for _, ms, _ in parts for m in ms[:12]):
        y = min(y, low - HEAD_CLEAR - 3.6 * SP)

    lead_guess = 12 * SP
    carries = [dict() for _ in parts]
    wedge_runs = [dict() for _ in parts]
    avail = W - 2 * M - lead_guess
    rows = [ms for _, ms, _ in parts]
    # a conductor's score runs eight bars a system, two of the parts'
    # lines, as Charlie Rosen's full scores do
    systems = plan_lines(rows[0], avail,
                         lambda j: max(measure_floor(r[j]) for r in rows),
                         rows=rows, per_line=2 * LINE_BARS)
    widths = [max(measure_width(r[j]) for r in rows) for j in range(nmeas)]
    floors = [max(measure_floor(r[j]) for r in rows) for j in range(nmeas)]

    for si, cols in enumerate(systems):
        # a staff whose changes climb over a high note gets that much
        # more room above it, so the lift never lands in the staff over
        # it; the rest of the system moves down to make the room
        lifts = [max((chord_height(measures[j], 0.0, measures[j]['state'])
                      - 1.5 * SP for j in cols), default=0.0)
                 for _, measures, _ in parts]
        if y - sys_h - sum(lifts) < M:
            pdf.new_page()
            y = H - M - SYS_HEAD
        part_tops = []
        py = y
        for pi, (pname, measures, staves) in enumerate(parts):
            py -= lifts[pi]
            part_tops.append(staff_tops(py, staves, gaps[pi]))
            py -= part_height(staves, gaps[pi], belows[pi]) + SCORE_GAP
        for (pname, measures, staves), tops in zip(parts, part_tops):
            if staves > 1:
                draw_brace(pdf, M - 2, tops[0], tops[-1] - STAFF)
            # clear of the section bracket at M-5 (the last letters of
            # "Saxophone" were hiding under it)
            draw_part_name(pdf, M - (16 if staves > 1 else 10),
                           (tops[0] + tops[-1] - STAFF) / 2 - 3,
                           pname if si == 0 else _abbrev(pname),
                           size=8.5)
        pdf.line(M, part_tops[0][0], M, part_tops[-1][-1] - STAFF, w=1.4)
        for i0, i1 in spans:
            if i1 == i0:
                continue
            bt = part_tops[i0][0]
            bb = part_tops[i1][-1] - STAFF
            bx = M - 5
            pdf.line(bx, bt + 1, bx, bb - 1, w=2.6)
            pdf.line(bx - 3.5, bt + 1, bx, bt + 1, w=2.2)
            pdf.line(bx - 3.5, bb - 1, bx, bb - 1, w=2.2)
        x0 = M
        lead = 0
        for (pname, measures, staves), tops in zip(parts, part_tops):
            state = measures[cols[0]]['state']
            for st, stop in enumerate(tops, 1):
                draw_clef(pdf, x0 + 1.2 * SP, stop,
                          state['clefs'].get(st, 'G'))
                xk = draw_key(pdf, x0 + 6.5 * SP, stop, state['fifths'],
                              state['clefs'].get(st, 'G'),
                              measures[cols[0]])
                lead = max(lead, xk - x0)
        x = x0 + lead
        room = W - M - x
        if si == len(systems) - 1:
            room = min(room, 1.15 * sum(widths[j] for j in cols))
        shares = dict(zip(cols, share_line([widths[j] for j in cols],
                                           [floors[j] for j in cols],
                                           room)))
        end_x = min(W - M, x + sum(shares.values()))
        for tops in part_tops:
            for stop in tops:
                for i in range(5):
                    pdf.line(M, stop - i * SP, end_x, stop - i * SP,
                             w=0.7)
        col_xs = []
        for mi, j in enumerate(cols):
            w = shares[j]
            col_xs.append(x)
            for pi, ((pname, measures, staves), tops) in enumerate(
                    zip(parts, part_tops)):
                draw_measure(pdf, measures[j], x, tops, w,
                             first_in_system=(mi == 0),
                             carry=carries[pi],
                             wedge_run=wedge_runs[pi])
            x += w
            for i0, i1 in spans:
                if i1 > i0:
                    pdf.line(x, part_tops[i0][0], x,
                             part_tops[i1][-1] - STAFF, w=0.8)
        # boxed bar numbers under every bar — the conductor's eye
        # finds a bar by its box, not by counting
        yb = part_tops[-1][-1] - STAFF - 2.6 * SP
        for xj, j in zip(col_xs, cols):
            num = str(parts[-1][1][j]['num'])
            if num == '0':
                continue                  # a pickup bar has no number
            tw = max(pdf.tw(num, 7, 'H'), 7)
            pdf.text(xj + 2.5, yb - 5, num, size=7, font='H')
            pdf.poly([(xj, yb - 7.5), (xj + tw + 5, yb - 7.5),
                      (xj + tw + 5, yb + 2.5), (xj, yb + 2.5)],
                     close=True, fill=False, w=0.6)
        for c, wr, ptops in zip(carries, wedge_runs, part_tops):
            drain_ties(pdf, c, W - M - 0.5 * SP)
            if wr.get('open') and wr['open'][0] is not None:
                xw, wk, res = wr['open']
                draw_wedge(pdf, xw, W - M - 0.5 * SP,
                           ptops[-1] - STAFF - 2.6 * SP + 3, wk,
                           open_left=res, open_right=True)
                wr['open'] = (None, wk, True)
        y = part_tops[-1][-1] - STAFF - SYS_HEAD - 2 * SP - belows[-1]
    pdf.save(pdf_path)
    return True, None


def cancelled(old, new):
    """How many of the old signature's accidentals a key change
    cancels with naturals: all of them going to C, the dropped ones
    when the same kind thins out (three sharps to one cancels C and G).
    A switch between sharps and flats prints the new kind only — the
    change of kind already says it, modern engraving practice."""
    if old == 0 or (old > 0) != (new > 0) and new != 0:
        return 0
    return abs(old) - abs(new) if abs(new) < abs(old) else 0


def key_width(meas):
    w = abs(meas['show']['key']) * 2 * SP + SP
    if meas['show'].get('cancel'):
        w += meas['show']['cancel'][1] * 2 * SP
    return w


# the tenor clef's signature is its own shape, not the treble's moved:
# moved down a seventh the sharps would climb off the staff, so the F
# sharp sits low, on the second line, and the rest zigzag up from it
KEY_SHARPS_TENOR = [2, 6, 3, 7, 4, 8, 5]
KEY_FLATS_TENOR = [5, 8, 4, 7, 3, 6, 2]


def key_positions(clef, sharps):
    """Staff positions of a signature's sharps (or flats), in order,
    or None for a staff that carries no key."""
    if clef == 'C4':
        return KEY_SHARPS_TENOR if sharps else KEY_FLATS_TENOR
    base = {'G': 0, 'G8': 0, 'F': -2, 'C': -1}.get(clef)
    if base is None:
        return None
    return [p + base for p in (KEY_SHARPS if sharps else KEY_FLATS)]


def draw_key(pdf, x, top, fifths, clef, meas):
    order = key_positions(clef, fifths > 0)
    cancel = (meas or {}).get('show', {}).get('cancel')
    if order is not None and cancel:
        # the naturals first, on the very lines the old signature used
        old, gone = cancel
        corder = key_positions(clef, old > 0)
        for i in range(abs(old) - gone, abs(old)):
            yy = top - STAFF + corder[i] * SP / 2
            draw_accidental(pdf, x, yy, 0, scale=0.9)
            x += 2 * SP
    if order is None or fifths == 0:
        return x + SP
    for i in range(abs(fifths)):
        p = order[i]
        yy = top - STAFF + p * SP / 2
        draw_accidental(pdf, x, yy, 1 if fifths > 0 else -1, scale=0.9)
        x += 2 * SP
    return x + SP


GRAND_GAP = 6.5 * SP
# a choir's two staves keep room between them for the words sung on
# the upper one, and for a second line where alto and soprano differ
CHOIR_GAP = 11 * SP


def lyric_lines(measures, staff):
    """The most lines of words any bar sings on this staff (a voice
    each)."""
    most = 0
    for m in measures:
        most = max(most, len({v for _p, ns, st, v in m['events']
                              if st == staff and any(n.lyric for n in ns)}))
    return most


def lyric_drop(measures):
    """{staff: how far its words drop} on a closed choir score. The
    lower voice's stems point down, so a low alto or bass note's stem
    reached into the words (the bass's low D through 'Lord'). The lines
    drop below the deepest stem in the piece, the same all the way
    through so every line of words stays level."""
    drop = {}
    if not measures or not any(m.get('_satb') for m in measures):
        return drop
    for m in measures:
        for _p, ns, st, v in m['events']:
            if v not in (2, 4):
                continue
            clef = m['state'].get('clefs', {}).get(st, 'G' if st == 1
                                                    else 'F')
            for n in ns:
                if n.rest or n.step is None:
                    continue
                tip = step_pos(n.step, n.octave, clef) - 7   # stem down
                need = -tip / 2 * SP + 1.6 * SP - (LYRIC_Y - 1.1 * SP)
                if need > drop.get(st, 0):
                    drop[st] = need
    for m in measures:
        m['_ly_drop'] = drop
    return drop


def staff_gap(measures):
    """The room between a part's staves: a grand staff's, or a
    choir's when words are sung on its upper staff, a line more for
    each voice singing its own."""
    if measures and measures[0]['state'].get('staves', 1) > 1:
        lines = lyric_lines(measures, 1)
        if lines:
            # and its barlines stop at each staff, leaving the words
            # between them clear, the way vocal music is barred
            for m in measures:
                m['_choir'] = True
            return CHOIR_GAP + (lines - 1) * 2.2 * SP + \
                lyric_drop(measures).get(1, 0)
    return GRAND_GAP


def words_below(measures):
    """Room a part needs under its last staff for second and later
    lines of words (the first already fits the gap below)."""
    if not measures:
        return 0.0
    last = measures[0]['state'].get('staves', 1)
    return max(0, lyric_lines(measures, last) - 1) * 2.2 * SP + \
        lyric_drop(measures).get(last, 0)


def part_height(staves, gap=GRAND_GAP, below=0.0):
    return staves * STAFF + (staves - 1) * gap + below


def staff_tops(y, staves, gap=GRAND_GAP):
    return [y - i * (STAFF + gap) for i in range(staves)]


_IN_KEY = {10: 'Bb', 3: 'Eb', 5: 'F', 9: 'A', 2: 'D', 7: 'G', 8: 'Ab',
           1: 'Db', 4: 'E', 11: 'B', 6: 'Gb'}


def keyed_name(name, xml, pid):
    """A transposing part's name says what it's in, the way every part
    on a stand does: "alto in Eb", "horn in F". Read from the part's own
    <transpose> (the interval from written to sounding), so the score and
    the parts agree; octave instruments (guitar, bass, piccolo) and
    concert-pitch parts say nothing extra, nor does a name that already
    says it."""
    if not name or re.search(r'\bin [A-G][b#♭♯]?\b', name, re.I):
        return name
    part = re.search(r'<part id="%s">(.*?)</part>' % re.escape(pid), xml,
                     re.S)
    tr = re.search(r'<transpose>(.*?)</transpose>', part.group(1) if part
                   else '', re.S)
    if not tr:
        return name
    c = re.search(r'<chromatic>(-?\d+)</chromatic>', tr.group(1))
    o = re.search(r'<octave-change>(-?\d+)</octave-change>', tr.group(1))
    pc = (int(c.group(1)) if c else 0) + 12 * (int(o.group(1)) if o else 0)
    key = _IN_KEY.get(pc % 12)
    return f"{name} in {key}" if key else name


def draw_part_name(pdf, right_x, mid_y, name, size=9.0):
    """A part's name in the left margin, right-aligned against the
    staff: wrapped onto lines that fit ("Trumpet" over "in Bb"), and
    only a single word too long for the margin is set smaller — never
    running off the page."""
    room = right_x - 6
    name = display_name(pdf, name)
    # "in Bb" is one unit on a part name: Trumpet / in Bb, never
    # Trumpet in / Bb
    words, lines = re.findall(r'\b[Ii]n [A-G][b#♭♯]?\b|\S+', name), []
    for w in words:
        if lines and pdf.tw(lines[-1] + ' ' + w, size, 'H') <= room:
            lines[-1] += ' ' + w
        else:
            lines.append(w)
    widest = max((pdf.tw(ln, size, 'H') for ln in lines), default=0)
    if widest > room:
        size = max(6.0, size * room / widest)
    lead = size * 1.15
    y = mid_y + (len(lines) - 1) * lead / 2
    for ln in lines:
        pdf.text(right_x, y, ln, size=size, font='H', right=True)
        y -= lead


def draw_brace(pdf, x, top, bottom_y):
    """The grand staff's curly brace, two mirrored strokes."""
    mid = (top + bottom_y) / 2
    for a, b in ((top, mid), (bottom_y, mid)):
        d = 1 if a > b else -1
        pdf.bez([(x, a),
                 ((x - 2.4 * SP, a - d * (a - b) * 0.32),
                  (x + 0.4 * SP, b + d * (a - b) * 0.45),
                  (x - 1.9 * SP, b))], w=1.8)


def title_block(pdf, xml, w, h, m, k=1.0):
    """The credits a working book prints: title, the from-line and
    rev under it, the Music-by / Lyrics-by / arranger stack on the
    right, and the setlist number in brackets top-right. Absent
    fields draw nothing, so old pages stay old."""
    title = re.search(r'<work-title>([^<]*)</work-title>', xml)
    number = re.search(r'<work-number>([^<]*)</work-number>', xml)
    frm = re.search(r'<source>([^<]*)</source>', xml)
    creators = dict(re.findall(
        r'<creator type="(\w+)">([^<]*)</creator>', xml))
    pdf.text(w / 2, h - m - 14 * k, title.group(1) if title else '',
             size=19 * k, font='HB', center=True)
    suby = h - m - 27 * k
    if frm:
        pdf.text(w / 2, suby, 'from "%s"' % frm.group(1),
                 size=8.5 * k, font='HO', center=True)
        suby -= 10 * k
    if creators.get('revision'):
        pdf.text(w / 2, suby, 'rev. ' + creators['revision'],
                 size=7.5 * k, font='HO', center=True)
    if number:
        pdf.text(w - m, h - m - 16 * k, '[%s]' % number.group(1),
                 size=15 * k, font='HB', right=True)
    ry = h - m - 32 * k
    low = None
    for line in (creators.get('composer'),
                 ('Lyrics by ' + creators['lyricist'])
                 if creators.get('lyricist') else None,
                 # an arranger is credited as one: a name alone under
                 # the composer read as a second composer, and alone it
                 # read as the composer (2026-12-02)
                 (creators['arranger'] if re.match(
                     r'(?i)arr\b|arranged', creators['arranger'])
                  else 'Arr. ' + creators['arranger'])
                 if creators.get('arranger') else None):
        if line:
            pdf.text(w - m, ry, line, size=9.5 * k, font='H',
                     right=True)
            low = ry - 3 * k             # the descenders of that line
            ry -= 11 * k
    return low


# a rehearsal box's top edge above its staff: the first system must sit
# low enough that a box under the credits never prints on them
HEAD_CLEAR = 4.6 * SP + 14


def beam_beat(time, div):
    """How long a beat is for beaming, stems and tuplet numbers. In
    compound time the beat is three of the bottom note, so 12/8 eighths
    beam in threes (it had flagged every one alone)."""
    num, den = time[0], time[1]
    beat = div * 4 // den
    return beat * 3 if den >= 8 and num % 3 == 0 else beat


def beam_groups(time, div):
    """(key, tuplet beat) for one bar: key(pos) names the beam group a
    bar-relative position belongs to. A bar that is not a whole number
    of quarters beams in quarters from the barline, the short end
    joining the group before it (7/8 as 2+2+3, 5/8 as 2+3, 5/16 as
    one group) — beaming by the bottom note flagged every eighth of a
    7/8 bar alone. The tuplet beat stays the quarter there, so a
    triplet in 7/8 gets one number."""
    num, den = time[0], time[1]
    beat = beam_beat(time, div)
    bar = div * 4 * num // den
    if bar % div == 0 or (den >= 8 and num % 3 == 0):
        return (lambda p, _b=beat: p // _b), beat
    starts = list(range(0, bar, div))
    if len(starts) > 1 and bar - starts[-1] <= div // 2:
        starts.pop()

    def key(p, _s=starts):
        k = 0
        while k + 1 < len(_s) and _s[k + 1] <= p:
            k += 1
        return k
    return key, div


def under_credits(y, low):
    return y if low is None else min(y, low - HEAD_CLEAR)


def draw_wedge(pdf, x1, x2, y, kind, open_left=False,
               open_right=False):
    """A hairpin on the dynamics lane. A system break cuts a span in
    two; the cut ends stay open, the way an engraver continues one —
    a resumed crescendo must never read as a second crescendo."""
    if x2 - x1 < 2:
        return
    h = 0.42 * SP
    mid = 0.55 * h
    if kind == 'crescendo':
        a1 = mid if open_left else 0.0
        a2 = mid if open_right else h
    else:
        a1 = mid if open_left else h
        a2 = mid if open_right else 0.0
    pdf.line(x1, y + a1, x2, y + a2, 0.9)
    pdf.line(x1, y - a1, x2, y - a2, 0.9)


def chord_height(meas, top, state):
    """Where a bar's changes print: above the staff, and above any note
    that climbs over it — a bass part's whole note on a ledger line
    once wore its Dm like a hat (Arco Test, 2026-09-28). A bar with
    words in the header lane and no changes lifts only as far as the
    words need, counting a tie or slur arc over a high note (Subway
    Psalm trumpet 1, bar 92: 'scene 3' printed through the slur)."""
    y = top + 1.5 * SP
    words_only = not meas['chords'] and bool(meas['texts']
                                             or meas.get('jumps'))
    if not meas['chords'] and not words_only:
        return y
    for _p, ns, st_, _v in meas['events']:
        if st_ != 1:
            continue
        # a chord's accent is drawn over the chord, whichever of its
        # notes the file hung it on (Matt's Blues bar 143)
        marked = any(getattr(n, 'marks', None) for n in ns)
        arced = any(getattr(n, 'tie_start', False)
                    or getattr(n, 'slur_start', False) for n in ns)
        for n in ns:
            if n.rest or not getattr(n, 'step', None):
                continue
            sp_ = step_pos(n.step, n.octave, state['clefs'].get(1, 'G'))
            ink = top - STAFF + sp_ * SP / 2 + 1.0 * SP
            if sp_ < 4:              # stem up from below the middle
                ink += 3.5 * SP
            elif marked:
                ink += 1.8 * SP      # an accent or marcato over the head
            elif arced and words_only:
                ink += 1.6 * SP      # the arc over a stem-down head
            if words_only:
                # the words' baseline sits 3.3 spaces over the changes'
                y = max(y, ink + 0.9 * SP - 3.3 * SP)
            else:
                y = max(y, ink + 1.3 * SP)
    # a hold over the bar sits under the changes, never through them
    # (a last chord had worn its fermata over its symbol, 2026-12-02)
    clef = state['clefs'].get(1, 'G')
    for p_, ns, st_, _v in meas['events']:
        if st_ != 1 or not any(getattr(n, 'fermata', False) for n in ns):
            continue
        ys = [top - STAFF + step_pos(n.step, n.octave, clef) * SP / 2
              for n in ns if not n.rest and getattr(n, 'step', None)]
        fy = fermata_y(top, ys or None, 0 if p_ == 0 else 1e9)
        y = max(y, fy + (2.7 if not words_only else -0.6) * SP)
    return y


def fermata_y(top, ys, dx):
    """The fermata's baseline: over the staff, over the highest head
    (ys, None for a rest), and over the bar number when the held note
    opens the bar (dx, its distance from the barline, under 5 spaces):
    a last bar's number had printed inside the arch."""
    fy = top + 0.9 * SP
    if ys:
        fy = max(fy, max(ys) + 2.4 * SP)
    if dx < 5 * SP:
        fy = max(fy, top + 2.0 * SP)
    return fy


def draw_measure(pdf, meas, x0, tops, width, first_in_system=False,
                 carry=None, wedge_run=None, lift=True):
    state = meas['state']
    div = state['div']
    top = tops[0]
    bottom_y = tops[-1] - STAFF
    x = x0 + 1.2 * SP

    show_clefs = meas['show'].get('clef')
    if show_clefs and not first_in_system:
        for st, stop in enumerate(tops, 1):
            draw_clef(pdf, x, stop, show_clefs.get(st, 'G'))
        x += 6 * SP
    if 'key' in meas['show'] and not first_in_system:
        # a mid-chart key change restates the signature where the
        # player must see it; the system head already shows it when
        # the change lands on a system's first bar
        for st, stop in enumerate(tops, 1):
            draw_key(pdf, x, stop, meas['show']['key'],
                     state['clefs'].get(st, 'G'), meas)
        x += key_width(meas)
    if 'time' in meas['show']:
        n, d = meas['show']['time']
        for stop in tops:
            if pdf.music:
                for val, yy in ((n, stop - SP), (d, stop - 3 * SP)):
                    digits = str(val)
                    tw = sum(pdf.gw(f'ts{c}', 4 * SP) for c in digits)
                    dx = x - tw / 2
                    for c in digits:
                        pdf.glyph(dx, yy, f'ts{c}', 4 * SP)
                        dx += pdf.gw(f'ts{c}', 4 * SP)
            else:
                pdf.text(x, stop - 1.9 * SP, str(n), size=2.6 * SP,
                         font='TB', center=True)
                pdf.text(x, stop - 3.9 * SP, str(d), size=2.6 * SP,
                         font='TB', center=True)
        x += 3.4 * SP

    # the header lane is one lane across the whole system: marks,
    # tempo and words advance a shared cursor so a label spilling
    # right can never sit under the next section's box (Victory's
    # INTRO/percussion/A pile-up, 2026-09-22)
    # the changes climb over a high note; the header lane (marks,
    # box, tempo, words) climbs with them so nothing stacks
    chord_y = chord_height(meas, top, state) if lift else top + 1.5 * SP
    ht = top + (chord_y - (top + 1.5 * SP))
    hx0 = -1e9
    if wedge_run is not None and not first_in_system:
        hx0 = wedge_run.get('hx', -1e9)
    tx = max(x0 + 2, hx0)
    for sg in meas.get('signs', ()):
        # the road map's own signs lead the header lane, big enough to
        # find from across the stand
        if not pdf.glyph(tx, ht + 4.4 * SP, sg, 5 * SP):
            pdf.text(tx, ht + 4.4 * SP, 'Segno' if sg == 'segno'
                     else 'Coda', size=10, font='HB')
        tx += (pdf.gw(sg, 5 * SP) if pdf.music else 3.4 * SP) + 1.4 * SP
    if meas['rehearsal']:
        bx = max(x0 - 1, hx0, tx - 2)     # after any sign, never on it
        pdf.text(bx + 4, ht + 4.6 * SP, meas['rehearsal'], size=11,
                 font='HB')
        # the face's own letter widths, not a count of them: wide
        # capitals (HEAD, SOLOS) ran into the right edge of the box
        est = pdf.tw(meas['rehearsal'], 11, 'HB') + 7
        pdf.poly([(bx, ht + 4.2 * SP), (bx + est + 1, ht + 4.2 * SP),
                  (bx + est + 1, ht + 4.6 * SP + 11),
                  (bx, ht + 4.6 * SP + 11)], close=True, fill=False,
                 w=0.9)
        tx = bx + est + 7
    if meas['metronome']:
        dot, per, unit = (tuple(meas['metronome']) + ('quarter',))[:3]
        gname = {'half': 'metNoteHalfUp', 'eighth': 'metNote8thUp',
                 '16th': 'metNote16thUp'}.get(unit, 'metNoteQuarterUp')
        # the font's own metronome note: one shape, head and stem
        # joined (the hand-drawn one came apart at small sizes), and it
        # reads as a quarter note to a screen reader
        msize = 4 * SP * 0.62
        if pdf.glyph(tx + 0.4 * SP, ht + 4.8 * SP, gname, msize):
            nx = tx + 0.4 * SP + pdf.gw(gname, msize)
            if dot:
                pdf.glyph(nx + 0.6, ht + 4.8 * SP, 'metAugmentationDot',
                          msize)
                nx += pdf.gw('metAugmentationDot', msize) + 0.6
            said = " = " + per
        else:
            notehead(pdf, tx + SP, ht + 5.2 * SP, 'black', scale=0.5)
            pdf.line(tx + 1.6 * SP, ht + 5.2 * SP, tx + 1.6 * SP,
                     ht + 6.8 * SP, w=0.8)
            nx = tx + 2.2 * SP
            said = ("." if dot else "") + " = " + per
        pdf.text(nx, ht + 4.8 * SP, said, size=8.5, font='HB')
        tx = nx + pdf.tw(said, 8.5, 'HB') + 6
    ty = ht + 4.8 * SP
    for pos, words in meas['texts']:
        frac = pos / max(meas['len'], 1)
        wx = x + frac * (x0 + width - x - 2 * SP)
        pdf.text(max(wx, tx), ty, words, size=8.5, font='HO')
        tx = max(wx, tx) + pdf.tw(words, 8.5, 'HO') + 6
    for words in meas.get('jumps', ()):
        jw = pdf.tw(words, 8.5, 'HO')
        jx = max(tx, x0 + width - 0.6 * SP - jw)
        pdf.text(jx, ty, words, size=8.5, font='HO')
        tx = jx + jw + 6
    if wedge_run is not None:
        wedge_run['hx'] = tx

    if (meas.get('left') or {}).get('repeat') == 'forward':
        meas['_repx'] = max(x0, x - 1.2 * SP)
        x += 2.4 * SP
    if meas['multi']:
        for stop in tops:
            smid = stop - STAFF / 2
            pdf.line(x + SP, smid, x0 + width - 2 * SP, smid, w=4.5)
            for xx in (x + SP, x0 + width - 2 * SP):
                pdf.line(xx, smid - 1.2 * SP, xx, smid + 1.2 * SP, w=1.2)
        pdf.text((x + x0 + width) / 2, top + 1.2 * SP,
                 str(meas['multi']), size=12, font='HB', center=True)
        draw_barline(pdf, meas, x0, tops, width)
        draw_measure_number(pdf, meas, x0, top, first_in_system)
        return x0 + width

    span = max(x0 + width - x - 2.2 * SP, 4 * SP)
    total = max(meas['len'], 1)

    # optical spacing: onsets take their rhythm's share of the bar,
    # but never sit closer than their ink allows
    needs = spaced_needs(meas)
    pts = sorted(needs)
    x_lo = x + 1.2 * SP
    x_hi = x_lo + span - 2.4 * SP
    marks = [(0, x_lo)]
    if pts:
        xs, prev = [], None
        for p in pts:
            ideal = x_lo + (p / total) * (span - 2.4 * SP)
            xi = max(ideal, x + needs[p][0] + 0.3 * SP)
            if prev is not None:
                xi = max(xi, xs[-1] + needs[prev][1]
                         + needs[p][0] + INK_GAP)
            xs.append(xi)
            prev = p
        limit = x + span - 1.2 * SP
        over = xs[-1] + needs[pts[-1]][1] - limit
        if over > 0 and xs[-1] > xs[0]:      # squeeze, best effort
            t = max((limit - needs[pts[-1]][1] - xs[0])
                    / (xs[-1] - xs[0]), 0.5)
            xs = [xs[0] + (xi - xs[0]) * t for xi in xs]
        marks = [(0, min(x_lo, xs[0]))] if pts[0] > 0 else []
        marks += list(zip(pts, xs))
        end = max(x_hi, xs[-1] + 0.5 * SP)
    else:
        end = x_hi
    if marks[-1][0] < total:
        marks.append((total, end))

    def xat(pos, extra=0.0):
        for (p0, v0), (p1, v1) in zip(marks, marks[1:]):
            if pos <= p1:
                if pos <= p0:
                    return v0 + extra
                return v0 + (pos - p0) / (p1 - p0) * (v1 - v0) + extra
        return marks[-1][1] + extra

    last_cx = None
    bar_end = x0 + width - 1.5
    for num, etype, _l in meas['ending']:
        if etype == 'start':
            # an ending's number sits on the chord line: the bar's
            # first change starts after it ("1, 2" had printed over G7)
            last_cx = x0 + 6 + pdf.tw(str(num), 8.5, 'HB') + 3 - 7
    for pos, sym in meas['chords']:
        cxs = xat(pos)
        if last_cx is not None:      # two changes never print on top
            cxs = max(cxs, last_cx + 7)
        # a push on the and of four keeps inside its bar, unless the
        # line planner gave it room to hang over (the next bar on the
        # line starts without a change of its own)
        wide = draw_chord_symbol(pdf, 0, 0, sym, measure=True)
        if cxs + wide > bar_end + meas.get('_spill', 0.0):
            cxs = max(bar_end + meas.get('_spill', 0.0) - wide,
                      (last_cx + 4) if last_cx is not None else x0,
                      cxs - 3 * SP)
        last_cx = draw_chord_symbol(pdf, cxs, chord_y, sym)
    DYN_GLYPH = {'p': 'dynP', 'f': 'dynF', 'mf': 'dynMF',
                 'mp': 'dynMP', 'pp': 'dynPP', 'ff': 'dynFF',
                 'sfz': 'dynSFZ', 'fp': 'dynFP'}
    dyn_staff = meas.get('dyn_staff') or []
    def _dynamics(tup_lows):
        # drawn after the notes, so a dynamic under a tuplet group
        # drops below that group's bracket instead of sitting on its
        # number (Subway Psalm bar 63: sfz printed through a 3)
        for di, (pos, mark) in enumerate(meas['dyn']):
            # a choir's dynamics sit under the staff they are sung on (the
            # soprano's mf under the upper staff, the bass's p under the
            # lower), between the staff and its words; anything else keeps
            # the lane under the part's last staff
            dst = dyn_staff[di] if di < len(dyn_staff) else None
            dy_ = bottom_y - 2.6 * SP
            if (meas.get('_choir') or meas.get('_satb')) and dst and \
                    dst < len(tops):
                dy_ = tops[dst - 1] - STAFF - 2.6 * SP
            dx0 = xat(pos)
            for xa, xb, ly in tup_lows:
                if xa - 3.2 * SP < dx0 < xb + 0.4 * SP:
                    dy_ = min(dy_, ly - 1.7 * SP)
            g = DYN_GLYPH.get(mark)
            if g and pdf.glyph(xat(pos), dy_, g, 4 * SP):
                continue
            # anything else — sf, fz, rf, ppp, sfp, fffff — letter by letter
            # from the font's own dynamic alphabet
            dx = xat(pos)
            if all(pdf.music and pdf.music.gids.get('dyn_' + ch)
                   for ch in mark):
                for ch in mark:
                    pdf.glyph(dx, dy_, 'dyn_' + ch, 4 * SP)
                    dx += pdf.gw('dyn_' + ch, 4 * SP) * 0.92
            else:
                pdf.text(dx, dy_, mark, size=11, font='TBI')

    low = bottom_y
    for _p, ns, st_, _v in meas['events']:
        if st_ == len(tops):
            for n in ns:
                if not n.rest:
                    low = min(low, tops[-1] - STAFF + step_pos(
                        n.step, n.octave, state['clefs'].get(
                            st_, 'G')) * SP / 2)
    for pos, kind in meas.get('pedals', ()):
        py = min(bottom_y - 5.4 * SP, low - 3.6 * SP)
        px = xat(pos)
        if kind in ('stop', 'change'):
            if not pdf.glyph(px - 1.2 * SP, py, 'pedalUp', 4 * SP):
                pdf.text(px - 1.2 * SP, py, '*', size=11, font='HB')
            px += 1.8 * SP
        if kind in ('start', 'change'):
            if not pdf.glyph(px, py, 'pedalPed', 4 * SP):
                pdf.text(px, py, 'Ped.', size=10, font='TBI')

    if wedge_run is not None:
        wy = bottom_y - 2.6 * SP + 3
        if wedge_run.get('open') and wedge_run['open'][0] is None \
                and first_in_system:
            wedge_run['open'] = (x0 + 0.6 * SP,
                                 wedge_run['open'][1], True)
        for pos, wkind in meas.get('wedges', ()):
            if wkind == 'stop':
                o = wedge_run.pop('open', None)
                if o and o[0] is not None:
                    draw_wedge(pdf, o[0], xat(pos), wy, o[1],
                               open_left=o[2])
            else:
                wedge_run['open'] = (xat(pos), wkind, False)

    if meas.get('simile'):
        mx = x0 + width / 2
        for stop in tops:
            my = stop - STAFF / 2
            if not pdf.glyph(mx - pdf.gw('repeat1Bar', 4 * SP) / 2, my,
                             'repeat1Bar', 4 * SP):
                pdf.line(mx - 1.3 * SP, my - 1.1 * SP,
                         mx + 1.3 * SP, my + 1.1 * SP, w=1.7)
                _dot(pdf, mx - 1.7 * SP, my + 0.7 * SP)
                _dot(pdf, mx + 1.7 * SP, my - 0.7 * SP)
        if meas['simile'] % 4 == 0:
            # the count over every fourth identical bar, the way
            # drummers keep their place in a long stretch of time
            pdf.text(mx, top + 1.6 * SP, f"({meas['simile']})",
                     size=8.5, font='H', center=True)
        _dynamics([])
        draw_barline(pdf, meas, x0, tops, width)
        draw_ending(pdf, meas, x0, top, width)
        draw_measure_number(pdf, meas, x0, top, first_in_system)
        return x0 + width

    beat_len = beam_groups(state['time'], div)
    streams = {}
    for pos, notes, staff, voice in meas['events']:
        streams.setdefault((staff, voice), []).append((pos, notes))
    voices_of = {}
    for staff, voice in streams:
        voices_of.setdefault(staff, set()).add(voice)
    if carry is None:
        carry = {}
    shifts = voice_shifts(pdf, streams, voices_of, state)
    acc_shifts = acc_columns(pdf, streams, voices_of, shifts)
    tup_lows = []
    for (staff, voice), evs in streams.items():
        stop = tops[min(staff, len(tops)) - 1]
        two = len(voices_of[staff]) > 1
        forced = (voice == min(voices_of[staff])) if two else None
        if two and all(all(ns[0].rest for _p, ns in streams[(staff, v)])
                       for v in voices_of[staff]):
            # every voice on the staff rests: one rest, where a rest
            # sits, not one per voice pushed apart
            if voice != min(voices_of[staff]):
                continue
            forced = None
        clef = state['clefs'].get(staff, 'G')
        # words sit under the staff they are sung on: on a choir's
        # two staves the soprano and alto's under the upper staff,
        # stacked a line per voice where they sing different words
        sung = sorted(v for v in voices_of[staff]
                      if any(n.lyric for _p, ns in streams[(staff, v)]
                             for n in ns))
        words_y = (bottom_y if staff >= len(tops) else stop - STAFF) - (
            sung.index(voice) * 2.2 * SP if voice in sung else 0) - \
            meas.get('_ly_drop', {}).get(staff, 0)
        draw_stream(pdf, evs, stop, clef, beat_len, xat, x0, width,
                    forced, words_y,
                    carry.setdefault((staff, voice), []),
                    shift=shifts.get((staff, voice)),
                    all_rests=bool(meas.get('_satb')),
                    acc_shift=acc_shifts.get((staff, voice)),
                    tup_lows=tup_lows)

    _dynamics(tup_lows)
    draw_barline(pdf, meas, x0, tops, width)
    draw_ending(pdf, meas, x0, top, width)
    draw_measure_number(pdf, meas, x0, top, first_in_system)
    return x0 + width


_EXT_CARRY = set()   # (stream, verse) whose melisma line runs on into
                     # the next bar


def _verse_y(bottom_y, v):
    return bottom_y - LYRIC_Y - (v - 1) * VERSE_STEP


def _melisma_end(events, ei, xat, half, v=1):
    """(x where a held syllable's line ends, does it run past the bar)."""
    last = None
    for p2, ns2 in events[ei + 1:]:
        if ns2[0].rest or v in (ns2[0].lyrics or {}):
            return (xat(last) + half if last is not None else -1e9), False
        last = p2
        if v in (ns2[0].ext_stop or ()):
            return xat(last) + half, False
    return (xat(last) + half if last is not None else -1e9), True


def voice_shifts(pdf, streams, voices_of, state):
    """{(staff, voice): {pos: dx}}: where two voices share a staff
    (a choir's soprano and alto) and their heads would collide, the
    stem-up voice steps a head to the right — a second apart, or the
    voices crossed. A unison of like heads is one head with two stems
    and stays put; a unison of a half and a black head, or one dotted
    and one not, sits side by side."""
    out = {}
    half = head_half(pdf)
    for staff, vs in voices_of.items():
        if len(vs) != 2:
            continue
        upv, dnv = sorted(vs)
        clef = state['clefs'].get(staff, 'G')
        at_dn = {p: ns for p, ns in streams[(staff, dnv)]
                 if not ns[0].rest}
        for p, ns in streams[(staff, upv)]:
            if ns[0].rest or p not in at_dn:
                continue
            dn = at_dn[p]
            ups = [step_pos(n.step, n.octave, clef) for n in ns]
            dns = [step_pos(n.step, n.octave, clef) for n in dn]
            gap = min(ups) - max(dns)
            if gap >= 2:
                continue
            if gap == 0 and len(ups) == len(dns) == 1:
                kind = (lambda n: (DUR_HEADS.get(n.ntype, 'black'),
                                   n.dots))
                if kind(ns[0]) == kind(dn[0]):
                    continue             # one head, two stems
            # the dotted voice is the one that steps right, so its
            # dots never land on the other voice's head
            mover = (dnv if dn[0].dots and not ns[0].dots else upv)
            out.setdefault((staff, mover), {})[p] = 2 * half + 0.2 * SP
    return out


def acc_columns(pdf, streams, voices_of, shifts):
    """{(staff, voice): {pos: dx}}: two voices on one staff with
    accidentals on the same beat each drew theirs from their own heads,
    so a natural and a flat landed on top of each other (A Flower's
    bass, bar 6). The lower voice's signs move out past the upper
    voice's columns, the way an engraver stacks them."""
    out = {}
    for staff, vs in voices_of.items():
        if len(vs) != 2:
            continue
        upv, dnv = sorted(vs)
        counts = {v: {p: sum(1 for n in ns
                             if getattr(n, 'show_acc', None) is not None)
                      for p, ns in streams[(staff, v)] if not ns[0].rest}
                  for v in (upv, dnv)}
        ups = counts[upv]
        moved = {}
        for v, w in ((upv, dnv), (dnv, upv)):
            for p, dx in (shifts.get((staff, v)) or {}).items():
                moved[p] = True
                # a voice stepped right to clear the other's heads: its
                # signs stay left of both voices (a double flat had
                # ridden along and printed on the other voice's notes)
                if counts[v].get(p):
                    out.setdefault((staff, v), {})[p] = \
                        dx + counts[w].get(p, 0) * 1.75 * SP
        for p, ns in streams[(staff, dnv)]:
            k = ups.get(p, 0)
            if ns[0].rest or not k or p in moved or not any(
                    getattr(n, 'show_acc', None) is not None for n in ns):
                continue
            out.setdefault((staff, dnv), {})[p] = k * 1.75 * SP
    return out


def draw_stream(pdf, events, top, clef, beat_len, xat, x0, width,
                forced, bottom_y, opens=None, shift=None,
                all_rests=False, acc_shift=None, tup_lows=None):
    """One voice on one staff: heads, stems, beams, ties, words.
    `opens` carries unclosed ties and slurs between measures, so an
    arc across a barline is one true curve, not a hint. `shift` moves
    a head sideways where another voice's head is in the way;
    `bottom_y` is the line the words hang from."""
    _BEAM_TIPS.clear()
    if shift:
        xat0 = xat

        def xat(p, extra=0.0, _x=xat0, _s=shift):
            return _x(p, extra) + _s.get(p, 0.0)
    mid = top - STAFF / 2
    pend_beam = []
    trem_open = []
    gliss_open = []
    slur_open = opens if opens is not None else []
    hy_open = {}            # verse -> a hyphen waiting for its syllable
    drawn = []
    tup_info = {}
    for key in sorted(k for k in _EXT_CARRY
                      if opens is not None and k[0] == id(opens)):
        # a melisma held over the barline: its line goes on here
        _EXT_CARRY.discard(key)
        v = key[1]
        end_x, more = _melisma_end(events, -1, xat, head_half(pdf), v)
        if more:
            end_x = x0 + width - 0.6 * SP
            _EXT_CARRY.add(key)
        if end_x > x0:
            pdf.line(x0 + 0.5 * SP, _verse_y(bottom_y, v), end_x,
                     _verse_y(bottom_y, v), w=0.8)
    # notes that will beam together share one stem direction, decided
    # by the whole group — a lone dissenter would get its stem drawn
    # from the wrong side of the beam, a pole through the staff
    if isinstance(beat_len, tuple):
        group_of, tup_len = beat_len
    else:
        group_of, tup_len = (lambda p, _b=beat_len: p // _b), beat_len
    # the tuplets as groups: a run of notes under one ratio closes when
    # it has filled its count (three of its first note's value for a
    # triplet, six for a sextuplet), so two half-beat triplets in one
    # beat are two threes, each over its own notes, and a quarter-note
    # triplet across the beat is one
    tup_groups = []
    run_, filled_, want_, start_ = [], 0.0, 0.0, 0
    for ei_, (p_, ns_) in enumerate(events):
        t_ = ns_[0]
        tm_ = getattr(t_, 'tmod', None)
        key_ = (tm_, getattr(t_, 'tnorm', None))
        # a run that started on a beat line also closes on the next
        # one it reaches: a sextuplet opening with a dotted rest sized
        # its group from the rest (six dotted eighths), so three beats
        # ran together under one number
        on_line_ = (run_ and tup_len and p_ > start_ and
                    start_ % tup_len == 0 and p_ % tup_len == 0)
        if run_ and (not tm_ or key_ != run_key_ or filled_ >= want_ - 1e-6
                     or on_line_
                     or p_ != events[run_[-1]][0]
                     + events[run_[-1]][1][0].dur):
            tup_groups.append(run_)
            run_ = []
        if not tm_:
            continue
        nominal_ = t_.dur * tm_ / (getattr(t_, 'tnorm', None) or 1)
        if not run_:
            run_key_, filled_, want_ = key_, 0.0, tm_ * nominal_
            start_ = p_
        # the group counts in its shortest value: a sixteenth triplet
        # opening on an eighth (eighth + sixteenth) is one three, and
        # sizing it from that first eighth ran it into the next group
        # under one bracket
        want_ = min(want_, tm_ * nominal_)
        run_.append(ei_)
        filled_ += nominal_
    if run_:
        tup_groups.append(run_)
    tup_of = {i_: g_ for g_ in tup_groups for i_ in g_}
    beat_ps = {}
    for pos, notes in events:
        n0 = notes[0]
        if n0.rest or not FLAGS.get(n0.ntype, 0):
            continue
        beat_ps.setdefault(group_of(pos), []).extend(
            step_pos(n.step, n.octave, clef) for n in notes)
    beat_dir = {b: (sum(ps) / len(ps)) < 4 for b, ps in beat_ps.items()}
    for ei, (pos, notes) in enumerate(events):
        n0 = notes[0]
        cx = xat(pos)
        if n0.rest:
            flush_beam(pdf, pend_beam)
            pend_beam = []
            if len(events) == 1 and not n0.measure_rest and \
                    forced is not None:
                # a voice silent the whole bar takes the whole-bar rest
                # whatever the meter (a choir alto's 3/4 bar of rest
                # had printed as an undotted half rest)
                n0.measure_rest = True
            if n0.measure_rest and forced is False and not all_rests:
                continue           # the second voice's filler rest
            # paired voices keep their rests apart: the up-stem voice
            # rests high, the down-stem voice low (a choir's whole-bar
            # rest hangs from the second line up, a line under its
            # usual place)
            rest_dy = 0 if forced is None else (
                SP if forced else
                -2 * SP if all_rests and (n0.measure_rest
                                          or n0.ntype == 'whole')
                else -1.5 * SP)
            if n0.measure_rest:
                # a whole-bar rest sits in the middle of the bar, and
                # never wears a dot (a 3/4 pickup bar's read as a dotted
                # whole rest)
                cx = (xat(0) - 1.5 * SP + x0 + width) / 2
            draw_rest(pdf, cx, top,
                      'measure' if n0.measure_rest else n0.ntype,
                      dy=rest_dy)
            dot_x = cx + 1.6 * SP
            for _ in range(0 if n0.measure_rest else n0.dots):
                _dot(pdf, dot_x, mid + 0.5 * SP)
                dot_x += 3.4
            if getattr(n0, 'fermata', False):
                # the phrase-end hold sits over the silence too
                fy = fermata_y(top, None, cx - x0)
                if not pdf.glyph(cx - 1.2 * SP, fy, 'fermata', 4 * SP):
                    pdf.line(cx - 1.6 * SP, fy, cx, fy + 1.2 * SP, 0.9)
                    pdf.line(cx, fy + 1.2 * SP, cx + 1.6 * SP, fy, 0.9)
                    pdf.text(cx - 1, fy + 0.5, '.', size=8, font='HB')
            continue
        scale = 0.68 if n0.cue else 1.0
        ps = [step_pos(n.step, n.octave, clef) for n in notes]
        ys = [top - STAFF + p * SP / 2 for p in ps]
        if forced is not None:
            up = forced
        elif FLAGS.get(n0.ntype, 0) and group_of(pos) in beat_dir:
            up = beat_dir[group_of(pos)]
        else:
            up = (sum(ps) / len(ps)) < 4
        half = head_half(pdf, scale, 'slash' if n0.slash else 'black')
        ledge = half + 0.45 * SP * scale
        # a second puts one head across the stem: the upper one to the
        # right of an up stem, the lower one to the left of a down stem
        order = sorted(range(len(ps)), key=lambda i: ps[i],
                       reverse=not up)
        side = {}
        prev_p, flip = None, False
        for i in order:
            flip = (not flip) if (prev_p is not None
                                  and abs(ps[i] - prev_p) == 1) else False
            side[i] = flip
            prev_p = ps[i]
        shove = (2 * half - 1.1 * scale) * (1 if up else -1)
        dxs = [shove if side[i] else 0 for i in range(len(ps))]
        # ledger lines reach under every head on them, a displaced one
        # included
        lines_at = {}
        for p, dx in zip(ps, dxs):
            for lp in (range(-2, p - 1, -2) if p < -1 else
                       range(10, p + 1, 2) if p > 9 else ()):
                lo_, hi_ = lines_at.get(lp, (0, 0))
                lines_at[lp] = (min(lo_, dx), max(hi_, dx))
        for lp, (lo_, hi_) in lines_at.items():
            pdf.line(cx + lo_ - ledge, top - STAFF + lp * SP / 2,
                     cx + hi_ + ledge, top - STAFF + lp * SP / 2, w=0.8)
        # accidentals stand a quarter space off the leftmost head
        # (2.1 spaces was the fallback oval's distance; off Leland's
        # head it left a gap a reader takes for another note's sign)
        acc_r = cx + min(dxs) - half - 0.25 * SP * scale - \
            (acc_shift or {}).get(pos, 0.0)
        acc_drawn = False
        for n, yy in zip(notes, ys):
            if getattr(n, 'show_acc', None) is not None:
                gname = {1: 'sharp', -1: 'flat', 0: 'natural',
                         2: 'dblSharp', -2: 'dblFlat'}.get(n.show_acc)
                gw_ = (pdf.gw(gname, 4 * SP * scale) if gname else 0) \
                    or 1.7 * SP * scale
                draw_accidental(pdf, acc_r - 0.4 * gw_, yy, n.show_acc,
                                scale=scale)
                acc_r -= gw_ + 0.15 * SP * scale
                acc_drawn = True
        ax = acc_r
        if n0.graces:
            draw_graces(pdf, n0, (ax if acc_drawn
                                  else cx - 1.4 * SP) - GRACE_STEP * 0.6,
                        top, clef)
        head = (('slash-open' if n0.ntype in ('half', 'whole')
                 else 'slash') if n0.slash
                else DUR_HEADS.get(n0.ntype, 'black'))
        for i, (n, yy) in enumerate(zip(notes, ys)):
            dx = dxs[i]
            h = head
            if getattr(n, 'head', None) in ('x', 'circle-x', 'diamond',
                                            'triangle', 'slashed'):
                h = n.head
            notehead(pdf, cx + dx, yy, h, scale=scale, parens=n.parens)
        # dots follow the rightmost head
        dot_x = cx + max(dxs) + half + 0.6 * SP
        for _ in range(n0.dots):
            for yy in ys:
                _dot(pdf, dot_x, yy + (0 if (round(yy - top) % round(SP))
                                       else 0.5 * SP))
            dot_x += 3.4
        stem_x = cx + (half - 0.55 * scale) * (1 if up else -1)
        # a time slash has no stem (the part says <stem>none</stem>);
        # only a kick, rhythm to play, wears one. Every slash had been
        # drawn stemmed (Matthew, 2026-12-11: "no stems ... just
        # slashes")
        stemless = n0.slash and not n0.kick
        if n0.ntype != 'whole' and not stemless:
            lo, hi = min(ys), max(ys)
            tip = (hi + 3.4 * SP * scale) if up else (lo - 3.4 * SP * scale)
            corner = 0.9 * SP * scale if n0.slash else 0
            pdf.line(stem_x, (lo + corner if up else hi - corner), stem_x,
                     tip, w=1.1 * scale)
        else:
            tip = max(ys) if up else min(ys)
        nflags = 0 if stemless else FLAGS.get(n0.ntype, 0)
        if nflags:
            same_beat = [e for e in events
                         if group_of(e[0]) == group_of(pos)
                         and not e[1][0].rest
                         and FLAGS.get(e[1][0].ntype, 0)]
            if len(same_beat) > 1:
                pend_beam.append((stem_x, tip, up, nflags))
                if pos == max(e[0] for e in same_beat):
                    flush_beam(pdf, pend_beam)
                    pend_beam = []
            else:
                draw_flag(pdf, stem_x, tip, up, nflags, scale=scale)
        else:
            flush_beam(pdf, pend_beam)
            pend_beam = []
        # a chord's marks are the chord's: the writer puts an accent
        # on its last note, a choke rides the cymbal wherever it sits
        marks = list(dict.fromkeys(m for n in notes for m in n.marks)) \
            or next(([n.artic] for n in notes if n.artic), [])
        for mk in marks:
            if mk in BEND_MARKS:
                # a bend leaves or lands on the head itself: a scoop
                # rises into the lowest note, a plop drops onto the
                # top one, a doit leaves the top, a fall the bottom.
                # Placed by stem side it hung two spaces off the note
                # (Subway Psalm bar 59: a scoop floating under the staff)
                ay = max(ys) if mk in ('plop', 'doit', 'doit-short') \
                    else min(ys)
                acx = cx
                if mk in ('falloff', 'doit', 'doit-short') and n0.dots:
                    acx = dot_x - SP     # off the end, past the dots
                if mk in ('scoop', 'plop') and any(
                        getattr(n, 'show_acc', None) is not None
                        for n in notes):
                    acx -= 1.9 * SP    # start left of the accidental
                draw_artic(pdf, acx, ay, mk)
        # near the head, on the side away from the stem, stacking out;
        # accents and string/brass/ornament signs above, outside them
        near_hi = max(ys)
        for k, mk in enumerate(m for m in marks if m in NEAR_MARKS):
            if up:
                draw_mark(pdf, cx, min(ys) - 2.2 * SP - k * 1.5 * SP, mk)
            else:
                near_hi = max(ys) + 1.6 * SP + k * 1.5 * SP
                draw_mark(pdf, cx, near_hi, mk)
        base = max(top + 0.6 * SP, max(ys) + 1.8 * SP,
                   near_hi + 1.6 * SP if near_hi > max(ys) else -1e9,
                   # over an up stem the accent clears the stem's end
                   # (and the beam there), never sits on it
                   tip + 1.3 * SP if up and n0.ntype != 'whole'
                   else -1e9)
        for k, mk in enumerate(m for m in marks if m in ABOVE_MARKS):
            draw_mark(pdf, cx, base + k * 1.9 * SP, mk)
        for mk in (m for m in marks if m in AFTER_MARKS):
            draw_mark(pdf, xat(pos + n0.dur) - 0.9 * SP
                      if n0.dur else cx + 3 * SP, top + 0.9 * SP, mk)
        if n0.arp and len(ys) > 1:
            # a rolled chord: a wavy line up the chord's left side
            ax0 = cx - 2.6 * SP - (1.7 * SP if any(
                getattr(n, 'show_acc', None) is not None
                for n in notes) else 0)
            yy, k = min(ys) - 0.6 * SP, 0
            while yy < max(ys) + 0.6 * SP:
                pdf.line(ax0 + (0.35 * SP if k % 2 else -0.35 * SP), yy,
                         ax0 + (-0.35 * SP if k % 2 else 0.35 * SP),
                         yy + 0.6 * SP, w=0.9)
                yy += 0.6 * SP
                k += 1
        if n0.gliss == 'start':
            gliss_open[:] = [cx + 1.6 * SP, sum(ys) / len(ys),
                             n0.gliss_to]
        elif n0.gliss == 'stop' and gliss_open:
            gx, gy, _to = gliss_open
            gliss_open[:] = []
            pdf.line(gx, gy, cx - 1.8 * SP, sum(ys) / len(ys), w=1.1)
        if getattr(n0, 'fermata', False):
            fy = fermata_y(top, ys, cx - x0)
            if not pdf.glyph(cx - 1.2 * SP, fy, 'fermata', 4 * SP):
                # no music font: a small arch and its dot
                pdf.line(cx - 1.6 * SP, fy, cx, fy + 1.2 * SP, 0.9)
                pdf.line(cx, fy + 1.2 * SP, cx + 1.6 * SP, fy, 0.9)
                pdf.text(cx - 1, fy + 0.5, '.', size=8, font='HB')
        closing = (n0.tie_stop or n0.slur_stop) and slur_open
        # every note under an open slur raises (or lowers) what the arc
        # must clear: a higher middle note had the slur run through it
        for o in slur_open[:-1] if closing else slur_open:
            # slurs only: a tie's seventh slot is its heads' list, and
            # points written there broke the system-turn drain
            # (2026-12-02, every part of a swing chart with held notes
            # under slurs fell back to MuseScore)
            if len(o) > 6 and o[0] is not None and o[3] == 'slur':
                o[6].append((cx, max(ys) + (1.6 * SP if any(
                    getattr(n, 'show_acc', None) is not None
                    for n in notes) else 0), min(ys)))
        if closing:
            sx, sy, sup, *more = slur_open.pop()
            slur = bool(more) and more[0] == 'slur'
            if slur and more[1] != up and not sup:
                # stems both ways under one slur: it goes above
                sup, sy = True, more[2] + 0.9 * SP
            acc = any(getattr(n, 'show_acc', None) is not None
                      for n in notes)
            if slur:
                # a slur lands over (or under) the head's middle, clear
                # of its accidental, not on the head's edge
                ex = cx
                ey = (max(ys) + (1.7 if acc else 0.9) * SP if sup
                      else min(ys) - 0.9 * SP)
            else:
                ex = cx - 0.8 * half
                ey = max(ys) if sup else min(ys)
            if sx is None:      # broken at the system turn: the
                sx = max(x0 + 0.8 * SP, cx - 5 * SP)
                sy = ey         # incoming half, flat to the note
            span = max(ex - sx, 1)
            h = min(2.2 * SP, max(0.5 * SP, 0.3 * span))
            if slur and len(more) > 3:
                # high enough to clear every note under it, measured at
                # that note's own place along the curve (the bezier
                # rises 3t(1-t) of the arc above the chord line there)
                for px, phi, plo in more[3]:
                    t = min(max((px - sx) / span, 0.08), 0.92)
                    line_y = sy + (ey - sy) * t
                    gap = (phi + 0.9 * SP - line_y if sup
                           else line_y - (plo - 0.9 * SP))
                    h = max(h, gap / (3 * t * (1 - t)))
                h = min(5 * SP, h)
            arc = h * (1 if sup else -1)
            lift = 0.27 * arc if not slur else 0
            ends = tied_ys(notes, ys, 'stop')
            starts = more[3] if not slur and len(more) > 3 else None
            if starts and len(starts) == len(ends) and (
                    len(ends) > 1 or ends[0] != ey):
                # a chord's ties, each head to its own head; a tie
                # broken at the system turn starts flat to its note
                for (ty, tsup), tey in zip(starts, ends):
                    a = h * (1 if tsup else -1)
                    tsy = tey if ty is None else ty
                    draw_arc(pdf, sx, tsy + 0.27 * a, ex,
                             tey + 0.27 * a, a)
            else:
                draw_arc(pdf, sx, sy + lift, ex, ey + lift, arc)
        if n0.tie_start or n0.slur_start:
            # two voices on a staff: each one's ties and slurs bow away
            # from the other, on its own stem side
            sup = up if forced is not None else not up
            if n0.slur_start and not n0.tie_start:
                slur_open.append([cx, (max(ys) + 0.9 * SP if sup
                                       else min(ys) - 0.9 * SP), sup,
                                  'slur', up, max(ys), []])
            else:
                # every tied head gets its own tie: one per note of a
                # chord (it had drawn a single arc for the whole chord)
                slur_open.append((cx + 0.8 * half,
                                  (max(ys) if sup else min(ys)), sup,
                                  'tie', up, max(ys),
                                  tie_dirs(tied_ys(notes, ys, 'start'),
                                           sup, forced is not None)))
        for v, (syl, txt, ext) in sorted((n0.lyrics or {}).items()):
            # each verse on its own line under the staff, verse 1 on
            # top; with several verses, each verse's first syllable
            # carries its number
            ly = _verse_y(bottom_y, v)
            shown = txt
            lx = pdf.text(cx, ly, shown, size=LYRIC_SIZE, font='H',
                          center=True)
            if v in hy_open:
                # the hyphen sits halfway between its two syllables,
                # the way a choral part prints it ("Mid - night", not
                # "Mid -    night")
                hx, hy = hy_open.pop(v)
                hw = pdf.tw('-', LYRIC_SIZE, 'H')
                pdf.text(max(hx + 1, (hx + lx - hw) / 2), hy, '-',
                         size=LYRIC_SIZE, font='H')
            if syl not in ('single', 'end'):
                hy_open[v] = (lx + pdf.tw(shown, LYRIC_SIZE, 'H'), ly)
            if v in (n0.vfirst or ()):
                tag = f"{v}. "
                pdf.text(lx - pdf.tw(tag, LYRIC_SIZE, 'H'), ly, tag,
                         size=LYRIC_SIZE, font='H')
            if ext:
                # the line runs under every note the vowel is held
                # through, to the last one (it had stopped at the
                # syllable's own note), on into the next bar if need be
                end_x, more = _melisma_end(events, ei, xat, half, v)
                if more:
                    end_x = x0 + width - 0.6 * SP
                    _EXT_CARRY.add((id(slur_open), v))
                pdf.line(lx + pdf.tw(shown, LYRIC_SIZE, 'H') + 2, ly,
                         max(end_x, xat(pos + n0.dur * 0.9)), ly, w=0.8)
        if n0.trill or n0.wavy:
            draw_trill(pdf, n0, cx, ys, top, clef,
                       xat(pos + n0.dur) if n0.dur else cx + 3 * SP)
        if n0.trem and n0.ntype != 'whole':
            # strokes across the stem, halfway along it
            sy = (tip + (min(ys) if up else max(ys))) / 2
            for k in range(n0.trem):
                yk = sy + (k - (n0.trem - 1) / 2) * 0.9 * SP
                pdf.poly([(stem_x - 1.1 * SP, yk - 0.45 * SP),
                          (stem_x + 1.1 * SP, yk + 0.15 * SP),
                          (stem_x + 1.1 * SP, yk + 0.55 * SP),
                          (stem_x - 1.1 * SP, yk - 0.05 * SP)], fill=True)
        elif n0.trem:
            for k in range(n0.trem):
                yk = max(ys) + 2.2 * SP + k * 0.9 * SP
                pdf.poly([(cx - 1.1 * SP, yk - 0.45 * SP),
                          (cx + 1.1 * SP, yk + 0.15 * SP),
                          (cx + 1.1 * SP, yk + 0.55 * SP),
                          (cx - 1.1 * SP, yk - 0.05 * SP)], fill=True)
        if n0.trem2:
            kind, nb = n0.trem2
            ym = sum(ys) / len(ys)
            if kind == 'start':
                trem_open[:] = [cx, ym]
            elif trem_open:
                # the fingered tremolo: beams floating between the two
                # heads, the way the orchestral books print it
                x1, y1 = trem_open
                trem_open[:] = []
                xa, xb = x1 + 1.8 * SP, cx - 1.8 * SP
                if xb - xa > 6 * SP:
                    # short and centred, however far apart the heads
                    # sit — engravers never stretch these across a bar
                    mid_x, span = (xa + xb) / 2, 3 * SP
                    frac_a = (mid_x - span - x1) / max(cx - x1, 1)
                    frac_b = (mid_x + span - x1) / max(cx - x1, 1)
                    y1, ym = (y1 + (ym - y1) * frac_a,
                              y1 + (ym - y1) * frac_b)
                    xa, xb = mid_x - span, mid_x + span
                lift = 1.2 * SP
                for k in range(nb):
                    dy = lift - k * 0.9 * SP
                    pdf.poly([(xa, y1 + dy), (xb, ym + dy),
                              (xb, ym + dy - 0.5 * SP),
                              (xa, y1 + dy - 0.5 * SP)], fill=True)
        grp = tup_of.get(ei)
        # each tuplet group gathers its notes' reach here and is drawn
        # once the bar's beams are down: a bracket over (or under) the
        # whole group with the number in a gap at its middle, the way
        # a printed part shows a triplet. A number alone floated over
        # the first stem and read as a stray digit, and a group with
        # rests or no beam had nothing showing what the 3 covered.
        if n0.tmod and not n0.trem2 and grp:
            ti_ = tup_info.setdefault(id(grp), {
                'grp': grp, 'n': n0.tmod, 'ups': [], 'hi': [], 'lo': [],
                'half': half, 'beamed': False})
            stem_ = n0.ntype != 'whole'
            ti_['ups'].append(up)
            ti_['hi'].append(max(ys + ([tip] if stem_ and up else [])))
            ti_['lo'].append(min(ys + ([tip] if stem_ and not up else [])))
            if nflags:
                ti_['beamed'] = True
    flush_beam(pdf, pend_beam)
    for ti_ in tup_info.values():
        gx = [xat(events[g][0]) for g in ti_['grp']]
        for bx, by, bup in _BEAM_TIPS:
            if min(gx) - SP <= bx <= max(gx) + 1.6 * SP:
                (ti_['hi'] if bup else ti_['lo']).append(by)
        low_ = draw_tuplet_bracket(pdf, ti_, [xat(events[g][0])
                                              for g in ti_['grp']], top)
        if low_ and tup_lows is not None:
            tup_lows.append(low_)
    ott = [(xat(pos), pos, notes[0].ott) for pos, notes in events
           if not notes[0].rest and notes[0].ott]
    if ott:
        label = ott[0][2]
        above = not label.endswith('b')
        oy = (top + 3.4 * SP) if above else (top - STAFF - 4.2 * SP)
        x1 = ott[0][0] - 1.2 * SP
        pdf.text(x1, oy, label, size=9, font='TBI')
        x2 = max(ott[-1][0] + 1.6 * SP, x1 + 4 * SP)
        xx = x1 + 3.2 * SP
        while xx < x2 - 0.4 * SP:
            pdf.line(xx, oy + 0.7 * SP, min(xx + 0.7 * SP, x2),
                     oy + 0.7 * SP, w=0.7)
            xx += 1.4 * SP
        last_pos = ott[-1][1]
        if any(p_ > last_pos and not ns[0].rest and not ns[0].ott
               for p_, ns in events):
            pdf.line(x2, oy + 0.7 * SP, x2,
                     oy + (0 if above else 1.4) * SP - (0.0), w=0.7)
    for hx, hy in hy_open.values():
        # the word goes on in the next bar: its hyphen before the line
        hw = pdf.tw('-', LYRIC_SIZE, 'H')
        pdf.text(max(hx + 1.5, min(hx + 2.5 * SP, x0 + width - hw - 3)),
                 hy, '-', size=LYRIC_SIZE, font='H')
    if gliss_open and gliss_open[2]:
        # it lands in the next bar: head for that note's height
        gx, gy, (st, oc) = gliss_open
        ty = top - STAFF + step_pos(st, oc, clef) * SP / 2
        pdf.line(gx, gy, x0 + width - 0.6 * SP, gy + (ty - gy) * 0.8,
                 w=1.1)
    elif gliss_open:
        # a slide with no landing (how Sibelius writes a slide off a
        # note): a short line down and away
        gx, gy, _to = gliss_open
        pdf.line(gx, gy, gx + 3.0 * SP, gy - 1.6 * SP, w=1.1)


def tied_ys(notes, ys, kind):
    """The heights of a chord's tied heads, top first. A chord marked
    tied as a whole (no head says which) ties every head."""
    flag = 'tie_start' if kind == 'start' else 'tie_stop'
    picked = [y for n, y in zip(notes, ys) if getattr(n, flag, False)]
    return sorted(picked or ys, reverse=True)


def tie_dirs(tys, sup, two_voices):
    """Which way each tie bows: one tie goes the way it always has
    (away from the stem); a chord's ties split, the upper half over
    and the lower half under, a middle one away from the stem. With two
    voices on the staff every tie bows to its own voice's side."""
    if len(tys) == 1 or two_voices:
        return [(y, sup) for y in tys]
    k = len(tys)
    out = []
    for i, y in enumerate(tys):
        if k % 2 and i == k // 2:
            out.append((y, sup))
        else:
            out.append((y, i < k / 2))
    return out


def drain_ties(pdf, carry, edge):
    """A system ends: every open tie draws its outgoing half to the
    right edge and becomes a resume marker for the next system's
    incoming half."""
    for key, opens in carry.items():
        fresh = []
        for sx, sy, sup, *more in opens:
            if sx is None:
                continue            # never landed; let it go quietly
            size = min(1.8 * SP, max(0.5 * SP, 0.3 * (edge - sx)))
            ties = (more[3] if len(more) > 3 and more[0] == 'tie'
                    and more[3] else [(sy, sup)])
            for ty, tsup in ties:
                arc = size * (1 if tsup else -1)
                draw_arc(pdf, sx, ty + 0.3 * arc, edge, ty + 0.3 * arc,
                         arc)
            if len(more) > 3 and more[0] == 'tie':
                fresh.append((None, None, sup, 'tie', more[1], more[2],
                              [(None, d) for _y, d in ties]))
            else:
                fresh.append((None, None, sup))
        for k in [k for k in _EXT_CARRY if k[0] == id(opens)]:
            # a held syllable's line carries to the next system too
            _EXT_CARRY.discard(k)
            _EXT_CARRY.add((id(fresh), k[1]))
        carry[key] = fresh


def _dot(pdf, x, y):
    r = 1.6
    pdf.bez([(x - r, y),
             ((x - r, y + 1.35 * r), (x + r, y + 1.35 * r), (x + r, y)),
             ((x + r, y - 1.35 * r), (x - r, y - 1.35 * r), (x - r, y))],
            fill=True)


def draw_measure_number(pdf, meas, x0, top, first_in_system=False):
    if meas.get('_score'):
        return      # the score boxes its numbers once, under the system
    # a part numbers the first bar of each line, as both books do: at
    # four bars a line the count never needs more, and a pushed chord
    # name hanging over a barline has nothing to land on
    if not first_in_system:
        return
    if meas['num'].isdigit() and meas['num'] not in ('0', '1') \
            and not meas['rehearsal']:
        pdf.text(x0 + 1, top + 0.9 * SP, meas['num'], size=6.5, font='HO')


def draw_artic(pdf, x, y, artic):
    if pdf.music:
        name = {'staccato': 'stacc', 'accent': 'accent',
                'strong-accent': 'marcato', 'tenuto': 'tenuto'}.get(artic)
        if name and pdf.glyph(x - pdf.gw(name, 4 * SP) / 2, y, name,
                              4 * SP):
            return
    if artic == 'staccato':
        pdf.text(x - 1, y, ".", size=12, font='HB')
    elif artic == 'accent':
        pdf.poly([(x - 1.3 * SP, y + 0.9 * SP), (x + 1.3 * SP, y + 0.35 * SP),
                  (x - 1.3 * SP, y - 0.2 * SP)], close=False, fill=False,
                 w=1.3)
    elif artic == 'strong-accent':
        pdf.poly([(x - 1.1 * SP, y), (x, y + 1.5 * SP),
                  (x + 1.1 * SP, y)], close=False, fill=False, w=1.5)
    elif artic == 'tenuto':
        pdf.line(x - 1.2 * SP, y + 0.4 * SP, x + 1.2 * SP, y + 0.4 * SP,
                 w=1.6)
    elif artic == 'doit-short':
        # the bend up off the note: a short hook, half a doit's rise
        pdf.bez([(x + SP, y), ((x + 1.8 * SP, y + 0.2 * SP),
                               (x + 2.2 * SP, y + 0.6 * SP),
                               (x + 2.5 * SP, y + 1.2 * SP))], w=1.4)
    elif artic in ('falloff', 'doit'):
        d = -1 if artic == 'falloff' else 1
        pdf.bez([(x + SP, y), ((x + 2.4 * SP, y + d * 0.4 * SP),
                               (x + 3.0 * SP, y + d * 1.2 * SP),
                               (x + 3.6 * SP, y + d * 2.4 * SP))], w=1.4)
    elif artic in ('scoop', 'plop'):
        d = 1 if artic == 'scoop' else -1
        pdf.bez([(x - 3.4 * SP, y - d * 2 * SP),
                 ((x - 2.8 * SP, y - d * 0.8 * SP),
                  (x - 2.2 * SP, y - d * 0.3 * SP),
                  (x - 1.4 * SP, y))], w=1.4)


MARK_GLYPH = {'staccato': 'stacc', 'staccatissimo': 'staccatissimo',
              'tenuto': 'tenuto', 'detached-legato': 'loure',
              'spiccato': 'spiccato', 'accent': 'accent',
              'strong-accent': 'marcato', 'up-bow': 'upBow',
              'down-bow': 'downBow', 'open-string': 'openMark',
              'stopped': 'stoppedMark', 'harmonic': 'harmonic',
              'breath-mark': 'breath', 'caesura': 'caesura',
              'mordent': 'mordent', 'inverted-mordent': 'shortTrill',
              'turn': 'turn', 'inverted-turn': 'turnInverted'}
MARK_WORD = {'staccatissimo': "'", 'detached-legato': '-.',
             'spiccato': "'", 'up-bow': 'V', 'down-bow': 'П',
             'open-string': 'o', 'stopped': '+', 'harmonic': 'o',
             'breath-mark': ',', 'caesura': '//', 'mordent': 'mord.',
             'inverted-mordent': 'mord.', 'turn': '~',
             'inverted-turn': '~'}


def draw_mark(pdf, x, y, mark):
    """One of the small signs a note carries, from the music font —
    the old four through draw_artic's hand-drawn net when the font is
    missing, the rest as a plain character."""
    name = MARK_GLYPH.get(mark)
    if pdf.music and name and pdf.glyph(
            x - pdf.gw(name, 4 * SP) / 2, y, name, 4 * SP):
        return
    if mark in ('staccato', 'accent', 'strong-accent', 'tenuto'):
        draw_artic(pdf, x, y, mark)
    else:
        pdf.text(x - 2, y, MARK_WORD.get(mark, ''), size=9, font='HB')


def draw_chord_symbol(pdf, x, y, sym, measure=False):
    """F7, Bbm7b5, C/E — every flat and sharp drawn as a real one,
    the root's and the bass's beside their letters and the
    alterations' (b9, #11, b13) in the smaller suffix, where they had
    printed as the letter b and a hash. `measure` draws nothing and
    returns the width it would take."""
    m = re.match(r'([A-G])([b#]?)([^/]*)(?:/([A-G])([b#]?))?$', sym)
    if not m:
        if not measure:
            pdf.text(x, y, sym, size=10.5, font='HB')
        return (0 if measure else x) + 0.58 * 10.5 * len(sym)
    size = 10.5
    small = size * 0.86

    def tw(s, sz):
        # the face's own widths; a guess only when it has none
        return pdf.tw(s, sz, 'HB') or 0.56 * sz * len(s)

    def acc(px, a, sz, lift):
        # a flat or sharp the height of the letters around it, set
        # snug: its own ink width, not a fixed slot (B♭ had read
        # "B ♭ 7")
        sc = 0.6 * sz / size
        w = pdf.gw('flat' if a == 'b' else 'sharp', 4 * SP * sc) or \
            4.0 * sz / size
        if not measure:
            draw_accidental(pdf, px + 0.6 * w + 0.2, y + lift,
                            -1 if a == 'b' else 1, scale=sc, spoken=True)
        return px + w + 0.6

    def suffix(px, rest):
        # alterations: a b or # just before a number is a flat or sharp
        for i, bit in enumerate(re.split(r'([b#](?=\d))', rest)):
            if not bit:
                continue
            if i % 2:
                px = acc(px, bit, small, 2.9)
            else:
                if not measure:
                    pdf.text(px, y, bit, size=small, font='HB')
                px += tw(bit, small) + 0.3
        return px

    def piece(px, letter, a, rest=''):
        if not measure:
            pdf.text(px, y, letter, size=size, font='HB')
        px += tw(letter, size) + 0.4
        if a:
            px = acc(px, a, size, 3.2)
        if rest:
            px = suffix(px + (0.2 if a else 0.6), rest)
        return px
    x0 = x
    px = piece(x, m.group(1), m.group(2), m.group(3) or '')
    if m.group(4):
        if not measure:
            pdf.text(px + 0.3, y, "/", size=size, font='HB')
        px = piece(px + 0.3 + tw("/", size) + 0.3, m.group(4),
                   m.group(5))
    return px - x0 if measure else px


def draw_arc(pdf, sx, sy, ex, ey, arc):
    """A tapered tie or slur: two curves closed and filled."""
    mx = (sx + ex) / 2
    pdf.bez([(sx, sy),
             ((mx, sy + arc), (mx, ey + arc), (ex, ey)),
             ((mx, ey + arc * 0.72), (mx, sy + arc * 0.72), (sx, sy))],
            fill=True, w=0.7)


def draw_tuplet_bracket(pdf, ti, xs, top):
    """The tuplet's bracket: a line over the group from the first head
    to the last, short hooks turned toward the notes, and the number in
    a gap at the middle. It goes on the stem side, clear of the staff,
    the stems and any beam."""
    if not ti['hi']:
        return
    half = ti['half']
    above = sum(ti['ups']) * 2 >= len(ti['ups'])
    xa, xb = min(xs) - half, max(xs) + half
    lift = (1.0 if ti['beamed'] else 0.0) * SP   # a sloped beam's rise
    if above:
        y = max(max(ti['hi']) + lift + 1.0 * SP, top + 1.2 * SP)
        hook = -0.7 * SP
    else:
        y = min(min(ti['lo']) - lift - 1.0 * SP, top - STAFF - 1.2 * SP)
        hook = 0.7 * SP
    label = str(ti['n'])
    size = 8
    tw = pdf.tw(label, size, 'HO')
    mid = (xa + xb) / 2
    gap = tw / 2 + 0.5 * SP
    if mid - gap > xa + 0.3 * SP:
        pdf.line(xa, y + hook, xa, y, w=0.7)
        pdf.line(xa, y, mid - gap, y, w=0.7)
        pdf.line(mid + gap, y, xb, y, w=0.7)
        pdf.line(xb, y, xb, y + hook, w=0.7)
    # the digit sits centred on the line's height
    pdf.text(mid, y - 0.3 * size, label, size=size, font='HO', center=True)
    if not above:
        return (xa, xb, min(y, y - 0.3 * size))


# where each beamed stem really ends, for the tuplet brackets drawn
# after the beams: a beam shared by two sixteenth-triplet halves runs
# past the second half's own stem tips (Subway Psalm bar 63)
_BEAM_TIPS = []


def flush_beam(pdf, group):
    if len(group) < 2:
        if group:
            x, tip, up, n = group[0]
            draw_flag(pdf, x, tip, up, n)
        return
    up = group[0][2]
    x1, x2 = group[0][0], group[-1][0]
    # the beam leans the way the line goes, gently
    rise = group[-1][1] - group[0][1]
    rise = max(-SP, min(SP, rise))
    slope = rise / max(x2 - x1, 1)

    def beam_y(x):
        return ref + slope * (x - x1)
    ref = (max if up else min)(g[1] - slope * (g[0] - x1) for g in group)
    levels = max(g[3] for g in group)
    d = 1 if up else -1
    for g in group:                       # stems reach the slanted beam
        pdf.line(g[0], g[1] - d * 2.5 * SP, g[0], beam_y(g[0]), w=1.1)
        _BEAM_TIPS.append((g[0], beam_y(g[0]), up))
    thick, step = 0.5 * SP, 0.75 * SP    # a quarter space between beams

    def slab(xa, xb, off):
        pdf.poly([(xa, beam_y(xa) + off), (xb, beam_y(xb) + off),
                  (xb, beam_y(xb) + off - thick * d),
                  (xa, beam_y(xa) + off - thick * d)], fill=True)
    for i in range(levels):
        off = -i * step * d
        if i == 0:
            slab(x1, x2, off)
            continue
        # runs of neighbours that both reach this level share a beam; a
        # lone one gets a hook pointing into the group (left on the
        # group's last note, the dotted-eighth-sixteenth shape)
        k = 0
        while k < len(group):
            if group[k][3] <= i:
                k += 1
                continue
            j = k
            while j + 1 < len(group) and group[j + 1][3] > i:
                j += 1
            if j > k:
                slab(group[k][0], group[j][0], off)
            else:
                gx = group[k][0]
                hook = 1.2 * SP
                if k == len(group) - 1:
                    slab(gx - hook, gx, off)
                else:
                    slab(gx, gx + hook, off)
            k = j + 1


def draw_barline(pdf, meas, x0, tops, width):
    xr = x0 + width
    top, bottom_y = tops[0], tops[-1] - STAFF
    spans = ([(t, t - STAFF) for t in tops] if meas.get('_choir')
             else [(top, bottom_y)])

    class _Bars:
        # each barline stroke, through every staff (or each alone)
        @staticmethod
        def line(x1, _y1, x2, _y2, w):
            for a, b in spans:
                pdf.line(x1, a, x2, b, w=w)
    right = meas.get('right') or {}
    style = right.get('style')
    bars = _Bars
    if style == 'light-heavy':
        bars.line(xr - 4, top, xr - 4, bottom_y, w=0.9)
        bars.line(xr - 1, top, xr - 1, bottom_y, w=2.6)
    elif style == 'light-light':
        bars.line(xr - 4, top, xr - 4, bottom_y, w=0.9)
        bars.line(xr - 1, top, xr - 1, bottom_y, w=0.9)
    else:
        bars.line(xr - 1, top, xr - 1, bottom_y, w=0.9)
    if right.get('repeat') == 'backward':
        for stop in tops:
            for dy in (1.5 * SP, 2.5 * SP):
                _dot(pdf, xr - 7.5, stop - dy)
    left = meas.get('left') or {}
    if left.get('repeat') == 'forward':
        rx = meas.get('_repx', x0)     # past any clef/key/time block
        bars.line(rx + 1, top, rx + 1, bottom_y, w=2.6)
        bars.line(rx + 4.5, top, rx + 4.5, bottom_y, w=0.9)
        for stop in tops:
            for dy in (1.5 * SP, 2.5 * SP):
                _dot(pdf, rx + 8, stop - dy)


def draw_ending(pdf, meas, x0, top, width):
    for num, etype, left in meas['ending']:
        yy = top + 3.2 * SP
        if etype == 'start':
            pdf.line(x0 + 2, yy, x0 + 2, yy - 1.6 * SP, w=1.0)
            pdf.line(x0 + 2, yy, x0 + width, yy, w=1.0)
            pdf.text(x0 + 6, yy - 1.4 * SP, str(num), size=8.5, font='HB')
        elif etype == 'stop':
            pdf.line(x0, yy, x0 + width - 1, yy, w=1.0)
            pdf.line(x0 + width - 1, yy, x0 + width - 1, yy - 1.6 * SP,
                     w=1.0)
        else:                              # discontinue: open on the right
            pdf.line(x0, yy, x0 + width - 1, yy, w=1.0)
