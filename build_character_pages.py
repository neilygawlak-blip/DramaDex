"""Build one self-contained practice page per character from the cleaned script.

Each page is a single HTML file a cast member can be sent individually. It
holds their whole part: every line they speak, with the cue that comes
before it. No server, no install, nothing leaves the file.

How a page runs, per the prototype spec (Aug 2026):
  - Hands-free. The mic listens continuously; the page only *judges* while
    it is the actor's turn, and the moment it hears the final word of their
    line it stops judging and moves on. Pause button instead of any
    push-to-talk. Untimed throughout.
  - The actor picks the run before starting: the whole play, one act, one
    of their scene-runs (contiguous stretches where their character is in
    the thick of it), or a folder they made themselves — the star on any
    line files it into a named folder, which is how the hard ones get
    collected.
  - Cues are read aloud by the browser's own voice. Cues that carry a
    sound effect (doorbell, telephone, crash, church bells) fire a small
    synthesized effect first — WebAudio tones, no audio files, nothing to
    license.
  - While a cue is read aloud, an emoji shows its tone, taken from the
    stage direction when the script gives one (angrily, laughing,
    nervously, hurriedly...). A plain line gets the neutral smile: when we
    don't really know, we don't pretend to.
  - Feedback is the word diff itself, plus one celebration: "Nailed it"
    at 90%+, otherwise no verdict at all (Chris's call, Aug 2026 --
    the unlit words already say what was missed, and actors know when
    they're not close). Type-to-answer is the fallback when the
    browser refuses the mic (file:// pages cannot use it; localhost can).

Usage:
    python build_character_pages.py private/see_how_they_run_raw.txt \
        private/cast_see_how_they_run.txt private/handouts
"""

import datetime
import hashlib
import json
import os
import re
import sys

ACT_RE = re.compile(r"^ACT (ONE|TWO|THREE)\b")
ACTS = {"ONE": "Act I", "TWO": "Act II", "THREE": "Act III"}
# A stretch this many speeches long without the character means their
# scene-run has ended and the next line of theirs starts a fresh one.
RUN_GAP = 15
# A run smaller than this is clutter in the menu, not a scene: it gets
# folded into the run before it.
RUN_MIN = 4

BACK_MATTER = ("FURNITURE PLOT", "PROPERTY PLOT", "EFFECTS PLOT", "COSTUMES")

# Printed page range of each act in the Samuel French edition. A speech's
# page is interpolated inside its act; the type is dense and even enough
# that this lands within a page of the real book.
ACT_PAGES = {"Act I": (5, 32), "Act II": (33, 61), "Act III": (62, 101)}

# Speakers who exist in the script (their lines still cue other people and
# get voiced in Full Scene) but are not roles anyone practises: no page.
NO_PAGE = {"CHOIRBOY"}

# Tone of a cue, read off its stage direction. Order matters: the first
# family with a hit wins, and no hit means the honest neutral smile.
MOODS = [
    ("\U0001F620", r"angr|furious|fierce|roar|rag[ei]|sharply|severely|"
                   r"acidly|wither|testily|snapp|indignan|sternly"),
    ("\U0001F631", r"scream|shriek|yell|horror|horrified|terrif|panic"),
    ("\U0001F606", r"laugh|giggl|chuckl|gaily|happily|merrily|brightly|"
                   r"delighted|joyful"),
    ("\U0001F622", r"\bsad|dolefully|miserabl|weep|sob|mournful|gloomil|"
                   r"tearful|wail"),
    ("\U0001F630", r"nervous|anxious|frighten|alarm|uneasi|desperat|"
                   r"flustered|tremulous|wretchedly|frantic"),
    ("\U0001F3C3", r"hurried|quickly|rushing|rapid|briskly"),
    ("\U0001F632", r"surpris|startl|amaz|astonish|aghast|stunned|gasp"),
    ("\U0001F915", r"dazed|bewilder|blankly|vaguely|baffled|confus|"
                   r"mystified|helpless"),
    ("\U0001F910", r"quietly|murmur|whisper|low voice|undertone"),
    ("\U0001F97A", r"implor|plead|beg of|appeal"),
]
MOODS = [(e, re.compile(rx, re.I)) for e, rx in MOODS]
NEUTRAL = "\U0001F642"


# ---------------------------------------------------------------------
# Per-play configuration. The constants above are See How They Run's
# (kept as module globals so french_scenes/make_voice imports keep
# working); INTERMISSION gets its own set here. A new play = a new
# entry, per NEW_PLAY.md Phase 6.
# ---------------------------------------------------------------------

INT_AVATARS = {
    "LILI":     "\U0001F484\U0001F4FA",  # soap star: lipstick and TV
    "COLLETTE": "\U0001F3AD\U0001F451",  # stage royalty
    "HALEY":    "\U0001F575️\U0001F4DD",  # detective with the notepad
    "ARNOLD":   "\U0001F4CB\U0001F527",  # clipboard and the multi-tool
    "LENORE":   "⭐\U0001F3B5",           # ingenue off to her musical
    "KRISTIN":  "\U0001F378\U0001F3B2",  # the waitress, Uncle Gino's dice
    "BRANDON":  "\U0001F943\U0001F339",  # leading man, flask and charm
    "VOICE":    "\U0001F4E2",            # the cop outside the door
    "FULL READ THROUGH": "\U0001F3A7\U0001F4D6",
}

INT_VOICES = {
    "LILI":     {"g": "f", "style": "casual", "mult": 1.0},
    "COLLETTE": {"g": "f", "style": "proper", "mult": 1.0},
    "HALEY":    {"g": "m", "style": "casual", "mult": 1.0},
    "ARNOLD":   {"g": "m", "style": "casual", "mult": 1.15},
    "LENORE":   {"g": "f", "style": "casual", "mult": 1.1},
    "KRISTIN":  {"g": "f", "style": "casual", "mult": 1.15},
    "BRANDON":  {"g": "m", "style": "proper", "mult": 0.95},
    "VOICE":    {"g": "m", "style": "casual", "mult": 1.0},
}

# Case-strict where dialogue could otherwise ring the effect (the
# church-bells lesson): the typescript shouts real cues in caps.
INT_SFX = [
    ("bump", re.compile(r"KNOCK AT (THE )?DOOR")),
    ("phone", re.compile(r"[Pp]hone rings|phone buzzes")),
]

# The ~10k most common English words (public-domain frequency data,
# english10k.txt). A spoken word NOT on this list — Tovarisch, ingénue,
# Colville — is one the recognizer will probably mangle, so it earns a
# small, bounded fuzzy allowance in the comparator. Only those words;
# ordinary English stays exactly as strict as it is.
_common = None


def common_words():
    global _common
    if _common is None:
        _common = {w.strip() for w in
                   open("english10k.txt", encoding="utf-8") if w.strip()}
    return _common


def loose_words(speeches):
    import unicodedata
    common = common_words()
    out = set()
    for s in speeches:
        if not s["say"]:
            continue
        t = unicodedata.normalize("NFD", s["say"])
        t = t.encode("ascii", "ignore").decode().lower()
        for w in re.findall(r"[a-z]+", t):
            if len(w) >= 4 and w not in common:
                out.add(w)
    return sorted(out)


def line_id(speaker, say):
    """Stable id for a spoken line: changes only when the words change.
    Keys the pre-rendered real-voice clips (voices/<CHAR>/<id>.mp3), so a
    text edit invalidates exactly that one clip and nothing else."""
    h = hashlib.sha1(("%s|%s" % (speaker, say)).encode("utf-8"))
    return h.hexdigest()[:10]


def mood_of(text):
    """The tone emoji for a speech, from its parenthetical directions."""
    directions = " ".join(re.findall(r"\(([^)]*)\)", text))
    for emoji, rx in MOODS:
        if rx.search(directions):
            return emoji
    return NEUTRAL


# Farce runs fast. The reader's base rate is brisk, a cue marked hurried
# goes faster still, and only an explicitly slow direction gets to dawdle.
PACE_FAST = re.compile(r"hurried|quickly|rapid|briskly|rushing|excited|"
                       r"wildly|frantic|shout|scream|yell", re.I)
PACE_SLOW = re.compile(r"slowly|ponderous|heavily|drawl|dazed|vaguely|"
                       r"murmur|sleepy|solemn", re.I)


def pace_of(text):
    directions = " ".join(re.findall(r"\(([^)]*)\)", text))
    if PACE_FAST.search(directions):
        return 1.6
    if PACE_SLOW.search(directions):
        return 1.0
    return 1.3


# Emoji-art badges: each character in the costume the audience mostly sees
# them in, per the printed costume plot. Two emoji, distinguishable at a
# glance, nothing to render or license.
AVATARS = {
    "IDA":          "\U0001F9F9\U0001F375",   # broom and the tea she carries
    "MISS SKILLON": "\U0001F452\U0001F6B2",   # felt hat, the famous bicycle
    "PENELOPE":     "\U0001F3AD\U0001F456",   # actress in the scandalous slacks
    "LIONEL":       "✝\U0001FA73",       # the vicar, reduced to his shorts
    # Military medal, not the helmet: U+1FA96 is a 2020 emoji Windows 10
    # never received, and Clive rendered as a tofu square on it. The
    # masks over the dog collar: his badge tells who he IS (soldier,
    # actor), not the vicar he spends the play disguised as.
    "CLIVE":        "\U0001F396️\U0001F3AD",  # the soldier-actor
    "BISHOP":       "✝\U0001F458",       # bishop in pyjamas and robe
    "HUMPHREY":     "✝\U0001F9E3",       # the mild one with the muffler
    # Hammer and sickle renders everywhere, including desktop Windows
    # (flag emoji do not: they fall back to letters there).
    "MAN":          "☭\U0001F52B",   # the Communist, his revolver
    "SERGEANT":     "\U0001F46E\U0001F4D3",   # copper with his notebook
    "CHOIRBOY":     "\U0001F466\U0001F3B6",   # Willie, heard singing off
    # Not a person: the eleventh "cast member" is the whole play,
    # performed start to finish for listening along.
    "FULL READ THROUGH": "\U0001F3A7\U0001F4D6",
}

# Who sounds like what, per Chris's casting. "proper" prefers a British
# voice when the machine has one, "casual" an American; "faster" bumps the
# rate on top of the farce pace. The browser picks the nearest voice it
# actually has, so this degrades gracefully on any machine.
VOICE_PROFILES = {
    "IDA":          {"g": "f", "style": "casual", "mult": 1.15},
    "MISS SKILLON": {"g": "f", "style": "casual", "mult": 1.0},
    "PENELOPE":     {"g": "f", "style": "casual", "mult": 1.15},
    "LIONEL":       {"g": "m", "style": "proper", "mult": 1.0},
    "CLIVE":        {"g": "m", "style": "casual", "mult": 1.0},
    "BISHOP":       {"g": "m", "style": "proper", "mult": 1.0},
    "HUMPHREY":     {"g": "m", "style": "proper", "mult": 1.0},
    "MAN":          {"g": "m", "style": "casual", "mult": 1.0},
    "SERGEANT":     {"g": "m", "style": "casual", "mult": 1.0},
    "CHOIRBOY":     {"g": "m", "style": "casual", "mult": 1.0},
}

# A "(together, with X)" direction marks simultaneous dialogue: the fix
# pipeline splits the joint speech into one per speaker, adjacent in the
# text. Adjacent marked speeches form one group; they are spoken at the
# same moment, not in sequence.
TOGETHER_RE = re.compile(r"\(together\b", re.I)


def tag_together(speeches):
    gid, i = 0, 0
    while i < len(speeches):
        j = i
        while (speeches[j]["speaker"] and TOGETHER_RE.search(speeches[j]["text"])
               and j + 1 < len(speeches) and speeches[j + 1]["speaker"]
               and TOGETHER_RE.search(speeches[j + 1]["text"])):
            j += 1
        if j > i:
            gid += 1
            for k in range(i, j + 1):
                speeches[k]["gid"] = gid
        i = j + 1


SFX_RE = [
    ("doorbell", re.compile(r"DOORBELL|DOOR-BELL|front door bell", re.I)),
    ("phone", re.compile(r"TELEPHONE rings|'phone rings|PHONE-BELL", re.I)),
    ("crash", re.compile(r"CRASH", re.I)),
    # Case-sensitive on purpose: the printed cue is "church BELLS" in a
    # direction. Penelope ASKS about the bells in lowercase dialogue
    # ("Did you hear the church bells?"), and that must not ring them.
    ("church", re.compile(r"church BELLS|BELLS tops|clanging of church")),
    ("slam", re.compile(r"slams the door|door[- ]slam", re.I)),
    ("bump", re.compile(r"bumping noise|bumps in|loud HAMMERING|KNOCK from",
                        re.I)),
    ("bell", re.compile(r"\bBELL rings\b|rings servant bell", re.I)),
    ("scream", re.compile(r"scream|shriek", re.I)),
    ("voices", re.compile(r"murmur of voices|VOICES off", re.I)),
    ("gasp", re.compile(r"little gasp|with a loud cry", re.I)),
    ("sing", re.compile(r"sings the first two lines|singing ex?ercises", re.I)),
]


# Communicating Doors (Ayckbourn, Samuel French). Two emoji each, picked to
# render on desktop Windows; swap them when Chris casts the look.
CD_AVATARS = {
    "POOPAY":  "👢⛓️",     # the dominatrix: boots and chains
    "RUELLA":  "👓📰",       # the second wife, reading glasses and the paper
    "REECE":   "👴📜",       # the old man and his confession
    "JESSICA": "💍🌴",       # the bride, back from the honeymoon
    "JULIAN":  "🕴️💊", # the suit with the pills
    "HAROLD":  "🔑🕵️", # house detective with the pass key
    "WOMAN":   "👒🖤",       # the veiled figure in black
    "FULL READ THROUGH": "🎧📖",
}

# Defaults until Chris casts the voices: Poopay is London and quick, the
# Welleses and Julian are proper, Harold is plain, the Woman slow.
CD_VOICES = {
    "POOPAY":  {"g": "f", "style": "casual", "mult": 1.1},
    "RUELLA":  {"g": "f", "style": "proper", "mult": 1.0},
    "REECE":   {"g": "m", "style": "proper", "mult": 0.9},
    "JESSICA": {"g": "f", "style": "proper", "mult": 1.05},
    "JULIAN":  {"g": "m", "style": "proper", "mult": 1.0},
    "HAROLD":  {"g": "m", "style": "casual", "mult": 1.0},
    "WOMAN":   {"g": "f", "style": "proper", "mult": 0.9},
}

# Cues as the directions print them. "scream" is kept to the three printed
# screams so dialogue about screaming never fires it; the gunfire outside the
# window plays as the bump.
CD_SFX = [
    ("doorbell", re.compile(r"[Dd]oorbell (chimes|rings)")),
    ("phone", re.compile(r"phone starts ringing")),
    ("bump", re.compile(r"knock on the (front )?door|sound of automatic gun fire")),
    ("slam", re.compile(r"slams the door")),
    ("scream", re.compile(r"POOPAY starts screaming|gives a stifled scream|Both women scream")),
]


# The 39 Steps (Patrick Barlow, Samuel French). The book is written for four
# actors, and the two Clowns between them speak under twenty-six names, so the
# practice pages are one per ACTOR (private/the_39_steps/tracks_the_39_steps.txt)
# and these tables are one per printed name: a cue is voiced and badged as the
# character who says it.
S39_AVATARS = {
    "HANNAY":     "\U0001F3C3\U0001F5FA\ufe0f",   # on the run, with the enormous map
    "ANNABELLA":  "\U0001F52B\U0001F5A4",          # the spy in black, the gun in her handbag
    "PAMELA":     "\U0001F453\u26d3\ufe0f",       # her glasses, and the handcuffs
    "MARGARET":   "\U0001F41F\U0001F56F\ufe0f",   # the herring supper in the crofter's cottage
    "COMPERE":    "\U0001F3A4\U0001F3A9",          # music hall, evening dress
    "MR MEMORY":  "\U0001F9E0\U0001F3AD",          # fifty new facts a day
    "MILKMAN":    "\U0001F95B\U0001F9E2",          # his cap and coat
    "MRS HIGGINS": "\U0001F9F9\U0001F631",         # the charlady and her scream
    "SALESMAN 1": "\U0001F4BC1\ufe0f\u20e3",      # the samples case
    "SALESMAN 2": "\U0001F4BC2\ufe0f\u20e3",
    "PAPERBOY":   "\U0001F4F0\U0001F9E2",          # evening paper, flat cap
    "POLICEMAN":  "\U0001F46E\U0001F682",          # the constable on the platform
    "PORTER":     "\U0001F682\U0001F4E3",          # all aboard
    "POLICEMAN 1": "\U0001F46E1\ufe0f\u20e3",
    "POLICEMAN 2": "\U0001F46E2\ufe0f\u20e3",
    "RADIO ANNOUNCER": "\U0001F4FB\U0001F399\ufe0f",
    "CROFTER":    "\U0001F404\U0001F3DA\ufe0f",   # the coos and the miserable cottage
    "PILOT 1":    "\u2708\ufe0f1\ufe0f\u20e3",
    "PILOT 2":    "\u2708\ufe0f2\ufe0f\u20e3",
    "MRS JORDAN": "\U0001F452\U0001F378",          # tweeds and the cocktail party
    "VOICE":      "\U0001F5E3\ufe0f",              # the Professor, before he is seen
    "PROFESSOR":  "\U0001F6AC\U0001F393",          # the black cigarette holder
    "SHERIFF":    "\u2b50\U0001F36A",              # the sheriff and his biscuits
    "INSPECTOR":  "\U0001F6A8\U0001F46E",          # the chief inspector with the handcuffs
    "DUNWOODY":   "\U0001F4E3\U0001F474",          # master of ceremonies
    "MCQUARRIE":  "\U0001F474\U0001F4DC",          # the inaudible chairman
    "HEAVY 1":    "\U0001F574\ufe0f1\ufe0f\u20e3",   # trilby and trench-coat
    "HEAVY 2":    "\U0001F574\ufe0f2\ufe0f\u20e3",
    "MRS MCGARRIGLE": "\U0001F3E8\U0001F475",      # the hotel, a warm welcome
    "MR MCGARRIGLE":  "\U0001F3E8\U0001F474",
    "ANNOUNCER":  "\U0001F3AD\U0001F4E2",          # this is the London Palladium
    "ALBRIGHT":   "\U0001F575\ufe0f\U0001F6A8",   # New Scotland Yard
    # the actors' pages
    "ANNABELLA PAMELA MARGARET": "\U0001F3AD\U0001F457",
    "CLOWN 1":    "\U0001F3AD1\ufe0f\u20e3",
    "CLOWN 2":    "\U0001F3AD2\ufe0f\u20e3",
    "FULL READ THROUGH": "\U0001F3A7\U0001F4D6",
}

# Everyone is British or Scottish ("proper" asks for a British voice); the
# quick-change turns go a little faster. Defaults until Chris casts the voices.
_S39_M = {"g": "m", "style": "proper", "mult": 1.0}
S39_VOICES = {
    "HANNAY":     dict(_S39_M),
    "ANNABELLA":  {"g": "f", "style": "proper", "mult": 0.95},
    "PAMELA":     {"g": "f", "style": "proper", "mult": 1.05},
    "MARGARET":   {"g": "f", "style": "proper", "mult": 0.95},
    "COMPERE":    dict(_S39_M, mult=1.1),
    "MR MEMORY":  dict(_S39_M, mult=1.1),
    "MILKMAN":    dict(_S39_M, mult=1.1),
    "MRS HIGGINS": {"g": "f", "style": "proper", "mult": 1.1},
    "SALESMAN 1": dict(_S39_M, mult=1.15),
    "SALESMAN 2": dict(_S39_M, mult=1.15),
    "PAPERBOY":   dict(_S39_M, mult=1.2),
    "POLICEMAN":  dict(_S39_M, mult=1.1),
    "PORTER":     dict(_S39_M, mult=1.2),
    "POLICEMAN 1": dict(_S39_M, mult=1.1),
    "POLICEMAN 2": dict(_S39_M, mult=1.1),
    "RADIO ANNOUNCER": dict(_S39_M),
    "CROFTER":    dict(_S39_M, mult=0.9),
    "PILOT 1":    dict(_S39_M, mult=1.2),
    "PILOT 2":    dict(_S39_M, mult=1.2),
    "MRS JORDAN": {"g": "f", "style": "proper", "mult": 0.95},
    "VOICE":      dict(_S39_M, mult=0.95),
    "PROFESSOR":  dict(_S39_M, mult=0.95),
    "SHERIFF":    dict(_S39_M, mult=1.05),
    "INSPECTOR":  dict(_S39_M, mult=1.1),
    "DUNWOODY":   dict(_S39_M, mult=1.05),
    "MCQUARRIE":  dict(_S39_M, mult=0.9),
    "HEAVY 1":    dict(_S39_M, mult=1.1),
    "HEAVY 2":    dict(_S39_M, mult=1.1),
    "MRS MCGARRIGLE": {"g": "f", "style": "proper", "mult": 1.1},
    "MR MCGARRIGLE":  dict(_S39_M),
    "ANNOUNCER":  dict(_S39_M),
    "ALBRIGHT":   dict(_S39_M),
    "ANNABELLA PAMELA MARGARET": {"g": "f", "style": "proper", "mult": 1.0},
    "CLOWN 1":    dict(_S39_M),
    "CLOWN 2":    dict(_S39_M),
}

# Cues as the directions print them, case kept so talk about a telephone or a
# shot never fires one. Gunfire plays as the bump, as it does in Doors.
S39_SFX = [
    ("phone", re.compile(r"Telephone rings|The phone rings")),
    ("doorbell", re.compile(r"Avon chimes")),
    ("bump", re.compile(r"Knock knock|Shoots into the air|He fires directly|"
                        r"Shoots MEMORY|A shot rings out|machine gun fire")),
    ("crash", re.compile(r"deafening crash|Plane explodes")),
    ("slam", re.compile(r"slams it behind him")),
    ("scream", re.compile(r"PAMELA screams")),
]
# The book's own headings between the acts' speeches. Without this a heading
# reads as the tail of the speech before it and is stitched onto it.
S39_HEADING = re.compile(r"(Overture|Scene [A-Z][a-z]+([ -][A-Z][a-z]+)?\s*[:.]|"
                         r"End of Act|The End)")


# What the recognizer WRITES when a script word is said right. A name is
# not wording: the phone hears "Harold Palmer" as "Harold bomber" (Chris,
# iPhone, 2026-11-10), and no spelling or sound rule joins those two. One
# row per script word, lower case, each mishearing he has actually seen.
# Add to it as he reports them; never guess one in.
# The sound a landed line makes, beside the green check (Chris asked
# 2026-11-11). One short mp3 from sounds/, written into every line page so
# it plays with no second request and from a file:// handout too. The other
# three in sounds/ are the alternates: change the name here and rebuild.
CHIME = "chime_lift.mp3"
# The beat between lines in My Lines Only (Chris, 2026-11-19: a short sound
# in place of the speaker's name said aloud). The marimba tap: soft, warm,
# and nothing like the chime, so the two are never mistaken for each other.
BEAT = "chime_wood.mp3"


def chime_b64(name=None):
    import base64
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sounds", name or CHIME)
    with open(path, "rb") as fh:
        return base64.b64encode(fh.read()).decode()


# Test links (Chris, 2026-11-12: "when you need a test please present me a
# link with the sandbox setup"). tests.json names each test; the page it
# belongs to carries it, and <page>.html#test=<name> opens that page with
# the test's lines, mode and steps already set. See tests.json.
SITE = "https://dramadex.pages.dev/"


def load_tests():
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tests.json")
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as fh:
        tests = json.load(fh)
    tests.pop("_about", None)
    for name, t in tests.items():
        # The name rides in the address beside the other knobs and in the
        # log's id (40 characters, set by the worker).
        if not re.fullmatch(r"[a-z0-9]{1,12}", name):
            sys.exit("tests.json: %r must be 1-12 lowercase letters or digits" % name)
        for word in ("miclog", "iosmic", "nohold"):
            if word in name:
                sys.exit("tests.json: %r holds the knob %r" % (name, word))
        for key in ("page", "title", "device", "mode", "lines", "steps"):
            if key not in t:
                sys.exit("tests.json: %r has no %r" % (name, key))
    return tests


TESTS = load_tests()
TESTS_SEEN = set()


def tests_for(stem, lines):
    have = {l["i"] for l in lines}
    out = {}
    for name, t in TESTS.items():
        if t["page"] != stem:
            continue
        missing = [i for i in t["lines"] if i not in have]
        if missing:
            sys.exit("tests.json: %r names lines %s that %s does not have"
                     % (name, missing, stem))
        TESTS_SEEN.add(name)
        out[name] = {k: t[k] for k in ("title", "device", "mode", "lines", "steps")}
        print("  test link: %s%s.html#test=%s%s"
              % (SITE, stem, name, t.get("knobs", "")))
    return out


HEARD_AS = {
    "palmer": ["bomber"],
    "mrs": ["miss", "missus"],
    # "Head porter's" said together comes back as the one word
    # "headquarters" (Chris, 2026-11-12, Harold line 8; the rig showed it
    # three times in three). Both halves take it.
    "head": ["headquarters", "headquarter"],
    "porters": ["headquarters", "headquarter"],
    "porter": ["headquarter", "headquarters"],
    # The sweep (2026-11-14: every line through Chrome's recognizer with two
    # computer voices) found the recognizer always respells these.
    "ms": ["miss", "miz"],
    "ok": ["okay"],
    "okay": ["ok"],
    "sgt": ["sergeant"],
    "mum": ["mom"],
    "mummy": ["mommy"],
    "ii": ["to"],          # "two"/"too"/"2" all fold to "to"
}

PLAYS = {
    "shtr": {
        "title": "See How They Run", "author": "Philip King",
        "raw": "private/see_how_they_run_fixed.txt",
        "cast": "private/cast_see_how_they_run.txt",
        "prefix": "", "home": "see_how_they_run.html",
        "acts": 3, "act_pages": ACT_PAGES, "back_matter": BACK_MATTER,
        "no_page": NO_PAGE, "avatars": AVATARS,
        "voices": VOICE_PROFILES, "sfx": SFX_RE,
    },
    "intermission": {
        "title": "INTERMISSION", "author": "Gale Baker",
        "raw": "private/intermission_raw.txt",
        "cast": "private/cast_intermission.txt",
        "prefix": "INT_", "home": "intermission.html",
        "acts": 2,
        "act_pages": {"Act I": (3, 27), "Act II": (28, 51)},
        "back_matter": (), "no_page": {"VOICE"},
        "avatars": INT_AVATARS, "voices": INT_VOICES, "sfx": INT_SFX,
    },
    "doors": {
        "title": "Communicating Doors", "author": "Alan Ayckbourn",
        "raw": "private/communicating_doors/communicating_doors_fixed.txt",
        "cast": "private/communicating_doors/cast_communicating_doors.txt",
        "prefix": "CD_", "home": "communicating_doors.html",
        "acts": 2,
        # Shown small beside the play's name on its button and its page
        # titles (Chris, 2026-11-16): the production moved every year
        # thirty-two on (2026 is the book's 1994),
        # private/communicating_doors/production_changes.tsv.
        "note": "Present Year 2026",
        # Printed pages: Act One opens on p.7 and ends on p.62, Act Two
        # runs p.63 to the END OF PLAY on p.112.
        "act_pages": {"Act I": (7, 62), "Act II": (63, 112)},
        "back_matter": ("END OF PLAY",), "no_page": set(),
        "avatars": CD_AVATARS, "voices": CD_VOICES, "sfx": CD_SFX,
    },
    "steps": {
        "title": "The 39 Steps",
        "author": "Patrick Barlow, from the novel by John Buchan",
        "raw": "private/the_39_steps/the_39_steps_fixed.txt",
        "cast": "private/the_39_steps/cast_the_39_steps.txt",
        "prefix": "S39_", "home": "the_39_steps.html",
        "acts": 2,
        # Printed pages (the PDF's page N is printed page N): Act One runs
        # p.9 to p.59, Act Two p.61 to The End on p.105.
        "act_pages": {"Act I": (9, 59), "Act II": (61, 105)},
        "back_matter": (), "no_page": set(),
        "heading": S39_HEADING,
        # One page per actor, not per printed name: who plays whom.
        "tracks": "private/the_39_steps/tracks_the_39_steps.txt",
        # The printed page of every paragraph (assemble.py writes it).
        "pages": "private/the_39_steps/the_39_steps_raw_pages.txt",
        "avatars": S39_AVATARS, "voices": S39_VOICES, "sfx": S39_SFX,
    },
}


def load_tracks(cfg, cast):
    """The play's practice pages as [(page name, [printed names])].

    Most plays have one page per printed name. A play with a "tracks" file
    (PAGE NAME = NAME, NAME, ...) has one page per ACTOR instead: The 39
    Steps' Clowns speak under a dozen names each, sometimes three in a
    minute, and their lines only make sense in the order one man says them.
    """
    if not cfg.get("tracks"):
        return [(n, [n]) for n in cast if n not in cfg["no_page"]]
    pages, seen = [], {}
    for k, line in enumerate(open(cfg["tracks"], encoding="utf-8-sig"), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            sys.exit("%s line %d: expected PAGE NAME = NAME, NAME" % (cfg["tracks"], k))
        page, names = line.split("=", 1)
        names = [x.strip() for x in names.split(",") if x.strip()]
        for x in names:
            if x not in cast:
                sys.exit("%s line %d: %r is not in the cast list" % (cfg["tracks"], k, x))
            if x in seen:
                sys.exit("%s line %d: %r is already on the page %r"
                         % (cfg["tracks"], k, x, seen[x]))
            seen[x] = page.strip()
        pages.append((page.strip(), names))
    return pages


def year_tag(cfg):
    """The play's small note for a page title, e.g. (Present Year 2026)."""
    if not cfg.get("note"):
        return ""
    return (' <small style="font-size:.72em;font-weight:normal;opacity:.8">'
            '(%s)</small>' % cfg["note"])


def spoken(text, speaker):
    """What the actor actually says: no name, no stage directions."""
    t = text
    if t.upper().startswith(speaker.upper()):
        t = t[len(speaker):]
    t = re.sub(r"\([^)]*\)", " ", t)
    # "CLIVE and HUMPHREY (together)." lines: the second name is part of
    # the heading, not something anyone says aloud.
    t = re.sub(r"^\s*and\s+[A-Z][A-Z ]+?\s*[.:]", "", t)
    t = t.lstrip(" .:")
    return re.sub(r"\s+", " ", t).strip()


def parse(rawfile, cast, cfg=None):
    cfg = cfg or PLAYS["shtr"]
    speech_re = re.compile(
        r"^(%s)\b" % "|".join(re.escape(c) for c in
                              sorted(cast, key=len, reverse=True)))
    text = open(rawfile, encoding="utf-8").read()
    act, speeches = "Front matter", []
    paras = [q.strip() for q in text.split("\n\n") if q.strip()]
    for k, p in enumerate(paras):
        m = ACT_RE.match(p)
        if m:
            act = ACTS[m.group(1)]
            continue
        # The Act One heading rode inside a front-matter paragraph, so the
        # first spoken line is what actually opens the act.
        if act == "Front matter" and speech_re.match(p):
            act = "Act I"
        if any(p.startswith(b) for b in cfg["back_matter"]):
            break
        if cfg.get("heading") and cfg["heading"].match(p):
            speeches.append({"act": act, "speaker": None, "text": p,
                             "say": "", "sfx": None, "k": k})
            continue
        m = speech_re.match(p)
        sfx = next((n for n, rx in cfg["sfx"] if rx.search(p)), None)
        # A paragraph with no name that is not a direction or a heading is
        # a splinter of the speech before it: OCR broke the paragraph, and
        # unstitched it would simply vanish from every page.
        if (not m and speeches and speeches[-1]["speaker"]
                and not p.startswith("(")
                and not re.match(r"(SCENE|TIME|CURTAIN|QUICK CURTAIN|"
                                 r"THE CURTAIN|WARN)\b", p)
                and any(c.islower() for c in p)):
            prev = speeches[-1]
            prev["text"] += " " + p
            # Recompute the say from the JOINED text: a direction split
            # across the seam has unbalanced halves, and stripping the
            # fragments separately leaked both halves into the spoken line.
            prev["say"] = spoken(prev["text"], prev["speaker"])
            prev["sfx"] = prev["sfx"] or sfx
            continue
        speeches.append({
            "act": act,
            "speaker": m.group(1) if m else None,
            "text": p,
            "say": spoken(p, m.group(1)) if m else "",
            "sfx": sfx,
            "k": k,
        })
    number_pages(speeches, cfg["act_pages"])
    # A play whose every paragraph has its printed page on file (The 39
    # Steps, taken from a PDF) uses the real page. The guess above is kept
    # if the file and the text ever stop agreeing on how many paragraphs
    # there are, which a fix that adds or removes a paragraph will do.
    if cfg.get("pages") and os.path.exists(cfg["pages"]):
        real = [int(l.split("page ")[1])
                for l in open(cfg["pages"], encoding="utf-8") if "page " in l]
        if len(real) == len(paras):
            for s in speeches:
                s["page"] = real[s["k"]]
        else:
            print("  %s: %d pages for %d paragraphs, pages estimated instead"
                  % (cfg["pages"], len(real), len(paras)))
    tag_together(speeches)
    return speeches


def number_pages(speeches, act_pages):
    """Give every speech its printed page, interpolated within its act."""
    by_act = {}
    for i, s in enumerate(speeches):
        by_act.setdefault(s["act"], []).append(i)
    for act, idxs in by_act.items():
        lo, hi = act_pages.get(act, (0, 0))
        for j, i in enumerate(idxs):
            speeches[i]["page"] = (lo + j * (hi - lo + 1) // len(idxs)
                                   if lo else 0)


def runs_for(speeches, name):
    """The character's scene-runs: [{label, lines:[indexes]}].

    A run never crosses an act boundary, and small runs are folded into
    their neighbour only within the same act. Before that rule, the MAN's
    two-line Act II entrance was welded onto his first Act III scene and
    the lot was labelled Act II, which read as fifteen Act II lines he
    does not have.
    """
    mine = {name} if isinstance(name, str) else set(name)
    runs, current, last_i = [], [], None
    for i, s in enumerate(speeches):
        if s["speaker"] not in mine or not s["say"]:
            continue
        if current and (i - last_i > RUN_GAP
                        or s["act"] != speeches[current[0]]["act"]):
            runs.append(current)
            current = []
        current.append(i)
        last_i = i
    if current:
        runs.append(current)
    merged = []
    for r in runs:
        same_act = (merged and
                    speeches[merged[-1][0]]["act"] == speeches[r[0]]["act"])
        if same_act and (len(r) < RUN_MIN or len(merged[-1]) < RUN_MIN):
            merged[-1].extend(r)
        else:
            merged.append(r)
    labelled, counts = [], {}
    for r in merged:
        act = speeches[r[0]]["act"]
        counts[act] = counts.get(act, 0) + 1
        labelled.append({"label": "%s — run %d" % (act, counts[act]),
                         "lines": r})
    return labelled


def cue_for(speeches, i):
    """The line before theirs: who says it and its tail end. A together
    partner is not a cue: both react to whatever preceded the group."""
    for j in range(i - 1, -1, -1):
        s = speeches[j]
        if (speeches[i].get("gid")
                and s.get("gid") == speeches[i]["gid"]):
            continue
        if s["speaker"] and s["say"]:
            tail = s["say"]
            if len(tail) > 160:
                tail = "\u2026 " + tail[-160:]
            # The clip id keys the FULL line: the recorded voice plays the
            # whole cue even where the display shows only the tail.
            return {"speaker": s["speaker"], "say": tail,
                    "l": line_id(s["speaker"], s["say"]),
                    "sfx": speeches[i - 1]["sfx"] or s["sfx"],
                    "mood": mood_of(s["text"]),
                    "pace": pace_of(s["text"])}
        if s["sfx"]:
            return {"speaker": "", "say": "", "sfx": s["sfx"],
                    "mood": NEUTRAL}
    return {"speaker": "", "say": "(top of the play)", "sfx": None,
            "mood": NEUTRAL}


TEMPLATE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__NAME__ — __PLAY__</title>
<style>
 body{font-family:"Segoe UI Variable Display","Segoe UI",system-ui,"Helvetica Neue",Arial,sans-serif;
      font-weight:500;letter-spacing:.012em;max-width:640px;margin:2rem auto;
      padding:0 1rem;background:#0a0f1e;color:#e8e6df;line-height:1.55}
 h1{font-size:1.45rem;font-weight:800;letter-spacing:.03em;margin-bottom:.2rem;color:#ffd75e}
 .muted{color:#7d87a3;font-size:.9rem;font-weight:400}
 select{max-width:100%}
 select,button{font-size:1rem;padding:.45rem .8rem;margin:.2rem .3rem .2rem 0;
      border:1px solid #2b3a5e;border-radius:8px;background:#111a30;color:#e8e6df;cursor:pointer}
 button.primary{background:#0d1526;color:#ffd75e;border:1px solid #ffd75e;
      text-shadow:0 0 6px #ffb347,0 0 14px #ff9d1c;
      box-shadow:0 0 8px rgba(255,183,71,.45),inset 0 0 8px rgba(255,183,71,.15);
      animation:hum 2.6s ease-in-out infinite}
 @keyframes hum{50%{box-shadow:0 0 16px rgba(255,183,71,.75),inset 0 0 10px rgba(255,183,71,.25)}}
 #stage{margin-top:1.4rem;min-height:10rem}
 .cue{color:#9aa4c0;font-style:italic;margin-bottom:1rem}
 .mine{font-size:1.18rem;font-weight:600;color:#f2f0e9}
 .cuename{font-style:normal;font-weight:700;font-variant:small-caps;
      letter-spacing:.04em;color:#dfe6f7;display:inline-block;
      padding:.06rem .55rem;border:1px solid #3a4a75;border-radius:999px;
      background:#131d38;box-shadow:0 2px 8px rgba(0,0,0,.55),
      0 0 6px rgba(255,183,71,.12)}
 #verdict{font-size:2.2rem;margin:.5rem 0}
 #report{margin:.8rem 0 .3rem;text-align:left}
 .rstats{display:flex;flex-wrap:wrap;gap:.5rem;margin:.2rem 0 .6rem}
 .rstat{flex:1 1 5.4rem;border:1px solid #2b3a5e;border-radius:10px;background:#111a30;
      padding:.4rem .35rem;text-align:center;line-height:1.25}
 .rstat b{display:block;font-size:1.2rem;color:#ffd75e;font-weight:700}
 .rstat span{font-size:.76rem;color:#9aa4c0}
 .rstat em{display:block;font-style:normal;font-size:.66rem;color:#7d87a3}
 .rrib{display:block;font-style:normal;font-size:.6rem;letter-spacing:.09em;text-transform:uppercase;
      font-weight:700;color:#ffd75e;margin-bottom:.05rem}
 .rstat.rtie{border-color:#b89b3e}
 .rstat.rnew{border-color:#7fe0a7;box-shadow:0 0 10px rgba(127,224,167,.45),inset 0 0 10px rgba(127,224,167,.12);
      animation:rglow 1.5s ease-out 1}
 .rstat.rnew b,.rstat.rnew .rrib{color:#7fe0a7}
 @keyframes rglow{0%{transform:scale(.94);box-shadow:0 0 0 rgba(127,224,167,0)}
      35%{transform:scale(1.05);box-shadow:0 0 24px rgba(127,224,167,.95),inset 0 0 14px rgba(127,224,167,.3)}
      100%{transform:scale(1);box-shadow:0 0 10px rgba(127,224,167,.45),inset 0 0 10px rgba(127,224,167,.12)}}
 @media (prefers-reduced-motion:reduce){.rstat.rnew{animation:none}}
 .rnote{font-size:.82rem;color:#9aa4c0;margin:.15rem 0 .5rem;line-height:1.45}
 .rhd{font-size:.78rem;letter-spacing:.08em;text-transform:uppercase;color:#9aa4c0;
      margin:1rem 0 .2rem;font-weight:700}
 .rline{border-left:3px solid #3a4a75;padding:.25rem 0 .25rem .7rem;margin:.6rem 0}
 .rline.rok{border-left-color:#2f6b4c}
 .rline.rok .rhead b{color:#7fe0a7}
 .rhead{font-size:.8rem;color:#9aa4c0;display:flex;flex-wrap:wrap;gap:.2rem .6rem;align-items:baseline}
 .rhead b{color:#ffd75e;font-size:1rem}
 .rtag{border:1px solid #3a4a75;border-radius:999px;padding:0 .45rem;font-size:.72rem}
 .rgo{margin-left:auto;color:#7d87a3;font-size:.78rem;text-decoration:underline;cursor:pointer}
 .rtext{font-size:1rem;font-weight:400;color:#c7cee2;margin-top:.2rem;line-height:1.5}
 .rmiss{color:#ffb38a;text-decoration:underline;text-decoration-color:#ff8a5c;text-underline-offset:3px}
 #rmorebtn{font-size:.85rem;padding:.3rem .7rem;color:#9aa4c0}
 #nailfx{position:fixed;bottom:4.4rem;left:0;right:0;text-align:center;
      pointer-events:none;z-index:8}
 #nailfx svg{width:2.6rem;height:2.6rem;animation:nailfade .9s forwards}
 #nailfx .ccirc{stroke:#7fe0a7;stroke-width:2.5;fill:none;opacity:.45;
      stroke-dasharray:151;stroke-dashoffset:151;animation:cdraw .25s ease-out forwards}
 #nailfx .cmark{stroke:#7fe0a7;stroke-width:4;stroke-linecap:round;
      stroke-linejoin:round;fill:none;stroke-dasharray:36;stroke-dashoffset:36;
      animation:cdraw .2s .12s ease-out forwards;
      filter:drop-shadow(0 0 6px rgba(127,224,167,.7))}
 @keyframes cdraw{to{stroke-dashoffset:0}}
 @keyframes nailfade{0%,60%{opacity:1}100%{opacity:0}}
 #diff span.ok{color:#7fe0a7}
 #diff span.pending{color:transparent;border-bottom:1px dotted #3a4a75}
 #diff span.pending.lit{color:#7fe0a7;border-bottom:none}
 #diff span.pending.show{color:#8d97b8}
 /* mic-ready dot: hollow while the mic cannot hear yet, green once it can */
 #micdot{display:inline-block;width:.6em;height:.6em;border-radius:50%;
  border:1.5px solid #4a5a88;margin:0 .35em 0 .1em;vertical-align:.05em;
  box-sizing:border-box;transition:background .08s,box-shadow .08s}
 #micdot.on{background:#7fe0a7;border-color:#7fe0a7;box-shadow:0 0 7px #7fe0a7}
 body.nomicdot #micdot{display:none}
 /* tidy running view: the setup boxes fold into one button while a run is on */
 #setupbtn{display:none;font-size:.85rem;color:#9aa4c0;border-radius:999px;
  padding:.35rem .85rem;max-width:100%;overflow:hidden;text-overflow:ellipsis;
  white-space:nowrap;vertical-align:middle}
 body.runon #setupbtn{display:inline-block}
 body.tidy #scope,body.tidy #mode,body.tidy #startat,body.tidy #micwrap,
 body.runon #intro{display:none}
 /* the menu under the page and line number: while a run is on, every button
    that is not for the line itself is gathered here, behind one small button */
 #menurow,#menupanel{display:none}
 body.runon #menurow{display:flex;align-items:center;gap:.35rem;margin-top:.55rem}
 #menurow button{margin:0;font-size:.8rem;padding:.3rem .7rem;color:#9aa4c0}
 #menubtn{border-radius:999px}
 body.runon.menuopen #menupanel{display:flex;flex-wrap:wrap;align-items:center;
  gap:.4rem;margin-top:.45rem;padding:.55rem;border:1px solid #2b3a5e;
  border-radius:10px;background:#0d1526}
 #menupanel>a,#menupanel>button,#menupanel>select,#menupanel>label{
  position:static;margin:0;font-size:.82rem;box-shadow:none;max-width:100%}
 #menupanel>a,#menupanel>button{padding:.35rem .8rem;border-radius:999px;color:#9aa4c0}
 body.runon #ctxbtn{display:none}
 #hints{margin-top:.6rem}
 #hints button{font-size:.85rem;padding:.3rem .7rem;color:#9aa4c0}
 #ctxbtn{position:fixed;bottom:1.7rem;right:5.1rem;font-size:.75rem;
      padding:.3rem .7rem;color:#7d87a3;border-radius:999px;
      background:#0d1526;box-shadow:0 2px 8px rgba(0,0,0,.5)}
 #ctx{display:none;position:fixed;inset:7% 5%;overflow-y:auto;z-index:9;
      background:#0d1526;border:1px solid #3a4a75;border-radius:12px;
      padding:1rem 1.2rem;font-size:.9rem;color:#c7cee2;
      box-shadow:0 8px 40px rgba(0,0,0,.8)}
 #ctx .fsline{margin:.4rem 0}
 #ctx .fsmine{color:#ffd75e}
#ctx .fsdir{opacity:.8;font-style:italic}
#ctx .fshead{font-weight:bold;text-align:center;margin:1.2rem 0 .6rem}
 #ctx .fsnow{outline:1px solid #ffd75e;border-radius:6px;padding:.15rem .35rem;display:inline-block}
 #where{margin-top:1.6rem;font-size:.78rem;letter-spacing:.06em;
      color:#55618a;text-transform:uppercase}
 #pausebtn{position:fixed;bottom:1.2rem;right:1.2rem;width:3.1rem;height:3.1rem;
      border-radius:50%;font-size:1.15rem;line-height:1;padding:0;
      background:#0d1526;border:1px solid #3a4a75;color:#ffd75e;
      box-shadow:0 2px 10px rgba(0,0,0,.6),0 0 8px rgba(255,183,71,.2)}
 .star{cursor:pointer;border:none;background:none;font-size:1.1rem}
 #mystate{font-size:.85rem;color:#7d87a3}
 #editbtn{font-size:.72rem;color:#7d87a3;background:#0d1526;border:1px solid #2b3a5e;
      border-radius:999px;padding:.25rem .7rem;margin-top:.6rem;display:inline-block;cursor:pointer}
 #editbtn:hover{border-color:#ffd75e;color:#e8e6df}
 #edittext{width:100%;box-sizing:border-box;min-height:5.5rem;background:#111a30;
      color:#e8e6df;border:1px solid #ffd75e;border-radius:8px;padding:.5rem;
      font-size:1rem;font-family:inherit}
 .simchip{display:inline-block;font-size:.72rem;padding:.1rem .55rem;margin-left:.5rem;
      border:1px solid #ffd75e;border-radius:999px;color:#ffd75e;vertical-align:middle;
      text-shadow:0 0 6px rgba(255,183,71,.5)}
 .simline{margin-top:.5rem;font-size:1.02rem}
 .fillwrap{position:relative;display:inline-block;white-space:nowrap}
 .fillghost{color:#3f4a6e}
 .filltext{position:absolute;left:0;top:0;width:0;overflow:hidden;
      white-space:nowrap;color:#f2f0e9;
      animation:fill linear forwards;animation-play-state:paused}
 @keyframes fill{to{width:100%}}
 .listening{color:#7fe0a7;font-weight:bold}
 #backbtn{position:fixed;bottom:1.2rem;left:1.2rem;font-size:.75rem;
      color:#7d87a3;background:#0d1526;border:1px solid #2b3a5e;
      border-radius:999px;padding:.35rem .8rem;text-decoration:none;
      box-shadow:0 2px 8px rgba(0,0,0,.5)}
 #backbtn:hover{border-color:#ffd75e;color:#e8e6df}
 #reportbtn{position:fixed;bottom:3.6rem;left:1.2rem;font-size:.72rem;
      color:#55618a;background:#0d1526;border:1px solid #2b3a5e;
      border-radius:999px;padding:.3rem .7rem;text-decoration:none;
      box-shadow:0 2px 8px rgba(0,0,0,.5)}
 #reportbtn:hover{border-color:#ffd75e;color:#e8e6df}
 #build{position:fixed;bottom:.3rem;left:0;right:0;text-align:center;
      font-size:.58rem;color:#20294a;pointer-events:none}
 /* Dark screen (2026-11-15): the whole page goes black to save the
    battery while a run carries on; a double tap brings it back. */
 #darkbtn{font-size:.85rem;color:#9aa4c0}
 #dark{display:none;position:fixed;inset:0;z-index:1000;background:#000;
      touch-action:none;-webkit-user-select:none;user-select:none;
      -webkit-tap-highlight-color:transparent;cursor:none;
      align-items:center;justify-content:center}
 #dark.on{display:flex}
 #darkhint{color:#777;font-size:1rem;line-height:1.5;text-align:center;
      padding:0 2rem;opacity:0;transition:opacity .6s}
 #dark.hint #darkhint{opacity:1}
</style></head><body>
<h1>__AVATAR__ __NAME__ <span class="muted">— __PLAY____YEARTAG__</span></h1>
<div class="muted" id="intro">__COUNT__ lines. Pick a scene, press the pineapple, and
just speak when it's your turn.</div>
<div id="controls">
 <button id="setupbtn" title="change the scene, the mode or where to start"></button>
 <select id="scope"></select>
 <select id="mode">
  <option value="scene">Full Scene (waits for you)</option>
  <option value="drill">Cue Lines Only (in order)</option>
  <option value="quiz">Cue Lines Random (quiz challenge)</option>
  <option value="speed">Speed Mode (text only, mic stays on)</option>
  <option value="listen">Full Read Through</option>
  <option value="mine">My Lines Only (read to you)</option>
 </select>
 <select id="startat" title="where in this set to start"></select>
 <label id="voxwrap" style="display:none;font-size:.85rem;color:#9aa4c0">
  <input type="checkbox" id="voxchk"> &#127908; Real voices</label>
 <label id="micwrap" style="font-size:.85rem;color:#9aa4c0;white-space:nowrap"
  title="a dot beside your line turns green the moment the mic can hear you">
  <input type="checkbox" id="micchk" checked> Mic-ready dot</label>
 <button class="primary" id="startbtn">&#127821; Start</button>
 <button id="darkbtn" title="black screen to save battery; double tap to bring it back">&#128267; Dark screen</button>
 <span style="white-space:nowrap"><button id="prevbtn" style="display:none"
  title="previous line (left arrow)">&#9664;</button>
 <button id="nextbtn" style="display:none" title="next line (right arrow)">&#9654;</button></span>
 <button id="pausebtn" style="display:none" title="pause">&#9208;</button>
</div>
<div id="mystate"></div>
<div id="stage"></div>
<div id="where"></div>
<div id="menurow"><button id="menubtn" title="the other buttons">&#9776; Menu</button></div>
<div id="menupanel"><button id="fsbtn">Full Script</button></div>
<div id="nailfx"></div>
<a id="backbtn" href="__HOME__">&#8592; Back to Cast List</a>
<a id="reportbtn" href="#">&#9888; Tell Neil it broke</a>
<div id="dark"><div id="darkhint">Dark screen is on, to save battery.<br>Double tap anywhere to bring the screen back.</div></div>
<div id="build">build __BUILD__</div>
<script>
const DATA=__DATA__;
const NAME="__NAME__";
// A page can be one actor's several characters (The 39 Steps' Clowns). Then
// each line names the character it is said as, and DATA.mine lists them all.
const whoOf=l=>(l&&l.who)||NAME;
const MINE=new Set(DATA.mine||[NAME]);
// ---- test links: <page>.html#test=<name> (tests.json) ----
const TESTS=__TESTS__;
const TESTM=/test=([a-z0-9]+)/.exec(location.hash);
const TEST=TESTM&&TESTS[TESTM[1]]?Object.assign({id:TESTM[1]},TESTS[TESTM[1]]):null;
// Words this play uses that common English does not (names, foreign
// exclamations, theater exotica). ONLY these get the bounded fuzzy
// allowance below; everything else keeps the strict rules.
const LOOSE=new Set(DATA.loose||[]);
// ---- scope menu: whole play, acts, scene-runs ----
const scope=document.getElementById("scope");
function buildScope(){
 scope.innerHTML="";
 const add=(v,t)=>{const o=document.createElement("option");o.value=v;o.textContent=t;scope.appendChild(o);};
 add("all","From the top ("+DATA.lines.length+" lines)");
 [...new Set(DATA.lines.map(l=>l.act))].forEach(a=>{
  const n=DATA.lines.filter(l=>l.act===a).length;
  add("act:"+a,a+" ("+n+" lines)");});
 DATA.runs.forEach((r,i)=>add("run:"+i,r.label+" ("+r.lines.length+" lines)"));
}
buildScope();
// Nobody drills one line, and few start with the whole play: the first
// scene-run is the natural default bite.
if(DATA.runs.length)scope.value="run:0";

function currentSet(){
 if(TEST)return TEST.lines.map(g=>DATA.lines.findIndex(l=>l.i===g)).filter(i=>i>=0);
 const v=scope.value;
 if(v==="all")return DATA.lines.map((_,i)=>i);
 if(v.startsWith("act:"))return DATA.lines.map((l,i)=>[l,i]).filter(x=>x[0].act===v.slice(4)).map(x=>x[1]);
 if(v.startsWith("run:"))return DATA.runs[+v.slice(4)].lines.map(g=>DATA.lines.findIndex(l=>l.i===g)).filter(i=>i>=0);
 return [];
}

// ---- real cast voices (Neil's Lab) ----
// voices/manifest.json lists which lines have a pre-rendered clip in the
// actual actor's voice. On file:// or before any voice exists the fetch
// fails and every line falls back to the browser voice, silently.
let VOX=new Set();
const voxchk=document.getElementById("voxchk");
fetch("voices/manifest.json",{cache:"no-store"}).then(r=>r.ok?r.json():null).then(m=>{
 if(!m)return;
 for(const[c,ids]of Object.entries(m))ids.forEach(id=>VOX.add(c+"/"+id));
 // PARKED (Chris, 2026-11-30: "remove the use real voices visiblity ...
 // we parked that awhile ago ... dont let them check the box"). The box
 // stays hidden and unticked whatever was remembered, so no clip plays and
 // every cue is the browser voice. That also keeps an iPhone clear of the
 // one clash the clips had with its ears: a clip does not set the clock the
 // ears go by (ttsEnd), so a line after one opened on a silent phrase.
 // To bring it back, show #voxwrap here and read "vox" from localStorage.
 voxchk.checked=false;
}).catch(()=>{});
voxchk.onchange=()=>localStorage.setItem("vox",voxchk.checked?"on":"off");
// ---- mic-ready dot (Chris, 2026-11-30: "build the mic-ready signal make
// it toggleable") ----
// His notes and a test on his iPhone put an iPhone line's whole delay at
// its start: about a second from the cue's end to the mic's sound
// beginning, which is the phone changing over from speaking to listening
// and cannot be asked for sooner (see the note in iosEars). A short line
// said in that second is not heard and has to be said again. So a dot
// beside the line turns green the moment the mic can really hear: on an
// iPhone when the listen's sound begins, on a computer while the mic is
// open. The box beside Start turns it off, and is remembered.
const micchk=document.getElementById("micchk");
let micLive=false;
try{micchk.checked=localStorage.getItem("micdot")!=="off";}catch(_){/**/}
const micSet=()=>document.body.classList.toggle("nomicdot",!micchk.checked);
micchk.onchange=()=>{try{localStorage.setItem("micdot",micchk.checked?"on":"off");}catch(_){/**/}micSet();};
micSet();
function micMark(){const d=document.getElementById("micdot");
 if(d)d.classList.toggle("on",!!(judging&&micLive&&rec&&running&&!paused));}
setInterval(micMark,200);
// Several clips can play at once (together lines), so live audio is a
// set. Everything that silences the browser voice must also silence
// every playing clip, or "paused" keeps talking in someone's real voice.
let liveClips=new Set(),ttsGen=0,netVoiceOff=0,netFails=0;
function hush(){ttsGen++;speechSynthesis.cancel();
 liveClips.forEach(a=>{a.onended=null;a.onerror=null;a.pause();});
 liveClips.clear();}

// ---- tiny synthesized sound effects (no files, nothing to license) ----
let AC=null;
function tone(f,t0,d,type,gain){const o=AC.createOscillator(),g=AC.createGain();
 o.type=type||"sine";o.frequency.value=f;g.gain.setValueAtTime(gain||.25,AC.currentTime+t0);
 g.gain.exponentialRampToValueAtTime(.001,AC.currentTime+t0+d);
 o.connect(g).connect(AC.destination);o.start(AC.currentTime+t0);o.stop(AC.currentTime+t0+d);}
function noise(t0,d){const b=AC.createBuffer(1,AC.sampleRate*d,AC.sampleRate),ch=b.getChannelData(0);
 for(let i=0;i<ch.length;i++)ch[i]=(Math.random()*2-1)*Math.pow(1-i/ch.length,2);
 const s=AC.createBufferSource(),g=AC.createGain();g.gain.value=.4;s.buffer=b;
 s.connect(g).connect(AC.destination);s.start(AC.currentTime+t0);}
const SFX={
 doorbell(){tone(659,0,.4,"sine");tone(523,.35,.6,"sine");},
 bell(){for(let i=0;i<4;i++)tone(880,i*.15,.12,"square",.12);},
 phone(){for(let r=0;r<2;r++)for(let i=0;i<10;i++)tone(1000+(i%2)*180,r*1.1+i*.05,.05,"square",.1);},
 crash(){noise(0,.7);tone(180,0,.4,"sawtooth",.15);},
 church(){[392,330,294,262].forEach((f,i)=>tone(f,i*.7,1.6,"sine",.3));},
 slam(){noise(0,.18);tone(70,0,.25,"sine",.5);},
 bump(){[0,.4,.8].forEach(t=>{noise(t,.1);tone(90,t,.15,"sine",.4);});},
 scream(){const o=AC.createOscillator(),g=AC.createGain();o.type="sawtooth";
  o.frequency.setValueAtTime(950,AC.currentTime);
  o.frequency.exponentialRampToValueAtTime(320,AC.currentTime+.9);
  g.gain.setValueAtTime(.18,AC.currentTime);
  g.gain.exponentialRampToValueAtTime(.001,AC.currentTime+.9);
  o.connect(g).connect(AC.destination);o.start();o.stop(AC.currentTime+.9);},
 voices(){[0,.25,.55,.8,1.1].forEach((t,i)=>tone(140+(i%3)*40,t,.22,"sine",.14));},
 gasp(){tone(300,0,.12,"sine",.2);tone(520,.1,.25,"sine",.25);},
 sing(){[262,330,392,523].forEach((f,i)=>tone(f,i*.28,.26,"sine",.2));},
};
function playSfx(n){if(!n)return 0;if(!AC)AC=new (window.AudioContext||window.webkitAudioContext)();SFX[n]();
 return n==="church"?3000:n==="phone"?2300:n==="slam"?500:n==="bump"?1300
  :n==="voices"?1500:n==="sing"?1400:n==="scream"?1000:n==="gasp"?600:1200;}

// ---- forgiving word diff, the workbench tiers ----
// Curly apostrophes fold to straight ones and accents fold to their
// base letter BEFORE the strip: "I’d" must stay one word and
// "ingénue" must not display as "ing nue".
const norm=s=>s.toLowerCase().replace(/[\\u2019\\u2018]/g,"'")
 .normalize("NFD").replace(/[\\u0300-\\u036f]/g,"")
 .replace(/[^a-z0-9' ]+/g," ").replace(/\\s+/g," ").trim();
const FILLERS=new Set(["er","um","uh","erm","like","well"]);
// Phonetic key (metaphone-style consonant skeleton). The recognizer
// mishears an accented or mumbled word as a *soundalike* real word:
// this/these, wish/which, knot/not, four/for. Two words with the same
// key count as the same word. A paraphrase still fails, because
// different words make different sounds: forgives the accent, never
// the wording.
function pkey(w){
 w=w.toLowerCase().replace(/[^a-z]/g,"");
 if(!w)return"";
 w=w.replace(/^kn|^gn/,"n").replace(/^wr/,"r").replace(/^ps/,"s").replace(/^wh/,"w");
 w=w.replace(/mb$/,"m").replace(/tion|sion/g,"xn");
 // th keeps its own symbol: folding it into t merged there/tree and
 // three/free, and random room words lit script words green. this/these
 // and wish/which still fold together, which is all the layer is for.
 w=w.replace(/sch/g,"sk").replace(/ch|sh/g,"x").replace(/th/g,"8");
 w=w.replace(/ph/g,"f").replace(/gh$/,"f").replace(/gh/g,"");
 w=w.replace(/ck/g,"k").replace(/c(?=[iey])/g,"s").replace(/c/g,"k").replace(/q/g,"k").replace(/x/g,"ks");
 w=w.replace(/dg/g,"j").replace(/g(?=[iey])/g,"j");
 w=w.replace(/z/g,"s").replace(/v/g,"f").replace(/d/g,"t").replace(/b/g,"p").replace(/(.)h/g,"$1");
 if(w.length>3)w=w.replace(/s$/,"");
 const first=w[0]||"";
 w=(first+w.slice(1).replace(/[aeiouy]/g,"")).replace(/(.)\\1+/g,"$1");
 return w;
}
// True homophones the skeleton cannot merge (two/too) fold to one
// spelling before any comparison.
const HC={two:"to",too:"to",their:"there",your:"youre",hear:"here",
 know:"no",won:"one",wear:"where",whose:"whos",knew:"new",ate:"eight"};
// Dialect equivalence: the page DISPLAYS the line as printed ('aven't,
// goin', wot) but the recognizer transcribes standard English, so both
// sides of every comparison fold to the proper word. Ida speaks cockney;
// her actor should not be punished for saying it right.
const DMAP={wot:"what",orl:"all",fur:"for",praps:"perhaps",oo:"who",
 salright:"alright",gawd:"god",lor:"lord",arf:"half",nuffink:"nothing",
 yer:"your",ome:"home",ot:"hot",eaven:"heaven",ell:"hell"};
function canon(w){
 const bare0=w.replace(/'/g,"");
 if(w.endsWith("'m")&&w.length>2)w=w.slice(0,-2);   // yes'm -> yes
 if(w.endsWith("in'"))w=w.slice(0,-1)+"g";          // goin' -> going
 if(w.startsWith("'")&&w.length>1)w="h"+w.slice(1); // 'aven't -> haven't
 let b=w.replace(/'/g,"");
 if(DMAP[bare0]!==undefined)b=DMAP[bare0];
 return HC[b]||b;
}
// A heard word matches a script word by spelling OR by sound. Sound
// matches only count for words of 3+ letters: tiny words collapse to
// near-nothing phonetically and would match anything.
function soundSets(H){
 H=H.map(canon);
 // joins: recognizers split foreign words ("to varish"); adjacent
 // pairs joined let a flagged word match its own two halves.
 const joins=[];
 for(let i=0;i<H.length-1;i++)joins.push(H[i]+H[i+1]);
 // djoins: a number the recognizer wrote in pieces ("3 47", "6:47",
 // "1,999"): two or three digit words in a row, run together.
 const D=H.filter(h=>/^[0-9]+$/.test(h)),djoins=[];
 for(let i=0;i<D.length-1;i++){djoins.push(D[i]+D[i+1]);
  if(i<D.length-2)djoins.push(D[i]+D[i+1]+D[i+2]);}
 return {hset:new Set(H),pset:new Set(H.map(pkey).filter(k=>k.length>1)),
  hlist:H,joins,djoins};
}
// Sshhh / Ssshh / Ssssh / Sh: the recognizer never writes the sound
// down, so the s-and-h word counts as said on any of the words it does
// write for it (Chris, 2026-11-06).
const SHUSH=["she","shh","sh","shush","sure"];
const ENDS=["s","es","d","ed","ing"];
function inflOf(base,w){
 if(base.length<3||w.length<=base.length)return false;
 const cut=base.slice(0,-1),lastc=base.slice(-1);
 return ENDS.some(e=>w===base+e                    // walk  -> walked
  ||w===base+lastc+e                               // slip  -> slipped
  ||(lastc==="e"&&w===cut+e)                       // make  -> making
  ||(lastc==="y"&&(w===cut+"ies"||w===cut+"ied")));// carry -> carried
}
const ALIAS=DATA.alias||{};
// ---- what the recognizer respells (the sweep, 2026-11-14) ----
// It writes numbers as digits ("ten" comes back "10", "forty-five" "45",
// "nine o'clock" "9:00", "the fifth" "5th") and joins words the script
// prints apart ("to-night" comes back "tonight", "J.S." "JS"). Said right,
// those words stayed blank, the head porter's fault all over (75 and 57
// lines). So the heard words are given back what was said: after a digit
// token come the words it is said as, and after a word that is two of the
// line's own neighbours run together come those two words.
const N1="zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split(" ");
const N10="twenty thirty forty fifty sixty seventy eighty ninety".split(" ");
const NORD={one:"first",two:"second",three:"third",five:"fifth",eight:"eighth",nine:"ninth",twelve:"twelfth"};
function under100(n){return n<20?[N1[n]]:n%10?[N10[(n/10|0)-2],N1[n%10]]:[N10[(n/10|0)-2]];}
function numWords(n){
 if(n<100)return under100(n);
 if(n<1000){const r=n%100;return [N1[n/100|0],"hundred"].concat(r?["and"].concat(under100(r)):[]);}
 // a year is said in pairs: nineteen eighty one, nineteen oh five
 if(n>=1100&&n<2100&&n%1000){const r=n%100;
  return under100(n/100|0).concat(r?(r<10?["oh"]:[]).concat(under100(r)):["hundred"]);}
 const r=n%1000;
 return [N1[n/1000|0],"thousand"].concat(r?(r<100?["and"]:[]).concat(numWords(r)):[]);
}
function spoken(tok){
 if(tok==="00")return ["oclock"];                    // "9:00"
 const m=/^(\\d{1,4})(st|nd|rd|th)?$/.exec(tok);
 if(!m)return null;
 const w=numWords(+m[1]);
 if(!m[2])return +m[1]?w:w.concat(["oh"]);
 const last=w[w.length-1];
 return [m[1]].concat(w.slice(0,-1),
  [NORD[last]||(last.endsWith("y")?last.slice(0,-1)+"ieth":last+"th")]);
}
// E: the line's own words (for the joins); own: the line's words as a set,
// given when fillers the line does not hold are to be dropped. The result
// carries .tail, everything that came of the last two words heard, and
// .last2, those two words themselves: "the last words heard" must not
// become the tail end of one number's spelling.
function heardWords(text,E,own){
 let H=norm(text).split(" ").filter(w=>w);
 if(own)H=H.filter(w=>!FILLERS.has(w)||own.has(w));
 let P=null;
 if(E&&E.length>1){P={};
  const b=E.map(w=>w.replace(/'/g,""));
  for(let i=0;i<b.length-1;i++){
   if(!b[i]||!b[i+1])continue;
   const two=b[i]+b[i+1];
   if(two.length>3||(b[i].length===1&&b[i+1].length===1))P[two]=[E[i],E[i+1]];
   if(i<b.length-2&&b[i].length===1&&b[i+1].length===1&&b[i+2].length===1)
    P[two+b[i+2]]=[E[i],E[i+1],E[i+2]];}}
 const out=[],from=[];
 H.forEach((h,k)=>{
  out.push(h);from.push(k);
  const more=(spoken(h)||[]).concat((P&&P[h.replace(/'/g,"")])||[]);
  for(const x of more){out.push(x);from.push(k);}});
 out.tail=out.filter((_,i)=>from[i]>=H.length-2);
 out.last2=H.slice(-2);
 // a number that ends a line can take more than two words to say
 out.ntail=out.filter((_,i)=>from[i]>=H.length-6);
 return out;
}
// ---- a number printed in the line (2026-11-30) ----
// A number in the script ("347", "1999", "27", "'06", "15th") only lit when
// the recognizer wrote those exact digits. Said another natural way, or
// written in pieces, it stayed dark: the sweep above gives a HEARD "347"
// its words, but nothing gave a PRINTED "347" the other ways of saying it,
// and "3 47" could not be run together because joined words need four
// letters. Chris, 2026-11-30: "numbers are horrible ... 347, 27, 1999, 647,
// all hard to be accepted", and they pass "eventually just sometimes i have
// to say them out of order or say them a certain amount of syllables". His
// iPhone notes agreed: the line that is only 647 took 6.8 s with the mic
// open against 3.4 s for other one-word lines, the line holding 347 took
// 14.5 s against 7.0, the one with 1999 and 27 took 8.4 against 4.6.
// So a printed number is said when the heard words hold its digits, whole
// or in pieces, or every word of one way of saying it:
//   347   three hundred (and) forty seven / three forty seven / three four seven
//   1999  nineteen ninety nine / one thousand nine hundred (and) ninety nine
//   2006  two thousand (and) six / twenty oh six
//   '06   oh six / six        15th  fifteenth / 15
// Something like 5oz or 900abh is not a plain number and is judged as any
// other word (numOk gives null).
function numForms(d){
 const n=+d,F=[],digs=z=>d.split("").map(c=>c==="0"?z:N1[+c]);
 const plain=k=>numWords(k).filter(x=>x!=="and");
 if(d.length>1&&d[0]==="0"){F.push(digs("oh"),digs("zero"));if(n)F.push(plain(n));return F;}
 F.push(plain(n));
 if(n<100)return F;
 const r=n%100,h=n/100|0;
 if(n<1000){if(r)F.push([N1[h]].concat(r<10?["oh",N1[r]]:under100(r)));}
 else{
  F.push([N1[n/1000|0],"thousand"].concat(n%1000?plain(n%1000):[]));
  F.push(under100(h).concat(r?(r<10?["oh"]:[]).concat(under100(r)):["hundred"]));}
 F.push(digs("oh"),digs("zero"));
 return F;
}
function numOk(d,S){
 const o=/^([0-9]{1,4})(st|nd|rd|th)$/.exec(d);
 if(!o&&!/^[0-9]{1,4}$/.test(d))return null;
 const dg=o?o[1]:d;
 if(S.hset.has(d)||S.hset.has(dg)||S.hset.has(String(+dg))||S.djoins.includes(dg))return true;
 const F=o?[(spoken(d)||[]).slice(1).filter(x=>x!=="and")]:numForms(dg);
 // The words of one way, IN ORDER among the heard words (others may come
 // between). In any order, "746" lit 647: its own words hold six, forty
 // and seven.
 const same=(x,h)=>{const c=canon(x),k=pkey(c);return c===h||(c.length>2&&k.length>1&&k===pkey(h));};
 return F.some(f=>{if(!f.length)return false;let p=0;
  for(const x of f){while(p<S.hlist.length&&!same(x,S.hlist[p]))p++;
   if(p>=S.hlist.length)return false;p++;}
  return true;});
}
const wordOk=(w,S)=>{
 // A number first (canon would read the apostrophe of '06 as a dropped
 // h). One that is not said any of its ways is still judged below as any
 // other word, so the line heard exactly as printed lights as it did.
 const nd=w.replace(/'/g,"");
 if(/^[0-9]/.test(nd)&&numOk(nd,S))return true;
 w=canon(w);
 // A quote mark standing alone ("...in seven years ...'") is no word:
 // nobody can say it, so it is never waited for (2026-11-14; three lines
 // ended on one and could not pass by voice).
 if(!w)return true;
 if(S.hset.has(w)||(w.length>2&&S.pset.has(pkey(w))))return true;
 if(/^s+h+$/.test(w)&&SHUSH.some(h=>S.hset.has(h)))return true;
 // The same word in another tense or number (Chris asked 2026-11-05; his
 // phone wrote "slipped" for "slip", 2026-11-10): one is the other plus a
 // regular ending. Three letters and up, so tiny words cannot ride it.
 if(w.length>2&&S.hlist.some(h=>inflOf(w,h)||inflOf(h,w)))return true;
 // Known mishearings of this exact script word (HEARD_AS in the build).
 if(ALIAS[w]&&ALIAS[w].some(h=>S.hset.has(h)))return true;
 if(w.length>3&&S.joins.includes(w))return true;
 // The bounded allowance, for flagged words only: off by one letter
 // (4-5 letters) or two (6+), against heard words or joined pairs.
 if(!LOOSE.has(w))return false;
 const tol=w.length>=6?2:w.length>=4?1:0;
 if(!tol)return false;
 const near=h=>Math.abs(h.length-w.length)<=tol&&lev(h,w)<=tol;
 return S.hlist.some(near)||S.joins.some(near);};
function grade(expected,heard){
 // A filler the line itself holds is a word of the line (2026-11-12): 24
 // lines end in "well" or "like", and with those thrown away the last
 // word never arrived, so the line could not pass by voice or draw its
 // check. Fillers the line does not hold are still dropped.
 const E=norm(expected).split(" ").filter(w=>w),own=new Set(E),
  H=heardWords(heard,E,own);
 const S=soundSets(H);let hit=0;const marks=E.map(w=>{const ok=wordOk(w,S);if(ok)hit++;return {w,ok};});
 const r=E.length?hit/E.length:1;
 // One tier or silence, by Chris's call: the unlit words already say
 // exactly what was missed, and a verdict under that is just noise.
 // A landed line gets the drawn green check, nothing else.
 return {nailed:r>=.9,marks,r};
}

// ---- the run loop ----
const stage=document.getElementById("stage"),my=document.getElementById("mystate");
const startbtn=document.getElementById("startbtn"),pausebtn=document.getElementById("pausebtn");
const prevbtn=document.getElementById("prevbtn"),nextbtn=document.getElementById("nextbtn");
let queue=[],pos=0,running=false,paused=false,judging=false,heard="",kept="",rec=null,revealed=false,simArmed=false;
const SCRIPT_URL="__SCRIPT__";let SCRIPT=null;

// ---- pick a system voice per character: gender, then accent preference ----
const FEM=/female|zira|hazel|susan|heather|catherine|linda|samantha|karen|serena|kate|fiona|moira|tessa|libby|sonia|aria|jenny|michelle/i;
const MASC=/male|david|mark|george|richard|james|ryan|daniel|alex|fred|oliver|thomas|guy|william|sean/i;
const rank=v=>/natural|neural/i.test(v.name)?0:/google/i.test(v.name)?1:2;
function pickVoice(p,who){
 let vs=speechSynthesis.getVoices().filter(v=>v.lang&&v.lang.startsWith("en"));
 if(!vs.length)return null;
 if(performance.now()<netVoiceOff){const own=vs.filter(v=>v.localService);if(own.length)vs=own;}
 const gender=v=>FEM.test(v.name)?"f":MASC.test(v.name)?"m":"?";
 let pool=vs.filter(v=>gender(v)===p.g);
 if(!pool.length)pool=vs;
 const wantGB=p.style==="proper";
 const accent=pool.filter(v=>wantGB?v.lang.includes("GB"):v.lang.includes("US"));
 pool=accent.length?accent:pool;
 // Edge ships neural voices through this same API and they are in a
 // different league to the old local ones; always take that tier when
 // present, then spread the cast across it so no two characters need to
 // share a voice while others sit unused.
 pool.sort((a,b)=>rank(a)-rank(b));
 const best=pool.filter(v=>rank(v)===rank(pool[0]));
 let h=0;for(const ch of (who||""))h=(h*31+ch.charCodeAt(0))>>>0;
 return best[h%best.length];
}
// iOS reads the same rate number far faster than desktop does, so rates
// are squeezed toward normal there: quick stays quicker, nobody gabbles.
const IOS=/iPad|iPhone|iPod/.test(navigator.userAgent)
 ||(navigator.platform==="MacIntel"&&navigator.maxTouchPoints>1);
// A line with a rendered clip plays the actor's own voice; anything else
// (and any clip that fails to load) goes to the browser voice. A real
// voice plays exactly as rendered: the farce-pace speed-uppers belong to
// the robot voices, not to a human.
// A cue that is only a sound (the doorbell before "his" line) has no voice,
// and an iPhone's ears open deaf unless a voice has only just spoken (iosEars,
// below: the silent phrase said in a cue's place does not wake them). Chris,
// 2026-11-23: a line after a doorbell "never works on the app on my iphone";
// his session notes had every such line on the iPhone at nothing heard, 0 of
// 6 by voice after 10 to 33 seconds of listening, beside 98% for lines cued
// by a voice and 12 of 13 for the same lines on the PC. So with the iPhone's
// ears the sound is named aloud once it has played, and that voice is the
// phrase the ears open on, exactly as they do after any spoken cue. Nowhere
// else: the PC's ears never needed it.
const SOUNDWORD={doorbell:"Doorbell.",phone:"Telephone.",bell:"Bell.",crash:"Crash.",
 church:"Church bells.",slam:"Door slam.",bump:"Bang.",scream:"Scream.",
 voices:"Voices.",gasp:"Gasp.",sing:"Singing."};
function cueSaid(text,sfx){
 return text||(sfx&&rec&&rec.listen?(SOUNDWORD[sfx]||"Sound."):"");}
function speak(t,pace,who,done,lid){
 if(!t){done();return;}
 if(lid&&who&&voxchk.checked&&VOX.has(who+"/"+lid)){
  const a=new Audio("voices/"+who.replace(/ /g,"_")+"/"+lid+".mp3");
  liveClips.add(a);
  let fin=false;
  const ok=()=>{if(!fin){fin=true;liveClips.delete(a);done();}};
  const bad=()=>{if(!fin){fin=true;liveClips.delete(a);ttsSpeak(t,pace,who,done);}};
  a.onended=ok;a.onerror=bad;a.onplaying=noteVoice;
  a.play().catch(bad);
  return;
 }
 ttsSpeak(t,pace,who,done);
}
function ttsSpeak(t,pace,who,done,again){if(!t){done();return;}const u=new SpeechSynthesisUtterance(t);
 const p=(DATA.voices&&DATA.voices[who])||{g:"m",style:"casual",mult:1};
 const v=pickVoice(p,who);if(v)u.voice=v;
 let r=(pace||1.3)*(p.mult||1);
 if(IOS)r=1+(r-1)*.3;
 u.rate=r;
 // The pitch shove tells the old robotic voices apart, but a neural
 // voice already sounds like a person: bending it just adds artifacts.
 u.pitch=(v&&rank(v)===0)?1:(p.g==="f"?1.1:.85);
 // Chrome swallows utterances queued right after a cancel and sometimes
 // never fires onend at all. Whatever happens to the audio, the run must
 // move: done() is guaranteed, once, by whichever signal arrives first.
 let fin=false,began=false;const gen=ttsGen,online=!!v&&v.localService===false;
 const fin1=()=>{if(!fin){fin=true;clearTimeout(guard);clearTimeout(late);done();}};
 u.onstart=()=>{began=true;if(online)netFails=0;noteVoice();mlog("cue voice started");};
 u.onend=()=>{ttsEnd=performance.now();mlog("cue voice ended");fin1();};u.onerror=fin1;
 const est=1200+t.split(" ").length*430/u.rate;
 const guard=setTimeout(()=>{if(!fin){mlog("cue voice never reported its end");SESS.ttsLost++;}fin1();},est+2500);
 // Chrome's and Edge's best voices are made online. When the browser
 // cannot reach them the sentence never starts and never fails, and every
 // voice after it waits behind it in silence while the run moves on:
 // "only sound cues worked and voices were hung" (Chris, 2026-11-16;
 // rig/restart.mjs with RIG_BLOCK=1 shows it). So an online voice that
 // has not started in four seconds is cancelled, a built-in voice says
 // the line, and online voices rest: two minutes, longer each time in a
 // row, back to normal the first time one starts.
 const late=online&&!again?setTimeout(()=>{
  if(fin||began||gen!==ttsGen)return;
  fin=true;clearTimeout(guard);u.onstart=u.onend=u.onerror=null;
  netFails++;netVoiceOff=performance.now()+Math.min(10,2*netFails)*60000;
  SESS.ttsFell=(SESS.ttsFell||0)+1;
  mlog("online voice did not start: a built-in voice takes the line");
  speechSynthesis.cancel();
  // A breath between cancel and the next speak, or Chrome eats the speak.
  setTimeout(()=>{if(gen===ttsGen)ttsSpeak(t,pace,who,done,true);},150);
 },4000):0;
 ttsKeep=u;speechSynthesis.speak(u);}

// The line as the book prints it, lighting green word by word (Chris,
// 2026-11-30: "Yes, as printed"). From the first version the slots showed
// the bare lowercase words the ears compare, because the mic hears no
// punctuation; nobody chose that look. Still one slot per SPOKEN word, in
// the same order, so the ears, Next Word and the hints count exactly what
// they counted ("head-porter" stays two slots, set side by side). Each slot
// shows its word with its capitals and punctuation and carries the bare
// word in data-w, which is what gets compared. A dash or dots standing
// alone holds no word, so it rides with the word before it. A slot is
// still blank until it lands or is asked for, punctuation included. If the
// print and the bare words ever fail to line up, the bare words are shown
// as they always were.
function printedSlots(say){
 const E=norm(say).split(" ").filter(w=>w);
 const slot=(w,t)=>'<span class="pending" data-w="'+esc(w)+'">'+esc(t)+'</span>';
 const out=[];let lead="";
 for(const tk of say.split(" ").filter(x=>x)){
  const parts=[];let cur="",seen=false,gap=false;
  for(const ch of tk){
   const isW=norm(ch)!=="";
   if(isW&&seen&&gap){parts.push(cur);cur="";gap=false;}
   if(isW)seen=true;else if(seen)gap=true;
   cur+=ch;}
  if(!seen){if(out.length)out[out.length-1].t+=" "+tk;else lead+=tk+" ";continue;}
  parts.push(cur);
  parts.forEach((p,q)=>out.push({t:(q?"":lead)+p,w:norm(p),glue:q>0}));
  lead="";}
 if(out.length!==E.length||out.some((o,j)=>o.w!==E[j]))
  return E.map(w=>slot(w,w)).join(" ");
 return out.map((o,j)=>(j&&!o.glue?" ":"")+slot(o.w,o.t)).join("");
}
function show(l,auto){
 const c=l.cue;
 const av=c.speaker&&DATA.avatars&&DATA.avatars[c.speaker]||"";
 const myAv=(DATA.avatars&&DATA.avatars[whoOf(l)])||"";
 const mine=auto?esc(l.say):printedSlots(l.say);
 // Together lines: every partner's text loads in alongside the line,
 // and the reveal sweeps all of them at the same calm pace once the
 // moment starts (startSim sets the clocks running).
 // Expression faces are gone from the display for now (the mood data
 // still ships in DATA for the better version later).
 const simRows=(l.sim||[]).map(p=>{
  const pav=DATA.avatars&&DATA.avatars[p.s]||"";
  return '<div class="simline"><span class="cuename">'+pav+" "+p.s+'.</span> '+
   '<span class="fillwrap"><span class="fillghost">'+esc(p.t)+'</span>'+
   '<span class="filltext">'+esc(p.t)+'</span></span></div>';}).join("");
 stage.innerHTML='<div class="cue">'+
  (c.sfx?"\\u{1F514} ":"")+
  (c.speaker?'<span class="cuename">'+av+" "+c.speaker+'.</span> ':"")+esc(c.say)+
  '<button id="ctxbtn">Full Script</button></div>'+
  '<div id="ctx"></div>'+
  '<div class="mine"><span class="cuename">'+myAv+" "+whoOf(l)+'.</span> '+
  (auto?"":'<span id="micdot" title="green: the mic can hear you"></span>')+
  '<span id="diff">'+mine+'</span>'+
  (l.sim?'<span class="simchip">\\u{1F5E3} Speak along with them</span>':"")+'</div>'+
  simRows+
  '<div id="verdict"></div>'+
  (auto?"":'<div id="hints"><button id="wordbtn">Next Word</button> <button id="linebtn">Line</button> <button id="gotbtn">\\u2713 Got it</button></div>')+
  // Fix-the-text-in-place, product only: the button exists when the
  // host app offers an edit hook. The cast site offers none — its text
  // answers to the printed page, not the practicing actor.
  (window.parent!==window&&parent.appEditLine
   ?'<button id="editbtn">\\u270F\\uFE0F Edit This Line</button>':"");
 const cb=document.getElementById("ctxbtn");
 // Full Script: the whole selected run, everyone's lines in order, with
 // the actor's lines gold and the current line boxed. Rebuilt from the
 // gaps, so nothing new ships in the file.
 if(cb)cb.onclick=()=>{const x=document.getElementById("ctx");
  if(x.style.display==="block"){x.style.display="none";return;}
  const head='<div style="text-align:right;position:sticky;top:0"><button id="fsclose">Close</button></div>';
  const open=h=>{x.innerHTML=head+h;x.style.display="block";
   document.getElementById("fsclose").onclick=()=>{x.style.display="none";};
   const now=x.querySelector(".fsnow");if(now)now.scrollIntoView({block:"center"});};
  // The clean copy of the whole play, in script order, directions and
  // headings included (Chris, 2026-11-05): one file per play, fetched
  // once. The gap rebuild is only the fallback for a page opened as a
  // file, where fetch cannot run.
  const fromScript=S=>{const cur=DATA.lines[queue[pos]];let h="";
   S.forEach(e=>{if(e.h){h+='<div class="fshead">'+esc(e.h)+'</div>';return;}
    let t=e.t;if(e.s&&t.toUpperCase().startsWith(e.s.toUpperCase()))t=t.slice(e.s.length);
    h+='<div class="fsline'+(MINE.has(e.s)?" fsmine":"")+(e.s?"":" fsdir")
     +(cur&&e.i===cur.i?" fsnow":"")+'">'+(e.s?'<b>'+esc(e.s)+'</b>':"")+esc(t)+'</div>';});
   return h;};
  const fromGaps=()=>{let h="";
   queue.forEach((qi,k)=>{const L=DATA.lines[qi];
    (L.gap||[]).forEach(g=>{h+='<div class="fsline">'+
     (g.t?'<b>'+esc(g.s)+'.</b> '+esc(g.t):"\\u{1F514} (sound)")+"</div>";});
    h+='<div class="fsline fsmine'+(k===pos?" fsnow":"")+'"><b>'+esc(whoOf(L))+'.</b> '+esc(L.say)+'</div>';
    (L.sim||[]).forEach(p=>{h+='<div class="fsline"><b>'+esc(p.s)+'.</b> '
     +esc(p.t)+' <i>(together)</i></div>';});});
   return h;};
  if(SCRIPT)open(fromScript(SCRIPT));
  else fetch(SCRIPT_URL).then(r=>r.ok?r.json():Promise.reject(r.status))
   .then(S=>{SCRIPT=S;open(fromScript(S));}).catch(()=>open(fromGaps()));};
 const wb=document.getElementById("wordbtn"),lb=document.getElementById("linebtn");
 if(wb)wb.onclick=()=>{noteHint("wb");const nxt=stage.querySelector("#diff .pending:not(.lit):not(.show)");
  if(nxt)nxt.classList.add("show");};
 if(lb)lb.onclick=()=>{noteHint("lb");
  stage.querySelectorAll("#diff .pending").forEach(s=>s.classList.add("show"));};
 // The mic will not catch everything (Russian, mumbles, loud rooms):
 // Got it is the actor vouching for themselves, and it credits the line
 // exactly as a spoken pass does (Chris, 2026-11-04): the check draws,
 // every word lights, the ears are wiped, and the run moves on. Without
 // the wipe the old transcript lit the whole line green the moment he
 // arrowed back to it, so a line could never be run a second time.
 const gb=document.getElementById("gotbtn");
 if(gb)gb.onclick=()=>{if(!running)return;
  noteDone(l,"g");hush();token++;freshEars();judged(l,l.say);};
 // Edit This Line: pause, swap the line for a textarea holding the
 // full stored text (directions included), save through the host app
 // so the fix lands in the book — cues, read-through, next sessions.
 const eb=document.getElementById("editbtn");
 if(eb)eb.onclick=()=>{
  if(running&&!paused)pause();
  judging=false;
  const wrap=stage.querySelector(".mine");
  wrap.style.display="none";eb.style.display="none";
  const ed=document.createElement("div");
  ed.innerHTML='<textarea id="edittext"></textarea>'+
   '<div><button class="primary" id="editsave">Save</button> '+
   '<button id="editcancel">Cancel</button></div>';
  wrap.after(ed);
  const ta=document.getElementById("edittext");
  ta.value=l.tx!==undefined?l.tx:l.say;ta.focus();
  const closeEd=()=>{ed.remove();wrap.style.display="";eb.style.display="";};
  document.getElementById("editcancel").onclick=closeEd;
  document.getElementById("editsave").onclick=()=>{
   const res=parent.appEditLine(l.i,ta.value.trim(),NAME);
   if(res){l.say=res.say;l.tx=res.tx;}
   closeEd();show(l,auto);
  };
 };
}
function lightUp(text){
 const l=DATA.lines[queue[pos]];
 const S=soundSets(heardWords(text,l?norm(l.say).split(" ").filter(w=>w):null));
 stage.querySelectorAll("#diff .pending").forEach(s=>{
  if(wordOk(s.dataset.w||s.textContent,S))s.classList.add("lit");});
}
const esc=s=>s.replace(/[&<>]/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;"}[c]));


const mode=document.getElementById("mode");
const whereEl=document.getElementById("where");
function setWhere(l){
 const v=scope.value;
 const label=v.startsWith("run:")?DATA.runs[+v.slice(4)].label:l.act;
 whereEl.textContent=(l.page?"p. "+l.page+" \\u00b7 ":"")+label
  +" \\u00b7 line "+(pos+1)+" of "+queue.length;
}
let token=0;
// ---- session notes (Chris, 2026-11-12: "live track all users for bug
// tests ... not super invasive") ----
// What a practice session DID, so bugs show without anyone reporting them:
// each line's outcome, how much of it the ears had caught, the hints used,
// and what the mic reported. Counts only: no sound, and no word anyone
// said. Nothing at load; one small send every 25 lines, on pause, at the
// end of a run and when the page is left. #notrack turns it off.
//
// A line is one row:
//  [script position, outcome, words in the line, % of the line the ears
//   had caught, words heard, seconds on the line, seconds listening,
//   Next Word taps, "next word" said, Line taps, "read my line",
//   "read their line",
//   then four waits in seconds, -1 where there was none to time:
//   line up to the cue voice starting, listening asked to the iPhone's mic
//   saying it is listening, listening asked to the first thing heard, and
//   the last change in what was heard to the line ending]
// The four waits (2026-11-30) are there because the notes could not say
// where an iPhone's extra seconds went: Harold's 1,790 lines on it ran
// about a second longer than the PC before each cue and a second and a
// half longer with the mic open on short lines, and a line that ran long
// could not be told from the actor stopping to think. Clock readings only.
// outcome: v passed by voice, q passed after a quiet beat (the last word
// not heard again), g Got it, n "next line", a arrow on, b arrow back. A line often finished by g or n with a high % is a gate that will
// not open; with 0% the mic was not hearing; a v with a low % let go early.
const TRACK=!/notrack/.test(location.hash)&&location.protocol!=="file:";
const SESS={v:1,id:new Date().toISOString().slice(0,19).replace(/[:T]/g,"-")
  +"-"+Math.random().toString(36).slice(2,8),
 page:NAME,build:"__BUILD__",ua:navigator.userAgent,hash:location.hash,
 ears:"",hold:0,mode:"",scope:"",runs:0,lines:[],err:{},restarts:0,ttsLost:0};
let sLine=null,sSent=0,sAt=0;
function noteErr(k){SESS.err[k]=(SESS.err[k]||0)+1;}
function noteLine(l){if(RUN)RUN.lAt=0;sLine={i:l.i,w:norm(l.say).split(" ").filter(w=>w).length,
 t:performance.now(),tj:0,wb:0,nw:0,lb:0,rm:0,rt:0,tv:0,tm:0,tf:0,tw:0,hx:""};}
function noteListen(){if(sLine&&!sLine.tj)sLine.tj=performance.now();
 if(RUN&&!RUN.lAt)RUN.lAt=performance.now();micMark();}
// the cue's voice began (only before the line is being listened to)
function noteVoice(){if(sLine&&!sLine.tv&&!sLine.tj)sLine.tv=performance.now();}
// the iPhone's mic says it is listening, for the first time this line
function noteMic(){if(sLine&&sLine.tj&&!sLine.tm)sLine.tm=performance.now();}
// what was heard changed; the words themselves stay on the page
function noteHeard(text){
 if(!sLine||!sLine.tj)return;
 const x=norm(text);if(!x||x===sLine.hx)return;
 sLine.hx=x;sLine.tw=performance.now();if(!sLine.tf)sLine.tf=sLine.tw;}
function noteHint(k){if(sLine)sLine[k]++;}
function noteDone(l,how){
 if(!sLine||!l||sLine.i!==l.i)return;
 const s=sLine,now=performance.now();sLine=null;
 runNote(l,how,s);
 let r=0,h=0;
 try{r=Math.round(100*grade(l.say,heard).r);
  h=norm(heard).split(" ").filter(w=>w).length;}catch(_){/**/}
 const sec=x=>Math.round((now-x)/100)/10;
 const gap=(a,b)=>a&&b?Math.round((b-a)/100)/10:-1;
 if(SESS.lines.length<1500)SESS.lines.push([s.i,how,s.w,r,h,sec(s.t),
  s.tj?sec(s.tj):-1,s.wb,s.nw,s.lb,s.rm,s.rt,
  gap(s.t,s.tv),gap(s.tj,s.tm),gap(s.tj,s.tf),gap(s.tw,now)]);
 if(SESS.lines.length-sSent>=25)sendSess(false);
}
function sendSess(last){
 if(!TRACK||(!SESS.lines.length&&!sLine))return;
 const now=Date.now();if(!last&&now-sAt<5000)return;
 sAt=now;sSent=SESS.lines.length;
 SESS.secs=Math.round(performance.now()/1000);
 SESS.dot=micchk.checked?1:0;
 SESS.open=sLine?[sLine.i,Math.round((performance.now()-sLine.t)/100)/10]:null;
 const body=JSON.stringify(SESS),url="/api/session?id="+SESS.id;
 try{if(last&&navigator.sendBeacon&&navigator.sendBeacon(url,body))return;
  fetch(url,{method:"POST",body,keepalive:true}).catch(()=>{});}catch(_){/**/}
}
window.addEventListener("pagehide",()=>sendSess(true));
// The together moment: partners speak WHILE the actor does. Their clips
// start, and every loaded text row reveals at the same pace, timed to
// the longest partner line. Judging (where wanted) is already on.
function startSim(l){
 if(!l.sim||!l.sim.length)return;
 const dur=Math.max(...l.sim.map(p=>1200+p.t.split(" ").length*430/1.3));
 stage.querySelectorAll(".filltext").forEach(el=>{
  el.style.animationDuration=dur+"ms";el.style.animationPlayState="running";});
 l.sim.forEach(p=>speak(p.t,1.3,p.s,()=>{},p.l));
}
function myTurn(l,t,auto){
 if(t!==token||!running)return;
 show(l,auto);
 if(auto){speak(l.say,1.3,whoOf(l),()=>{if(t===token&&running&&!paused)
   setTimeout(()=>{if(t===token&&running&&!paused){pos++;step();}},500);},l.l);
  startSim(l);}
 else{judging=true;noteListen();if(rec&&rec.listen)rec.listen();
  // With a mic, the partners wait for the actor's first word: the
  // actor leads the together moment. No mic, nothing to wait for.
  if(rec)simArmed=!!(l.sim&&l.sim.length);else startSim(l);
  my.textContent=rec?"":"No mic here: say it out loud anyway, then \\u25B6";}
}
function showGap(g){
 const av=g.s&&DATA.avatars&&DATA.avatars[g.s]||"";
 stage.innerHTML='<div class="cue">'+
  (g.x?"\\u{1F514} ":"")+
  (g.s?'<span class="cuename">'+av+" "+g.s+'.</span> ':"")+esc(g.t)+'</div>';
}
// ---- My Lines Only (Chris, 2026-11-16, from an actress in the cast who
// has learned lines the old way for years) ----
// A first-learning pass: every one of the actor's lines read aloud in
// order, and between them a beat where someone else speaks, never their
// words. The beat is one soft tap (beat(), below), then any sound cue that
// falls there (the doorbell before "Security"). It was the name of whoever
// speaks last before the line, said aloud; he took the words out
// 2026-11-19 ("anything is better than more words and the names"). The
// name still shows on the screen. Nothing is asked of the actor, so no mic
// is opened and nothing is judged: it can run in a pocket or a car.
function showMine(l,who,bell,now){
 const av=who&&DATA.avatars&&DATA.avatars[who]||"";
 const myAv=(DATA.avatars&&DATA.avatars[whoOf(l)])||"";
 stage.innerHTML='<div class="cue">'+(bell?"\\u{1F514} ":"")+
  (who?'<span class="cuename">'+av+" "+who+'.</span>':"")+'</div>'+
  (now?'<div class="mine"><span class="cuename">'+myAv+" "+whoOf(l)+'.</span> '+esc(l.say)+'</div>':"");
}
function playMine(l,t){
 if(t!==token||!running||paused)return;
 const live=()=>t===token&&running&&!paused;
 const gap=l.gap||[];
 // The last speech before the line that has a speaker, and every sound
 // from there to the line (a sound may sit in a direction after it).
 let k=gap.length-1;while(k>0&&!gap[k].s)k--;
 const who=(gap[k]&&gap[k].s)||l.cue.speaker||"";
 const bells=gap.slice(Math.max(0,k)).map(g=>g.x).filter(x=>x);
 if(!bells.length&&l.cue.sfx)bells.push(l.cue.sfx);
 showMine(l,who,bells.length,false);
 const line=()=>{if(!live())return;showMine(l,who,bells.length,true);
  speak(l.say,1.3,whoOf(l),()=>{if(live())setTimeout(()=>{if(live()){pos++;step();}},500);},l.l);};
 const ring=n=>{if(!live())return;
  if(n>=bells.length){setTimeout(line,250);return;}
  setTimeout(()=>ring(n+1),playSfx(bells[n])||300);};
 // A breath, the tap, then whatever sounds fall there, then the line.
 setTimeout(()=>{if(live())setTimeout(()=>ring(0),beat()||300);},350);
}
function playGap(l,k,t,auto){
 if(t!==token||!running||paused)return;
 const gap=l.gap||[];
 if(k>=gap.length){myTurn(l,t,auto);return;}
 const g=gap[k];
 showGap(g);
 const wait=playSfx(g.x);
 setTimeout(()=>{if(t!==token||!running||paused)return;
  speak(!auto&&k===gap.length-1?cueSaid(g.t,g.x):g.t,g.p,g.s,()=>playGap(l,k+1,t,auto),g.l);},wait);
}
// ---- the run report (Chris, 2026-11-17) ----
// When a run ends, beside Run It Back: how it went, and which lines to work
// on. A "session" is one run of what the scene menu holds (Act I Run 1).
// Everything here is worked out in the page from the run just finished and
// goes nowhere; only the last score for each set is kept, in this browser,
// to show beside the next one.
//
// What counts, by his word:
//  - % of words right: every word of every line the run reached, lit or
//    not when the line was left. A word of one or two letters is never
//    counted against anyone ("100% for all 2 letter words": the ears drop
//    those often).
//  - total time: Start to the end of the set, the page reading the other
//    parts included, pauses left out. "On your lines" is the part of it
//    spent on the actor's own lines: the wait and the delivery (his ask,
//    2026-11-17).
//  - skipped: Got it, "next line", or the arrow on. A skipped line counts
//    as far as it was heard: the words green when it was left. (For a few
//    hours on 2026-11-17 Got it scored the line in full; with personal
//    bests that let a run of Got its set a record, so he took it back:
//    "just take their most recent % green words".)
//  - next words asked: the button and the phrase said aloud.
// A line run more than once counts as its last go; one stepped back off
// (arrow back) is not counted until it comes round again.
// ---- personal bests (Chris, 2026-11-17) ----
// The best full run of each set, per person. The site keeps them against
// the sign-in (/api/bests in _worker.js: a scramble of the email, never the
// email), so they follow the actor across devices with nothing to do; a
// copy sits in this browser so the report can mark a record the instant a
// run ends, and still can when the site cannot be reached. The two are
// merged, the better of each kept.
//   pct: best % of words right. mine: fewest seconds on their own lines AT
//   that score. (clean: a lines-clean count, taken out for now; sent as 0.)
// A set is the scene menu's pick, the way of practising and the number of
// lines in it, so a set that is ever cut differently starts fresh.
// A fresh start after three months (Chris, 2026-11-17): bests whose last
// full run on this page is more than 90 days old are dropped, here and on
// the site, so a repeat of the play starts a new tracking point.
const PAGEKEY=(location.pathname.split("/").pop()||"").split(".")[0]||NAME;
// Where the bests are kept besides this browser; "" for nowhere. The cast
// site keeps them against the Access sign-in. The public app's sign-in
// build points this at its own store (build_deck.py).
const BESTS_URL=TRACK?"/api/bests?page="+PAGEKEY:"";
const BKEY="bests:"+PAGEKEY,BFRESH=90*86400000;
let BESTS={},bSeen=0;
try{bSeen=+localStorage.getItem(BKEY+":seen")||0;
 BESTS=bSeen&&Date.now()-bSeen>BFRESH?{}:JSON.parse(localStorage.getItem(BKEY)||"{}")||{};}catch(_){BESTS={};}
function bestKeep(seen){if(seen>bSeen)bSeen=seen;
 try{localStorage.setItem(BKEY,JSON.stringify(BESTS));
  if(bSeen)localStorage.setItem(BKEY+":seen",String(bSeen));}catch(_){/**/}}
function bestTake(j){
 const sets=j&&j.sets;
 if(!sets)return;
 for(const k in sets){const a=BESTS[k],b=sets[k];
  if(!b||typeof b.pct!=="number")continue;
  if(!a){BESTS[k]=b;continue;}
  const top=b.pct>a.pct||(b.pct===a.pct&&b.mine<a.mine)?b:a;
  BESTS[k]={pct:top.pct,mine:top.mine,clean:Math.max(a.clean||0,b.clean||0),of:top.of,
   runs:Math.max(a.runs||0,b.runs||0),at:top.at};}
 bestKeep(+j.seen||0);
}
if(BESTS_URL)fetch(BESTS_URL).then(r=>r.ok?r.json():null)
 .then(j=>{if(j)bestTake(j);}).catch(()=>{});
// One finished run against the best so far. Answers what to mark on the
// score and the time: "new", "tie" (matched: still worth
// a good word, his call), "first", or "" with the best to show beside it.
function bestRun(set,now,more){
 const old=BESTS[set],m={p:"",t:"",c:"",old};
 if(!old){m.p="first";BESTS[set]=now;}
 else{
  if(now.pct>old.pct)m.p="new";else if(now.pct===old.pct)m.p="tie";
  if(now.pct===old.pct){if(now.mine<old.mine)m.t="new";else if(now.mine===old.mine)m.t="tie";}
  if(now.clean>(old.clean||0))m.c="new";
  const top=now.pct>old.pct||(now.pct===old.pct&&now.mine<old.mine)?now:old;
  BESTS[set]={pct:top.pct,mine:top.mine,clean:Math.max(old.clean||0,now.clean),of:now.of,
   runs:(old.runs||0)+1,at:top.at};}
 bestKeep(Date.now());
 // `more` rides along for a store that keeps a log of runs (the public
 // app's); the cast site's store reads only the five it knows.
 if(BESTS_URL)fetch(BESTS_URL,{method:"POST",keepalive:true,
  body:JSON.stringify(Object.assign({set,pct:now.pct,mine:now.mine,clean:now.clean,of:now.of},more||{}))})
  .then(r=>r.ok?r.json():null).then(j=>{if(j)bestTake(j);}).catch(()=>{});
 return m;
}
let RUN=null;
const freeWord=w=>w.replace(/[^a-z0-9]/g,"").length<=2;
const SKIPS="gna";
function runWake(){if(RUN&&RUN.pAt){RUN.idle+=performance.now()-RUN.pAt;RUN.pAt=0;}}
// Time on the actor's own lines: from the moment the page starts waiting
// for a line to the moment it is left, every go at it, pauses left out.
function runEar(){if(RUN&&RUN.lAt){RUN.mine+=performance.now()-RUN.lAt;RUN.lAt=0;}}
function runNote(l,how,s){
 if(!RUN)return;
 runEar();
 const k=queue[pos];
 if(DATA.lines[k]!==l)return;
 RUN.nw+=s.wb+s.nw;RUN.help+=s.lb+s.rm;
 if(how==="b")return;
 let marks=[];try{marks=grade(l.say,heard).marks;}catch(_){/**/}
 const old=RUN.rows.get(k);
 RUN.rows.set(k,{k,how,marks,n:marks.length,
  hit:marks.filter(m=>m.ok||freeWord(m.w)).length,
  ask:(old?old.ask:0)+s.wb+s.nw,help:(old?old.help:0)+s.lb+s.rm});
}
function runTime(ms){const t=Math.max(0,Math.round(ms/1000));
 return Math.floor(t/60)+":"+String(t%60).padStart(2,"0");}
// A line as printed, the words that were not heard underlined. The marks
// are per spoken word and the print is per token ("head-porter" is two
// words), so the tokens are walked against the marks; if the two ever
// disagree the plain words are shown instead.
function runLine(r){
 const l=DATA.lines[r.k],miss=m=>!m.ok&&!freeWord(m.w);
 let j=0,fits=true;
 const out=l.say.split(" ").filter(x=>x).map(tk=>{
  const n=norm(tk).split(" ").filter(w=>w).length;let bad=false;
  for(let q=0;q<n;q++){const m=r.marks[j++];if(!m){fits=false;break;}if(miss(m))bad=true;}
  return bad?'<span class="rmiss">'+esc(tk)+'</span>':esc(tk);});
 if(fits&&j===r.marks.length)return out.join(" ");
 return r.marks.map(m=>miss(m)?'<span class="rmiss">'+esc(m.w)+'</span>':esc(m.w)).join(" ");
}
// The next pick of the same kind in the scene menu: a run leads to the
// next run, an act to the next act, the whole play to nothing.
function nextScope(){
 if(TEST)return null;
 const o=[...scope.options],kind=scope.value.split(":")[0];
 if(kind==="all")return null;
 for(let j=scope.selectedIndex+1;j<o.length;j++)if(o[j].value.split(":")[0]===kind)return o[j];
 return null;
}
function showReport(what){
 runWake();runEar();
 const R=RUN,rows=R?[...R.rows.values()]:[];
 const stat=(big,small,how,rib,sub)=>'<div class="rstat'+(how==="new"?" rnew":how==="tie"?" rtie":"")+'">'
  +(rib?'<i class="rrib">'+rib+'</i>':"")+'<b>'+big+'</b><span>'+small+'</span>'
  +(sub?'<em>'+sub+'</em>':"")+'</div>';
 let h='<div id="verdict">\\u{1F389}</div><div class="mine">'+what+'</div>';
 const nx=nextScope();
 const btns='<div style="margin:.9rem 0 .5rem"><button class="primary" id="runbackbtn">\\u21BA Run It Back</button>'
  +(nx?' <button id="rnextbtn">Next set of Lines \\u2192</button>':"")+'</div>';
 let all=[],placed=false;
 if(R){
  const time=runTime(performance.now()-R.t0-R.idle);
  h+='<div id="report">';
  if(rows.length&&R.mic){
   const tot=rows.reduce((a,r)=>a+r.n,0),hit=rows.reduce((a,r)=>a+r.hit,0);
   const pct=tot?Math.round(100*hit/tot):0;
   const skipped=rows.filter(r=>SKIPS.includes(r.how)).length;
   // No "lines clean" count (Chris, 2026-11-17: taken out "for now"; every
   // word with no hint and no skip "isnt tracking correctly", and 75% or
   // better "wouldve still not counted several of my comfortable lines").
   // The bests still carry the field, always 0, so nothing stale builds up
   // and the store's shape need not change if a count comes back.
   const clean=0;
   // A full run only: one started part way (from a link below) is no
   // record and no "last time".
   const full=!R.part&&rows.length===queue.length&&!TEST;
   const secs=Math.round(R.mine/1000);
   const B=full?bestRun(scope.value+"|"+mode.value+"|"+queue.length,
    {pct,mine:secs,clean,of:rows.length,runs:1,at:new Date().toISOString().slice(0,10)},
    {secs:Math.round((performance.now()-R.t0-R.idle)/1000),skips:skipped,asks:R.nw}):{p:"",t:"",c:""};
   const o=B.old;
   h+='<div class="rstats">'
    +stat(pct+"%","of your words right",B.p,
      B.p==="new"?"\\u2605 New best":B.p==="tie"?"Matches your best":B.p==="first"?"First score here":"",
      B.p==="new"?"was "+o.pct+"%":o&&B.p===""?"best "+o.pct+"%":"")
    +stat(time,"total time")
    +stat(runTime(R.mine),"on your lines",B.t,
      B.t==="new"?"\\u2605 Best time":B.t==="tie"?"Matches your best":"",
      // Under the best score a faster time is no record: say what the
      // best time was scored at, so a quicker, lower run reads right.
      B.t==="new"?"was "+runTime(o.mine*1000):o&&B.t===""&&B.p!=="new"
       ?"best "+runTime(o.mine*1000)+(B.p===""?" at "+o.pct+"%":""):"")
    +stat(skipped,skipped===1?"line skipped":"lines skipped")
    +stat(R.nw,R.nw===1?"next word asked":"next words asked")
    +(R.help?stat(R.help,"whole line shown or read"):"")+'</div>';
   // The last score for this same set and way of practising, this browser
   // only.
   if(full){const key="rep:"+NAME+":"+scope.value+":"+mode.value;
    try{const was=localStorage.getItem(key);
     if(was!==null&&was!=="")h+='<div class="rnote">Last time on this set: '+(+was)+'%'
      +(pct>+was?", up "+(pct-was)+".":pct<+was?", down "+(was-pct)+".":", the same.")+'</div>';
     localStorage.setItem(key,String(pct));}catch(_){/**/}}
   // The lines (Chris, 2026-11-17): the two roughest first, then EVERY
   // line of the run in the order it is spoken, right or not, so reading
   // the report is one more pass through the part in sequence ("one more
   // instance of seeing all of their presented lines in the order theyre
   // presented"). It was the least accurate first, three shown. The
   // buttons sit above the lists now, so a long set does not bury them.
   // Twenty lines show at once; a longer set opens with Show all.
   h+=btns;placed=true;
   const bad=rows.filter(r=>r.n&&r.hit<r.n).sort((a,b)=>a.hit/a.n-b.hit/b.n||a.k-b.k);
   all=rows.filter(r=>r.n).sort((a,b)=>a.k-b.k);
   const one=r=>{const l=DATA.lines[r.k];
    return '<div class="rline'+(r.hit===r.n?" rok":"")+'"><div class="rhead"><b>'+Math.round(100*r.hit/r.n)+'%</b>'
     +(l.page?'<span>p. '+l.page+'</span>':"")
     +(SKIPS.includes(r.how)?'<span class="rtag">skipped</span>':"")
     +(r.ask?'<span class="rtag">'+r.ask+(r.ask===1?" word asked":" words asked")+'</span>':"")
     +'<a class="rgo" data-k="'+r.k+'">practice from here \\u2192</a></div>'
     +'<div class="rtext">'+runLine(r)+'</div></div>';};
   h+='<div class="rhd">Roughest lines</div>'
    +(bad.length?bad.slice(0,2).map(one).join("")
      :'<div class="rnote">None. Every word of every line was heard.</div>')
    +'<div class="rhd">Your lines, in order</div>'
    +'<div class="rnote">Underlined words were not heard. Words of one or two letters are never counted against you.</div>'
    +all.slice(0,20).map(one).join("");
   if(all.length>20)h+='<div id="rmore" style="display:none">'+all.slice(20).map(one).join("")+'</div>'
    +'<button id="rmorebtn">Show all '+all.length+' \\u25BE</button>';
  }else{
   h+='<div class="rstats">'+stat(time,"total time")+(rows.length?stat(runTime(R.mine),"on your lines"):"")+'</div>';
   if(rows.length)h+='<div class="rnote">The mic heard nothing this run, so there is no score to show.</div>';
  }
  h+='</div>';
 }
 // Room at the bottom: the two pills fixed to the bottom of the screen
 // would otherwise sit on the last thing in a long report.
 if(!placed)h+=btns;
 h+='<div style="height:6rem"></div>';
 stage.innerHTML=h;
 const mb=document.getElementById("rmorebtn");
 if(mb)mb.onclick=()=>{const x=document.getElementById("rmore"),open=x.style.display==="none";
  x.style.display=open?"":"none";
  mb.textContent=open?"Show fewer \\u25B4":"Show all "+all.length+" \\u25BE";};
 // Straight to one line: the same set, started at that line.
 stage.querySelectorAll(".rgo").forEach(a=>{a.onclick=()=>start(currentSet(),+a.dataset.k);});
 // The next pick is only chosen; they press Start themselves.
 const nb=document.getElementById("rnextbtn");
 if(nb)nb.onclick=()=>{scope.value=nx.value;buildStartAt();stage.innerHTML="";whereEl.textContent="";
  my.textContent="\\u{1F34D} Press Start to run this selection.";
  try{window.scrollTo(0,0);}catch(_){/**/}};
}
function step(){
 if(!running||paused)return;
 if(pos>=queue.length){
  const v=scope.value;
  const what=v.startsWith("act:")?v.slice(4)+" complete!"
   :v.startsWith("run:")?"Scene complete!":"That's the whole play!";
  showReport(what);
  whereEl.textContent="";my.textContent="";stop();
  document.getElementById("runbackbtn").onclick=()=>start(currentSet(),startKey());
  return;}
 const t=++token;
 const l=DATA.lines[queue[pos]];heard="";kept="";simArmed=false;
 setWhere(l);
 mlog("line "+(pos+1)+" of "+queue.length+" up");
 if(mode.value!=="listen"&&mode.value!=="mine")noteLine(l);
 if(mode.value==="mine"){playMine(l,t);}
 else if(SPEED()){
  // Speed mode: the cue is only shown, nothing is spoken, and the ears
  // are never cut, so the line can be said the moment the cue is read.
  show(l,false);
  const on=()=>{if(t!==token||!running||paused)return;
   judging=true;noteListen();
   if(rec)simArmed=!!(l.sim&&l.sim.length);else startSim(l);
   my.textContent=rec?"":"No mic here: say it out loud anyway, then \\u25B6";};
  // An iPhone with no listen open (the start of a run, or after a pause)
  // opens one the way it does after a listen ends by itself: behind a
  // phrase said at no volume. The first build said the word "Go" aloud
  // here, because an iPhone listen opens most reliably straight after a
  // real spoken phrase; taken out the same day (2026-12-11, his report
  // from an iPhone: "it is trying to read the lines all it has to do is
  // present the text"). This mode makes no voice at all.
  const open=earsNext();on();
  if(!open&&t===token&&running&&!paused&&rec&&rec.listen)rec.listen();
 }
 else if(mode.value==="drill"||mode.value==="quiz"){
  show(l,false);
  const wait=playSfx(l.cue.sfx);
  setTimeout(()=>{if(t!==token||!running||paused)return;
   speak(cueSaid(l.cue.say,l.cue.sfx),l.cue.pace,l.cue.speaker,()=>{if(t!==token||!running||paused)return;
    judging=true;noteListen();if(rec&&rec.listen)rec.listen();
    if(rec)simArmed=!!(l.sim&&l.sim.length);else startSim(l);
    my.textContent=rec?"":"No mic here: say it out loud anyway, then \\u25B6";},l.cue.l);},wait);
 }else{
  // Never perform more than the last stretch before their line: a
  // character who enters late would otherwise sit through half the play.
  playGap(l,Math.max(0,(l.gap||[]).length-8),t,mode.value==="listen");
 }
}

let nailT=0;
// ---- the "line landed" chime ----
// A short mp3 carried in the page, decoded once inside the Start tap (the
// same tap that wakes the effects engine) and played through that engine,
// so a phone needs no second tap for it. #nochime on the address turns it
// off without a new build.
const CHIME_MP3="__CHIME__",CHIME_ON=!/nochime/.test(location.hash);
let chimeBuf=null;
function loadChime(){
 if(chimeBuf||!AC||!CHIME_ON)return;
 try{const s=atob(CHIME_MP3),a=new Uint8Array(s.length);
  for(let i=0;i<s.length;i++)a[i]=s.charCodeAt(i);
  AC.decodeAudioData(a.buffer,b=>{chimeBuf=b;},()=>{});}catch(_){/**/}
}
// The beat of My Lines Only: a second short mp3, carried and played the
// same way. Answers how long to wait for it, 0 if it could not play.
const BEAT_MP3="__BEAT__";
let beatBuf=null;
function loadBeat(){
 if(beatBuf||!AC)return;
 try{const s=atob(BEAT_MP3),a=new Uint8Array(s.length);
  for(let i=0;i<s.length;i++)a[i]=s.charCodeAt(i);
  AC.decodeAudioData(a.buffer,b=>{beatBuf=b;},()=>{});}catch(_){/**/}
}
function beat(){
 if(!AC||!beatBuf)return 0;
 try{const s=AC.createBufferSource(),g=AC.createGain();
  g.gain.value=.7;s.buffer=beatBuf;
  s.connect(g).connect(AC.destination);s.start();mlog("beat");return 520;}catch(_){return 0;}
}
function chime(){
 if(!AC||!chimeBuf)return;
 try{const s=AC.createBufferSource(),g=AC.createGain();
  g.gain.value=.55;s.buffer=chimeBuf;
  s.connect(g).connect(AC.destination);s.start();mlog("chime");}catch(_){/**/}
}
function judged(l,text){
 judging=false;const g=grade(l.say,text);
 // The check floats OVER the run: the next line starts underneath it
 // immediately, and it draws, lingers a beat, and fades on its own.
 // The chime is for every line that passes (Chris, 2026-11-17: it "doesnt
 // trigger when completing a line"). It used to sit with the check, at 90%
 // of the words caught, while a line moves on at 55%: his session notes
 // had 685 of 1,713 voice passes moving on in silence, and nine of
 // Harold's lines never once reaching it. The drawn check keeps its 90%.
 // Speed mode on an iPhone: its listen is still open here, and a sound
 // played under an open listen has not been tried on a phone, so the
 // chime waits for #speedchime on the address.
 if(!(SPEED()&&rec&&rec.listen&&!SPEEDCHIME))chime();
 if(g.nailed){
  const fx=document.getElementById("nailfx");
  fx.innerHTML='<svg viewBox="0 0 52 52">'+
   '<circle class="ccirc" cx="26" cy="26" r="24"/>'+
   '<path class="cmark" d="M15 27l8 8 15-16"/></svg>';
  clearTimeout(nailT);
  nailT=setTimeout(()=>{fx.innerHTML="";},950);
 }
 // Only the words they landed light up. A missed word stays a blank
 // slot rather than a red spoiler: hints are given when asked for,
 // never as a punishment.
 lightUp(text);
 my.textContent="";
 const t=token;
 // No beat at all (Chris's call): the next cue starts the moment the
 // line lands. The check draws while it talks; the left arrow is the
 // way back when a line deserves another pass.
 const go=()=>{if(t===token&&running&&!paused){pos++;step();}};
 // iPhone only: the listen that just heard the line is left to end by
 // itself before the next cue speaks (see iosEars). Everywhere else the
 // run still never waits.
 if(rec&&rec.settle)rec.settle(go);else setTimeout(go,0);
}

function lev(a,b){if(a===b)return 0;let p=[...Array(b.length+1).keys()];
 for(let i=1;i<=a.length;i++){const c=[i];
  for(let j=1;j<=b.length;j++)c.push(Math.min(p[j]+1,c[j-1]+1,p[j-1]+(a[i-1]!==b[j-1])));
  p=c;}return p[b.length];}
// The words that belong to a line's ENDING alone: of its last fifth (six
// words at least, the last word left out), the ones the line has not used
// before that stretch begins. Worked out once a line.
function endZone(l,E){
 if(l._z&&l._zs===l.say)return l._z;
 const s=Math.max(0,E.length-1-Math.max(6,Math.ceil(E.length*.2)));
 const B=soundSets(E.slice(0,s));
 l._zs=l.say;
 return l._z=[...new Set(E.slice(s,E.length-1))].filter(w=>!wordOk(w,B));
}
// Set by doneEnough when a line is all green but its repeated last word
// has not been heard again: heardNow then passes it after a quiet beat.
let greenWait=false,greenT=0;
function doneEnough(l){
 const E=norm(l.say).split(" ").filter(w=>w.replace(/'/g,""));
 if(!E.length)return true;
 // As in grade(): a filler the line itself holds is kept.
 const own=new Set(E);
 const H=heardWords(heard,E,own);
 if(!H.length)return false;
 const S=soundSets(H);
 const hit=E.filter(w=>wordOk(w,S)).length;
 const last=canon(E[E.length-1]);
 const tol=LOOSE.has(last)?(last.length>=6?2:1):(last.length>=5?1:0);
 // The sound key is letters only, so a number has none: "1981" and "7"
 // both came out empty and so "matched", and "...in seven years' time. In
 // 1981." passed at "7 years" (Chris, 2026-11-12). A last word with no
 // sound key is matched by its own spelling alone.
 const lk=pkey(last);
 const like=h=>h===last||(tol&&lev(h,last)<=tol)||(last.length>2&&lk&&pkey(h)===lk)
  ||!!(ALIAS[last]&&ALIAS[last].includes(h));
 // Has the last word been heard AGAIN, after its latest earlier copy?
 // True when the line holds no earlier copy at all.
 const saidAgain=()=>{
  let j=-1;
  for(let i=E.length-2;i>=0;i--)if(like(canon(E[i]))){j=i;break;}
  if(j<0)return true;
  const HC=H.map(canon);
  if(HC.filter(like).length>=E.filter(w=>like(canon(w))).length)return true;
  const B=soundSets(E.slice(0,j+1));
  const U=[...new Set(E.slice(j+1,E.length-1))].filter(w=>!wordOk(w,B));
  if(!U.length)return false;
  let p=-1,q=-1;
  for(let i=H.length-1;i>=0;i--){
   if(p<0&&like(HC[i]))p=i;
   if(q<0){const one=soundSets([H[i]]);if(U.some(w=>wordOk(w,one)))q=i;}
   if(p>=0&&q>=0)break;}
  return q>=0&&p>q;};
 // Every word landed: the display shows all green, so the gate opens.
 // No last-word ceremony when there is nothing left to say.
 if(hit===E.length){
  // Unless the last word ALSO comes earlier in the line (Chris,
  // 2026-11-12: "we give credit for the final word without it being said
  // again at the end"). One "Lennox" lights both, so "Lennox? Who's
  // Lennox?" went green, and passed, a word early. Then the last word has
  // to be heard AGAIN: after a word that only the stretch between its
  // earlier copy and the end holds, or, where that stretch has no word of
  // its own, as many times as the line holds it. If it is not, the line
  // WAITS rather than refuses: heardNow passes it once nothing new has
  // been heard for a beat (greenWait), so a copy the mic missed costs a
  // pause and never a freeze, which is what sank the earlier tries.
  if(saidAgain())return true;
  greenWait=true;return false;
 }
 // Below 100%: advance only when the word JUST spoken is the line's
 // final word (off-by-a-letter allowed on longer words). Matching
 // anywhere in the transcript let a mid-line stall advance the run the
 // moment an earlier word resembled the ending.
 const tail=H.tail.map(canon),last2=H.last2.map(canon);
 let endsRight=tail.some(like);
 // A flagged final word may also arrive split in two ("to varish").
 if(!endsRight&&LOOSE.has(last)&&last2.length===2)
  endsRight=lev(last2.join(""),last)<=tol;
 // A number that ends the line (2026-11-30): said any of its ways, among
 // the last few words heard (see numForms).
 const lastRaw=E[E.length-1];
 if(!endsRight&&/^[0-9]/.test(lastRaw.replace(/'/g,"")))
  endsRight=wordOk(lastRaw,soundSets(H.ntail||[]));
 if(!endsRight)return false;
 // A repeated word must not end the line early: "WE will get it ...
 // what is it?" says "it" at word four. The ending only counts once
 // most of the line is behind them. Three words or fewer are exempt.
 if(E.length<=3)return true;
 // The ending only counts NEAR THE END (Chris, 2026-11-12, working his
 // monologues slowly on the PC: "the words seem to just auto confirm me to
 // next line with minimal words said"). His own session notes showed why:
 // the 66-word door speech passed with 42 words heard at 74%, and the
 // Cruising speech with 251 words heard for its 57. Working a speech he
 // repeats phrases and says words that are not in it; the count below
 // lights every copy of a word, so the line reads 55% well before half
 // way; and from then on ANY word like the last one opened the gate. So
 // the words that belong to the ending alone (endZone: the last fifth of
 // the line) must have been heard: one of them, or two when it has seven
 // or more. A line whose ending has fewer than three words of its own is
 // judged as before.
 const Z=endZone(l,E);
 if(Z.length>=3&&Z.filter(w=>wordOk(w,S)).length<(Z.length>=7?2:1))return false;
 // A last word that ALSO comes earlier in the line (Chris, 2026-11-12:
 // "...did you? ... will you?" let go at the first "you", ten words into
 // twenty-three; "a machine ... a machine" at the first "machine"). The
 // count above is no guard there: it lights every copy of a word at once,
 // so half a line can read as 55%. So: take the latest earlier copy that
 // still has three or more words after it which the line has not used
 // before. Two of those words must have been heard; or, failing that, the
 // last word must have been heard as many times as the line holds it.
 // Deliberately loose (his order: sooner move on falsely than freeze on a
 // line said right). A copy with fewer than three new words after it is
 // left alone: an early pass there skips a word or two at most. The
 // numbers from replaying every line of the three plays are in the commit.
 for(let i=E.length-2;i>=0;i--){
  if(!like(canon(E[i])))continue;
  const B=soundSets(E.slice(0,i+1));
  const U=[...new Set(E.slice(i+1,E.length-1))].filter(w=>!wordOk(w,B));
  if(U.length<3)continue;
  if(U.filter(w=>wordOk(w,S)).length<2){
   const tot=E.filter(w=>like(canon(w))).length;
   const got=H.filter(w=>like(canon(w))).length;
   if(got<tot)return false;}
  break;
 }
 if(hit/E.length<.55)return false;
 // Enough of the line, and it ends on the last word: but if that word has
 // an earlier copy and has not been heard again since, this may be the
 // earlier copy. Wait as the all-green case does, and pass on a quiet beat.
 if(!saidAgain()){greenWait=true;return false;}
 return true;
}

// ---- tidy running view (Chris, 2026-12-02) ----
// "after we hit start all of those boxes go away visually and are replaced
// with a button that lets us choose a new place to start or category ...
// alleviate some clutter ... but still have the options to change their
// setup on the fly". While a run is on, the scene, mode and start-at boxes,
// the mic-dot box and the line of help above them fold into one button
// that names what is running. Tapping it brings the boxes back over the
// run, tapping it again puts them away. Picking a new start line goes
// there and folds again; picking a new scene or mode halts the run as it
// always did, which brings every box back with Start. A test link has
// chosen its own setup, so it is left as it was.
//
// The menu (2026-12-09, his ask: "condense all the buttons to a small
// (possibly expandable) menu ... gather all the buttons and throw them
// under the place where we put the page number, line number"). While a run
// is on, the top of the page holds nothing but the title: the arrows sit
// under the page and line number beside one small Menu button, and behind
// it are the setup button and its boxes, Dark screen, Full Script, the
// report link and the way back. The line's own buttons (Next Word, Line,
// Got it) and pause stay where they were. Each button is the same element
// it always was, moved there at Start and put back where it came from when
// the run ends, so the page before Start is unchanged.
const setupbtn=document.getElementById("setupbtn");
const menubtn=document.getElementById("menubtn"),menupanel=document.getElementById("menupanel");
let setupOpen=false,menuHome=null;
function menuSet(open){document.body.classList.toggle("menuopen",!!open);
 menubtn.innerHTML=open?"&#9776; Close":"&#9776; Menu";}
menubtn.onclick=()=>menuSet(!document.body.classList.contains("menuopen"));
document.getElementById("fsbtn").onclick=()=>{
 const b=document.getElementById("ctxbtn");if(b){menuSet(false);b.click();}};
function menuGather(){
 if(menuHome)return;menuHome=[];
 const take=(el,to,before)=>{if(!el)return;
  const m=document.createComment("");el.before(m);menuHome.push([el,m]);
  to.insertBefore(el,before||null);};
 take(prevbtn.parentNode,document.getElementById("menurow"),menubtn);
 const back=document.getElementById("backbtn");
 [setupbtn,scope,mode,startat,document.getElementById("micwrap"),
  document.getElementById("darkbtn"),document.getElementById("fsbtn"),
  document.querySelector("#backbtn+a"),back].forEach(el=>take(el,menupanel));
}
function menuScatter(){
 if(!menuHome)return;
 menuHome.forEach(([el,m])=>{m.after(el);m.remove();});menuHome=null;
 menupanel.appendChild(document.getElementById("fsbtn"));menuSet(false);
}
function tidy(){
 const on=running&&!TEST,B=document.body;
 B.classList.toggle("runon",on);B.classList.toggle("tidy",on&&!setupOpen);
 if(on)menuGather();else menuScatter();
 if(!on)return;
 const pick=s=>{const o=s.options[s.selectedIndex];
  return o?o.textContent.replace(/\\s*\\([^)]*\\)\\s*$/,""):"";};
 setupbtn.textContent=setupOpen?"\\u25B4 Hide these"
  :pick(scope)+" \\u00b7 "+pick(mode)+" \\u00b7 Change \\u25BE";
}
setupbtn.onclick=()=>{setupOpen=!setupOpen;tidy();};
// ---- the silent switch, on an iPhone: TRIED AND TAKEN OUT, 2026-12-02 ----
// With the switch on the side set to silent, an iPhone plays nothing from
// the page's speaking voice. Safari lets a page say what kind of sound it
// makes (navigator.audioSession.type), and "playback" is the kind the
// switch does not silence for music and video. Both kinds were tried on his
// iPhone (iOS 27.2) behind test links, set inside the Start tap:
//  "playback" (miclog/t-silentplay-2026-12-02T17-03-23): the phone took the
//   setting and the voice reported starting and ending as normal, but he
//   heard no cue, and the mic opened and wrote nothing for 25-30 s a line.
//  "play-and-record" (miclog/t-silentrec-2026-12-02T17-04-47): he heard no
//   cue, and the voice never reported its end on line 1.
// So the setting does not reach the speaking voice, and it harms the ears.
// Do not try this again. Only a sound FILE played by the page is let past
// the switch, which would mean every cue as a recorded clip (the parked
// Real voices).
function start(q,at){
 queue=q||currentSet();if(!queue.length){my.textContent="Nothing in that run.";return;}
 // Quiz challenge: same drill, but the cue lines come at you in a
 // random order every run (Fisher-Yates).
 if(mode.value==="quiz"){queue=[...queue];
  for(let i=queue.length-1;i>0;i--){const j=Math.floor(Math.random()*(i+1));
   [queue[i],queue[j]]=[queue[j],queue[i]];}}
 // `at`: start at one line of the set (the report's "practice from here").
 pos=at===undefined?0:Math.max(0,queue.indexOf(at));running=true;paused=false;
 RUN={t0:performance.now(),idle:0,pAt:0,rows:new Map(),mic:false,nw:0,help:0,mine:0,lAt:0,part:pos>0};
 pausebtn.textContent="\\u23F8";pausebtn.title="pause";
 startbtn.style.display="none";pausebtn.style.display="";
 prevbtn.style.display="";nextbtn.style.display="";
 setupOpen=false;menuSet(false);tidy();
 // Phones only let audio begin inside a real tap: wake the effects
 // engine and the speech engine here, while this IS a real tap.
 if(!AC)AC=new (window.AudioContext||window.webkitAudioContext)();
 if(AC.state==="suspended")AC.resume();
 loadChime();loadBeat();
 try{const u=new SpeechSynthesisUtterance(" ");u.volume=0;speechSynthesis.speak(u);}catch(_){/**/}
 if(HOLDASK&&mode.value!=="mine")holdMic();
 SESS.runs++;SESS.mode=mode.value;SESS.scope=TEST?"test:"+TEST.id:scope.value;
 lockWake();if(mode.value!=="mine")initMic();step();
}
function stop(){running=false;sendSess(true);unlockWake();startbtn.style.display="";pausebtn.style.display="none";
 prevbtn.style.display="none";nextbtn.style.display="none";tidy();
 if(rec){rec.onend=null;rec.stop();rec=null;}
 dropMic();}
// The recognizer keeps the whole session's transcript until it is
// restarted; a restart is how a line comes up blank instead of pre-lit.
function freshEars(){judging=false;kept="";
 // speed mode never cuts the ears: the next line marks where it begins
 if(SPEED()&&running&&!paused)return;
 if(rec)try{rec.abort();}catch(_){/**/}}
// ---- speed mode (2026-12-11, his ask: "a text version of lines that
// allows constant access of the mic so the user can read and respond to
// the lines as quickly as possible ... dont even have audio") ----
// Cue Lines Only with no voice: the cue is shown and never spoken, and the
// ears stay open from one line to the next instead of being cut and opened
// again. Every other mode starts each line with blank ears by restarting
// them; here the recognizer keeps one long transcript, so each line begins
// at a MARK instead: how many words had been heard when the line came up,
// and the last of them. What is handed to the door is only what follows
// the mark. The recognizer rewrites its recent words as it goes, and a
// rewrite can leave fewer words in front of the mark, so when the word at
// the mark is no longer the one remembered, the mark steps back to it
// (three words at most). It never steps forward: a stray word of the old
// line heard again costs nothing, a swallowed first word of the new line
// would.
const SPEED=()=>mode.value==="speed";
const SPEEDCHIME=/speedchime/.test(location.hash);
const wordsOf=s=>s.split(/\\s+/).filter(x=>x);
function markOf(raw){const W=wordsOf(raw);return {n:W.length,last:W.length?norm(W[W.length-1]):""};}
function afterMark(raw,M){
 const W=wordsOf(raw);
 if(!M||!M.n)return W.join(" ");
 let at=Math.min(M.n,W.length);
 if(M.last&&norm(W[at-1]||"")!==M.last)
  for(let d=1;d<=3&&at-1-d>=0;d++)if(norm(W[at-1-d])===M.last){at-=d;break;}
 return W.slice(at).join(" ");
}
let pcRaw="",pcMark=null;
// A new line begins under ears that stay open. Answers false when an
// iPhone has no listen open to mark, so the caller can open one.
function earsNext(){
 if(!rec)return true;
 if(rec.next)return rec.next();
 pcMark=markOf(pcRaw);mlog("pc ears kept open, "+pcMark.n+" words behind the mark");return true;
}
function jump(d){if(!running)return;
 if(sLine&&pos<queue.length)noteDone(DATA.lines[queue[pos]],d>0?"a":"b");
 hush();freshEars();
 // Stepping forward off the last line is how a run ends, not a wall.
 pos=Math.max(0,Math.min(queue.length,pos+d));
 if(paused){paused=false;runWake();if(rec)try{rec.start();}catch(_){/**/}}
 pausebtn.textContent="\\u23F8";pausebtn.title="pause";my.textContent="";
 // A breath between cancel and the next speak, or Chrome eats the speak.
 token++;setTimeout(step,150);}
prevbtn.onclick=()=>jump(-1);nextbtn.onclick=()=>jump(1);
document.addEventListener("keydown",e=>{
 if(/INPUT|SELECT/.test(document.activeElement.tagName))return;
 if(e.key==="ArrowLeft")jump(-1);
 if(e.key==="ArrowRight")jump(1);});
// A hidden window keeps its mic and voice unless told otherwise, and two
// copies of the page then fight over both. Going invisible means pause.
let autoPaused=false;
document.addEventListener("visibilitychange",()=>{
 if(document.hidden&&running&&!paused){pause();autoPaused=true;}
 else if(!document.hidden&&running){
  // The OS drops the wake lock whenever the tab hides; take it back.
  lockWake();
  if(paused&&autoPaused){autoPaused=false;resume();}}});
// ---- pick a starting point (Chris, 2026-11-19) ----
// A third menu: start the chosen set at any of its lines instead of the
// top. It lists the set's lines by number, page and first words, follows
// the scene menu, and is put away for the shuffled quiz, where "from line
// 4" means nothing. Picking a line during a run goes there at once. A run
// started part way is not a full run: it sets no best (RUN.part).
const startat=document.getElementById("startat");
function buildStartAt(){
 const set=TEST?[]:currentSet();
 startat.innerHTML="";
 const add=(v,t)=>{const o=document.createElement("option");o.value=v;o.textContent=t;startat.appendChild(o);};
 add("","Start at the top");
 set.forEach((k,n)=>{if(!n)return;const l=DATA.lines[k];
  add(String(k),"Start at line "+(n+1)+(l.page?" \\u00b7 p. "+l.page:"")+" \\u00b7 "
   +(l.say.length>34?l.say.slice(0,32)+"\\u2026":l.say));});
 startat.style.display=TEST||mode.value==="quiz"||set.length<2?"none":"";
}
const startKey=()=>startat.value===""||mode.value==="quiz"?undefined:+startat.value;
buildStartAt();
startat.onchange=()=>{if(running)start(currentSet(),startKey());};
startbtn.onclick=()=>start(currentSet(),startKey());
// Changing the scene or mode mid-run: the queue was built at Start, so
// the old run would keep playing ("stuck on whatever the line is").
// Halt cleanly and hand back the pineapple, aimed at the new pick.
function halt(){token++;hush();judging=false;paused=false;
 stop();stage.innerHTML="";whereEl.textContent="";
 my.textContent="\\u{1F34D} Press Start to run this selection.";}
scope.onchange=()=>{buildStartAt();if(running)halt();};
mode.onchange=()=>{buildStartAt();if(running)halt();};
// Pause must actually kill the run in flight: bump the token so every
// pending timer and speech callback goes stale, silence the voice, and
// release the mic. Without the token bump, cancelling the speech fires
// its done-callback, which flips judging back on — the page kept
// listening and reacting while "paused".
function pause(){if(paused)return;paused=true;token++;judging=false;
 runEar();
 if(RUN&&!RUN.pAt)RUN.pAt=performance.now();
 sendSess(true);
 pausebtn.textContent="\\u25B6";pausebtn.title="resume";
 hush();
 if(rec)try{rec.abort();}catch(_){/**/}
 dropMic();
 my.textContent="Paused.";}
function resume(){if(!paused)return;paused=false;autoPaused=false;
 runWake();
 pausebtn.textContent="\\u23F8";pausebtn.title="pause";
 my.textContent="";
 if(HOLDASK&&mode.value!=="mine")holdMic();
 if(rec)try{rec.start();}catch(_){/**/}
 step();}
pausebtn.onclick=()=>{paused?resume():pause();};

// ---- keep the screen awake while a run is on (hands-free means nobody
// touches the phone, and a dimming screen would auto-pause the play) ----
let wake=null;
async function lockWake(){try{
 if("wakeLock" in navigator&&!wake){wake=await navigator.wakeLock.request("screen");
  wake.addEventListener("release",()=>{wake=null;});}}catch(_){/**/}}
function unlockWake(){if(wake){wake.release().catch(()=>{});wake=null;}}

// ---- error capture + one-tap bug report ----
let lastErr="";
window.addEventListener("error",e=>{lastErr=(e.message||"?")+" @"
 +String(e.filename||"").split("/").pop()+":"+e.lineno;});
window.addEventListener("unhandledrejection",e=>{lastErr=String(e.reason).slice(0,140);});
document.getElementById("reportbtn").onclick=ev=>{ev.preventDefault();
 const info="DramaDex "+NAME+" \\u00b7 build __BUILD__"
  +"\\n"+location.href
  +"\\n"+navigator.userAgent
  +"\\nscope "+scope.value+" \\u00b7 mode "+mode.value
  +(running?" \\u00b7 line "+(pos+1)+" of "+queue.length:"")
  +"\\nlast error: "+(lastErr||"none caught");
 try{navigator.clipboard.writeText(info);}catch(_){/**/}
 my.textContent="Report copied \\u2014 opening email\\u2026";
 location.href="mailto:Chris@nexustechfl.com?subject="
  +encodeURIComponent("DramaDex bug \\u2014 "+NAME)
  +"&body="+encodeURIComponent(info+"\\n\\nWhat happened / what needs fixing:\\n");};

// "read my line" / "read their line": the page speaks the actor's current
// line in their character's voice, or repeats the cue in its speaker's
// voice (with its sound effect), then listens for the line from the top.
// Nothing is revealed on screen and the run does not move. The ears are
// cut while the page speaks and wiped when it ends, the same as around a
// cue: otherwise the mic hears the page's own voice and passes the line by
// itself, and on an iPhone a listen left open under the voice goes deaf.
const READS=new Set(["read","reed","red"]);
const THEIRS=new Set(["their","there","they're","theyre"]);
let nwSeen=0,nwTok=-1;
function readAloud(l,theirs){
 // Speed mode has no voice: "read my line" shows the line, as the Line
 // button does, and "read their line" has nothing to do (the cue is on
 // the screen).
 if(SPEED()){
  if(!theirs&&stage.querySelector("#diff .pending:not(.show)")){
   const b=document.getElementById("linebtn");if(b)b.click();}
  return;}
 const t=token;
 judging=false;hush();
 if(rec)try{rec.abort();}catch(_){/**/}
 mlog(theirs?"read their line":"read my line");noteHint(theirs?"rt":"rm");
 my.textContent=theirs?"Reading their line.":"Reading your line.";
 const after=()=>{
  if(t!==token||!running||paused)return;
  if(rec&&!rec.listen)try{rec.abort();}catch(_){/**/}
  // The ears start blank, so the words do too: lit words the wiped
  // ears no longer hold would show a finished line that will not pass.
  // The given-word marks go as well (Chris, 2026-11-12): the line starts
  // from the top, so "next word" must be able to give again the word it
  // gave before the read, which is the likeliest one to stall on twice.
  stage.querySelectorAll("#diff .pending").forEach(s=>s.classList.remove("lit","show"));
  heard="";kept="";nwSeen=0;my.textContent="";
  judging=true;if(rec&&rec.listen)rec.listen();};
 const wait=theirs?playSfx(l.cue.sfx):0;
 // A breath between cancel and the speak, or Chrome eats the speak.
 setTimeout(()=>{if(t!==token||!running||paused)return;
  if(theirs)speak(cueSaid(l.cue.say,l.cue.sfx),l.cue.pace,l.cue.speaker,after,l.cue.l);
  else speak(l.say,1.3,whoOf(l),after,l.l);},Math.max(150,wait));
}
// "next word" said aloud: the page SAYS the word as well as showing it
// (Chris, 2026-11-12: hands free means they cannot look at it either). The
// word is the one the Next Word button picks, the first not yet landed or
// shown. The ears are cut while the page speaks, as around every other
// voice, so the mic cannot land the word off the page's own voice and an
// iPhone listen is never open under speech. Unlike "read my line" the
// progress is KEPT: what was heard so far goes into `kept`, which the door
// puts in front of whatever the fresh ears hear next.
function wordAloud(l){
 const nxt=stage.querySelector("#diff .pending:not(.lit):not(.show)");
 if(!nxt)return;
 nxt.classList.add("show");
 const t=token,w=nxt.dataset.w||nxt.textContent;
 mlog("next word: "+w);noteHint("nw");
 // speed mode: the word is shown, not said, and the ears are left alone
 if(SPEED())return;
 // On a computer the ears are NOT cut for the word (2026-11-12). The
 // browser voice reports a single word finished about a second and a half
 // after starting it, and with the ears cut for that long, then wiped,
 // whatever the actor said straight after hearing the word was thrown
 // away (measured 1.6 s in a test browser; the likely cause of his "it
 // gets stuck and stops accepting my mic", not yet confirmed by him). So the word is
 // simply spoken while the ears stay open, the same trade the cues already
 // make here (seamless, at the cost that speakers may land the word by
 // themselves). Nothing is cut, restarted or wiped. The iPhone still cuts,
 // below: a listen left open under the voice goes deaf there.
 if(!(rec&&rec.listen)){ttsSpeak(w,1,NAME,()=>{});return;}
 judging=false;hush();
 kept=heard;nwSeen=0;
 if(rec)try{rec.abort();}catch(_){/**/}
 const after=()=>{
  if(t!==token||!running||paused)return;
  if(rec&&!rec.listen)try{rec.abort();}catch(_){/**/}
  mlog("ears back after the word");
  judging=true;if(rec&&rec.listen)rec.listen();};
 // A breath between cancel and the speak, or Chrome eats the speak.
 setTimeout(()=>{if(t!==token||!running||paused)return;
  ttsSpeak(w,1,NAME,after);},150);
}
// Everything the mic hears comes through this one door (so a test can
// knock on it with no mic at all).
function heardNow(text){
 if(!judging)return;
 if(RUN)RUN.mic=true;
 clearTimeout(greenT);
 heard=kept?kept+" "+text:text;
 noteHeard(heard);
 const l=DATA.lines[queue[pos]];
 // "next line", as the last two words heard, is Got it said aloud
 // (Chris, 2026-11-06): hands free, and in none of the plays' text. The
 // last two words only, so a script line holding "next" never fires it.
 const W=norm(heard).split(" ").filter(w=>w);
 if(W.length>=2&&W[W.length-2]==="next"&&W[W.length-1]==="line"){
  noteDone(l,"n");hush();token++;freshEars();judged(l,l.say);return;}
 // "read my line", as the last three words heard, has the page say the
 // current line aloud (Chris, 2026-11-11: the second hands-free command).
 // The phrase is in none of the plays' text.
 if(W.length>=3&&READS.has(W[W.length-3])&&W[W.length-1]==="line"){
  if(W[W.length-2]==="my"){readAloud(l,false);return;}
  // "read their line" repeats the cue (Chris, 2026-11-11).
  if(THEIRS.has(W[W.length-2])){readAloud(l,true);return;}
 }
 // "next word" is the Next Word button said aloud (Chris, 2026-11-11). It
 // must NOT wipe the ears: the words already landed still have to count
 // when the rest of the line arrives. So instead of acting on "the last
 // two words", which the recognizer repeats on every update, it counts
 // how many times the phrase is in what was heard and acts only when
 // that count goes up. The phrase is then taken out of what was heard,
 // so "next" and "word" never light a word of the line. A line that
 // holds the phrase itself (none does today) simply has no such command.
 if(nwTok!==token){nwTok=token;nwSeen=0;}
 let askWord=false;
 if(!(" "+norm(l.say)+" ").includes(" next word ")){
  const K=[];let n=0;
  for(let i=0;i<W.length;i++){
   if(W[i]==="next"&&W[i+1]==="word"){n++;i++;}else K.push(W[i]);}
  if(n)heard=K.join(" ");
  if(n>nwSeen){nwSeen=n;askWord=true;}
  else if(n<nwSeen)nwSeen=n;
 }
 if(simArmed&&heard.trim()){simArmed=false;startSim(l);}
 lightUp(heard);
 const pass=how=>{mlog("passed ("+how+")");noteDone(l,how);
  if(SPEED()){judged(l,heard);return;}
  try{rec.abort();}catch(_){/**/}judged(l,heard);
  setTimeout(()=>{try{if(rec)rec.start();}catch(_){/**/}},300);};
 greenWait=false;
 if(doneEnough(l)){pass("v");return;}
 // All green, waiting on the last word said again: 1.8 s with nothing new
 // heard and it passes anyway (outcome "q" in the session notes, so how
 // often this happens can be counted).
 if(greenWait){const t=token;greenT=setTimeout(()=>{
  if(t!==token||!judging||!running||paused)return;
  mlog("all green and quiet: passed");pass("q");},1800);}
 // After the lighting, so the word given is the first one still dark.
 if(askWord)wordAloud(l);
}
// ---- iPhone ears (iOS 27, WebKit bug 321436; Chris's phone is 27.2) ----
// Since iOS 27 a recognizer that is listening while the page speaks goes
// deaf and stays deaf, and so does one opened after another was cut
// short. Laptop Chrome never comes through here.
//
// What runs on an iPhone, proven on his phone 2026-11-10 (four listens in
// a row heard him, pauses and all; logs miclog/2026-11-10T22-43-29): the
// listen is CUT the moment the page is about to speak, and a fresh
// CONTINUOUS one opens the moment the cue voice ends. Nothing listens
// while a cue speaks, and the run never waits between lines.
// The other way (#a on the address) is kept only for comparison: never
// cut, never continuous, wait for each listen to end by itself. On his
// phone it heard two lines, then a pause mid-line ended the listen and
// the one opened after it was deaf (a silent phrase does not wake it;
// miclog/2026-11-10T22-41-09).
//
// #miclog shows the ears working in a strip on the phone AND sends the
// whole log to the site's own store (two days), so it can be read without
// anyone reading a phone screen aloud. #iosmic forces this path anywhere.
// cap= pv= cut= on the address tune the #a way without a new build.
const IOSMIC=IOS||/iosmic/.test(location.hash);
const MLOGSHOW=/miclog/.test(location.hash);
const MICLOG=MLOGSHOW||!!TEST;
const knob=(k,d)=>{const m=new RegExp("[#&-]"+k+"=([0-9.]+)").exec(location.hash);return m?+m[1]:d;};
let ttsEnd=0,IOSEARS=null,mlogT=0,primeKeep=null,ttsKeep=null;
const MLOG=[],MLOGID=(TEST?"t-"+TEST.id+"-":"")+new Date().toISOString().replace(/[:.]/g,"-");
function sendLog(){
 return fetch("/api/miclog?id="+MLOGID,{method:"POST",body:MLOG.join(String.fromCharCode(10))})
  .then(r=>r.ok).catch(()=>false);}
function mlog(s){if(!MICLOG)return;
 const NL=String.fromCharCode(10);
 if(!MLOG.length)MLOG.push(NAME+" "+location.hash+" build __BUILD__ "+navigator.userAgent);
 MLOG.push((performance.now()/1000).toFixed(2)+" "+s);
 if(MLOGSHOW){
  let b=document.getElementById("miclog");
  if(!b){b=document.createElement("div");b.id="miclog";
   b.style.cssText="position:fixed;left:0;right:0;bottom:0;z-index:99;pointer-events:none;"+
    "background:rgba(0,0,0,.8);color:#9f9;font:11px/1.3 monospace;padding:4px 6px;white-space:pre-wrap";
   document.body.appendChild(b);}
  b.textContent=MLOG.slice(-9).join(NL);}
 clearTimeout(mlogT);mlogT=setTimeout(sendLog,700);}
// ---- the mic held open for the whole run (Chris, 2026-11-12) ----
// Every cut of the ears closes the microphone and every restart opens it
// again. A Bluetooth headset (his AirPods) changes mode each time: stereo
// for listening when no mic is open, the headset mode when one is. Flipped
// several times a line it drops out, and in the end the mic and the sound
// both go until the page is reloaded. One plain microphone stream, opened
// when the ears first hear and closed only on pause or stop, keeps the
// headset in one mode for the whole run; the ears cut and restart under it
// exactly as before. Nothing reads this stream and nothing is recorded.
//
// On by itself on a Windows computer in Chrome or Edge, where he found it
// (#nohold on the address turns it off). Anywhere else, the iPhone
// included, only with #hold on the address: an iPhone with a mic stream
// open may play its sound quieter or through the earpiece, so that one is
// his to try before the cast gets it.
const UA=navigator.userAgent;
const HOLDASK=/(^|[#&-])hold/.test(location.hash);
const HOLD=!!(navigator.mediaDevices&&navigator.mediaDevices.getUserMedia)
 &&!/nohold/.test(location.hash)
 &&(HOLDASK||(!IOSMIC&&/Windows/.test(UA)&&/Chrome[/]/.test(UA)));
let micHold=null,micAsked=false,micDead=false;
function holdMic(){
 if(!HOLD||micHold||micAsked||micDead)return;micAsked=true;
 navigator.mediaDevices.getUserMedia({audio:{echoCancellation:false,
   noiseSuppression:false,autoGainControl:false}})
  .then(s=>{
   if(!micAsked){s.getTracks().forEach(t=>t.stop());return;}
   micHold=s;micAsked=false;SESS.hold=1;mlog("mic held open");
   s.getTracks().forEach(t=>{t.onended=()=>{mlog("held mic ended by itself");
    if(micHold===s)micHold=null;};});})
  .catch(e=>{micAsked=false;micDead=true;noteErr("hold-"+e.name);mlog("mic hold failed: "+e.name);});
}
function dropMic(){
 micAsked=false;
 if(micHold){micHold.getTracks().forEach(t=>{t.onended=null;t.stop();});
  micHold=null;mlog("held mic released");}
}
function iosEars(SR){
 const B=!/[#&-]a(&|-|$)/.test(location.hash);
 const CAP=knob("cap",1500),PV=knob("pv",0),CUT=knob("cut",3000);
 // TRIED AND TAKEN OUT, 2026-11-30: asking for the mic while the cue still
 // has two words to say (commit c04540b, reverted). His session notes put
 // the iPhone's whole delay at the start of a line, about a second from
 // the cue's end to the mic listening, and nothing at its end. On his
 // iPhone (iOS 27.2) the test went: line 1, the mic came up 0.07 s after
 // the voice ended and the first word was still not heard until 1.9 s
 // after the cue, the same as without it, because the mic's sound only
 // began a second later ("audiostart"); line 2, the mic came up while the
 // voice was still speaking, the voice never reported its end, and from
 // line 3 on the page's voice did not speak at all ("it stopped reading
 // cue lines"). So that second is the phone changing over from speaking
 // to listening. It cannot be won by asking sooner, and a mic that comes
 // up under the voice kills the voice. Do not try this again.
 let cur=null,carry="",last="",waiting=false,cutT=0,settleCb=null,settleT=0,n=0;
 const live=()=>running&&!paused&&judging&&rec;
 const settled=why=>{clearTimeout(settleT);const cb=settleCb;settleCb=null;
  if(cb){mlog("next cue goes ("+why+")");cb();}};
 function open(why){
  waiting=false;
  if(cur||!live())return;
  const r=new SR();r.continuous=B;r.interimResults=true;r.lang="en-US";
  const id=++n;cur=r;last="";r.raw="";r.mark=null;
  // mic-ready dot: this listen's sound has begun (or, should the phone
  // never say so, a second and a half after it said it was listening)
  const liveNow=()=>{if(cur===r&&!r.old&&!micLive){micLive=true;micMark();}};
  micLive=false;micMark();
  ["audiostart","soundstart","speechstart","speechend","soundend","audioend","nomatch"].forEach(ev=>{
   r["on"+ev]=()=>{mlog("#"+id+" "+ev);if(ev==="audiostart")liveNow();};});
  r.onstart=()=>{noteMic();mlog("#"+id+" listening");setTimeout(liveNow,1500);};
  r.onresult=e=>{if(cur!==r||r.old){mlog("#"+id+" result ignored (old)");return;}let t="";
   for(let i=0;i<e.results.length;i++)t+=e.results[i][0].transcript+" ";
   // speed mode: only what came after this line's mark counts
   r.raw=t;if(r.mark)t=afterMark(t,r.mark)+" ";
   last=t;mlog("#"+id+" heard: "+t.trim());heardNow(carry+t);};
  r.onerror=e=>{mlog("#"+id+" error: "+e.error);if(e.error!=="aborted")noteErr(e.error);
   if(e.error==="not-allowed"||e.error==="service-not-allowed"){rec=null;
    if(judging)my.textContent="No mic here: say it out loud anyway, then "+String.fromCharCode(9654);}};
  r.onend=()=>{mlog("#"+id+(r.old?" ended (old)":" ended"));
   if(cur!==r)return;cur=null;clearTimeout(cutT);micLive=false;micMark();
   if(!r.old)carry+=last;last="";
   settled("listen ended");
   if(live())prime("after an ending");};
  try{r.start();SESS.restarts++;mlog("#"+id+" open "+why+(B?"":" [a]"));}
  catch(x){mlog("#"+id+" open failed: "+x.name);cur=null;}
 }
 // A spoken phrase comes before every listen. The cue itself is that
 // phrase when it has only just ended; otherwise a silent one is said.
 function prime(why){
  if(waiting||cur||!live())return;waiting=true;
  const age=Math.round(performance.now()-ttsEnd);
  if(age<400){open(why+", "+age+"ms after the cue"
    +(speechSynthesis.speaking?", voice still marked speaking":""));return;}
  let f=false;const go=how=>{if(f)return;f=true;clearTimeout(g);
   open(why+", after a silent phrase ("+how+")");};
  const u=new SpeechSynthesisUtterance("a");u.volume=PV;u.rate=2;
  u.onend=()=>go("ended");u.onerror=()=>go("errored");primeKeep=u;
  const g=setTimeout(()=>go("timed out"),900);
  mlog("silent phrase, cue ended "+age+"ms ago");speechSynthesis.speak(u);
 }
 return {
  // a line starts being judged
  listen(){carry="";last="";
   if(!cur){prime("for a line");return;}
   mlog("old listen still open when the line began");
   cur.old=true;clearTimeout(cutT);
   if(B){try{cur.abort();}catch(_){/**/}return;}
   // First way: it is not cut short unless it outstays three seconds,
   // and its ending opens the new one.
   cutT=setTimeout(()=>{if(cur&&cur.old){mlog("old listen cut");try{cur.abort();}catch(_){/**/}}},CUT);},
  // forget what was heard. First way: the open listen is left to end by
  // itself. Second way: it is cut now, before the page speaks.
  abort(){carry="";last="";if(!cur)return;cur.old=true;
   if(B){mlog("listen cut before the page speaks");try{cur.abort();}catch(_){/**/}}},
  // run cb once the open listen has ended, or after a beat and a half
  settle(cb){settleCb=cb;clearTimeout(settleT);
   if(!cur){settled("no listen open");return;}
   if(B){settled("never waits");return;}
   settleT=setTimeout(()=>settled("capped at "+CAP+"ms, listen still open"),CAP);},
  start(){},stop(){if(cur)cur.old=true;},
  // speed mode: a new line begins under the listen that is already open.
  // Answers false when there is none (and none on its way) to mark.
  next(){
   if(waiting){carry="";last="";return true;}
   if(!cur||cur.old)return false;
   cur.mark=markOf(cur.raw);carry="";last="";
   mlog("#"+n+" kept open, "+cur.mark.n+" words behind the mark");return true;},
 };
}
function initMic(){
 const SR=window.SpeechRecognition||window.webkitSpeechRecognition;
 if(!SR||location.protocol==="file:"){rec=null;SESS.ears="none";return;}
 if(IOSMIC){rec=IOSEARS||(IOSEARS=iosEars(SR));SESS.ears="iphone";mlog("iPhone ears");return;}
 rec=new SR();rec.continuous=true;rec.interimResults=true;rec.lang="en-US";
 pcRaw="";pcMark=null;
 // Deliberately simple (reverted Aug 11 after two smarter versions felt
 // laggy and unreliable): the whole session transcript counts. The known
 // cost is that a real-voice cue heard through the speaker can light
 // words early; seamlessness won that trade, and the Real voices toggle
 // is the out if the echo annoys during drills.
 let pcLogT=0;
 rec.onresult=e=>{let t="";
  for(let i=0;i<e.results.length;i++)t+=e.results[i][0].transcript+" ";
  if(MICLOG&&judging&&performance.now()-pcLogT>400){pcLogT=performance.now();
   const w=t.trim().split(" ");mlog("pc heard "+w.length+" words, last: "+w.slice(-3).join(" "));}
  // speed mode: only what came after this line's mark counts
  pcRaw=t;heardNow(pcMark?afterMark(t,pcMark):t);};
 rec.onstart=()=>mlog("pc listening");
 rec.onaudiostart=()=>{mlog("pc mic open");holdMic();micLive=true;micMark();};
 rec.onaudioend=()=>{mlog("pc mic closed");micLive=false;micMark();};
 rec.onerror=e=>{mlog("pc error: "+e.error);if(e.error!=="aborted")noteErr(e.error);
  if(e.error==="not-allowed"||e.error==="service-not-allowed"||e.error==="audio-capture"){
  if(rec){rec.onend=null;try{rec.abort();}catch(_){/**/}}rec=null;
  dropMic();
  if(judging)my.textContent="No mic here: say it out loud anyway, then \\u25B6";}};
 // A listen that ends BY ITSELF in the middle of a line (the browser ends
 // one after a stretch of silence, or on a network blip) starts the next
 // one with nothing in it, and the line's credit used to go with it: the
 // words stayed green while the gate counted from zero (2026-11-12; his
 // sessions showed 55-83 restarts each, and a 57-word speech passing only
 // after 251 words were heard). So what was heard is carried into `kept`,
 // which the door puts in front of whatever comes next. Only while a line
 // is being judged: every wipe the page itself makes (a pass, Got it, an
 // arrow, pause, a read) turns judging off or empties `heard` first.
 rec.onend=()=>{mlog("pc ended");SESS.restarts++;pcRaw="";pcMark=null;
  if(judging&&heard.trim()){kept=heard;mlog("credit carried: "+norm(kept).split(" ").length+" words");}if(running&&!paused&&rec)try{rec.start();}catch(_){/**/}};
 SESS.ears="pc";
 try{rec.start();}catch(_){rec=null;SESS.ears="none";}
}

// ---- the test card (a page opened by a test link) ----
// What to do, on which device; a button for the moment it goes wrong, so
// the log shows where; and a result that sends the whole log now. The
// scene and mode pickers are put away: the test has chosen both.
if(TESTM&&!TEST)my.textContent="This test link is out of date. Ask for a new one.";
if(TEST){
 mode.value=TEST.mode;scope.style.display="none";mode.style.display="none";
 const card=document.createElement("div");card.id="testcard";
 card.style.cssText="border:1px solid #ffd75e;border-radius:10px;background:#111a30;"+
  "padding:.7rem .9rem;margin:.6rem 0;font-size:.92rem;line-height:1.45";
 const bs="font-size:.9rem;padding:.4rem .7rem;margin:.35rem .35rem 0 0";
 card.innerHTML='<div style="color:#ffd75e;font-weight:700">Test: '+esc(TEST.title)+'</div>'+
  '<div style="color:#9aa4c0">Use: '+esc(TEST.device)+'</div>'+
  '<ol id="tsteps" style="margin:.4rem 0 .2rem;padding-left:1.3rem">'+
  TEST.steps.map(s=>'<li>'+esc(s)+'</li>').join("")+'</ol>'+
  '<button id="tmark" style="'+bs+'">Mark this moment</button>'+
  '<button id="tshow" style="'+bs+';display:none">Show the steps</button>'+
  '<div><input id="tnote" placeholder="Anything you noticed (optional)" style="width:100%;'+
  'box-sizing:border-box;margin-top:.5rem;font-size:.9rem;padding:.4rem .5rem;border-radius:8px;'+
  'border:1px solid #2b3a5e;background:#0a0f1e;color:#e8e6df"></div>'+
  '<button id="tok" style="'+bs+'">It worked</button>'+
  '<button id="tbad" style="'+bs+'">It went wrong</button>'+
  '<div id="tsent" style="color:#9aa4c0;margin-top:.35rem"></div>';
 document.getElementById("controls").before(card);
 const sent=document.getElementById("tsent");
 // On a phone the steps would push the line off the screen, so they fold
 // away at Start and come back with one tap.
 const steps=document.getElementById("tsteps"),tshow=document.getElementById("tshow");
 startbtn.addEventListener("click",()=>{steps.style.display="none";tshow.style.display="";
  tshow.textContent="Show the steps";});
 tshow.onclick=()=>{const hid=steps.style.display==="none";
  steps.style.display=hid?"":"none";tshow.textContent=hid?"Hide the steps":"Show the steps";};
 let marks=0;
 document.getElementById("tmark").onclick=()=>{marks++;
  mlog("MARK "+marks+" (line "+(pos+1)+" of "+queue.length+(running?"":", not running")+")");
  sent.textContent="Marked ("+marks+"). Keep going.";};
 const result=how=>{
  mlog("RESULT "+how+" | marks "+marks+" | note: "+document.getElementById("tnote").value.trim());
  sent.textContent="Sending...";
  sendLog().then(ok=>{sent.textContent=ok
   ?"Sent. Tell Claude the test '"+TEST.id+"' is in."
   :"Could not send. Tell Claude what happened instead.";});};
 document.getElementById("tok").onclick=()=>result("worked");
 document.getElementById("tbad").onclick=()=>result("went wrong");
 mlog("test "+TEST.id+" opened; held mic "+(HOLD?"on":"off")+"; "
  +(IOSMIC?"iPhone ears":"computer ears")+"; "+TEST.lines.length+" lines, "+TEST.mode);
}
// ---- dark screen (Chris, 2026-11-15) ----
// A phone must stay awake with the page in front for the mic and the voice
// to work, so the battery goes on a lit screen nobody is looking at. This
// covers the page in black (black pixels are off on an OLED phone) while
// the run carries on underneath. One tap shows how to get back; a double
// tap, or any key, brings the screen back. One tap alone does nothing, so
// a pocket or a stand cannot undo it or press what is underneath. It also
// lifts by itself when the run ends.
(function(){
 const d=document.getElementById("dark"),b=document.getElementById("darkbtn");
 if(!d||!b)return;
 let hintT=0,lastTap=-1e9;
 const hint=ms=>{d.classList.add("hint");clearTimeout(hintT);
  hintT=setTimeout(()=>d.classList.remove("hint"),ms);};
 const off=()=>{clearTimeout(hintT);d.classList.remove("on","hint");};
 b.onclick=()=>{d.classList.add("on");lastTap=-1e9;hint(4000);b.blur();
  try{SESS.dark=(SESS.dark||0)+1;}catch(_){/**/}};
 d.addEventListener("pointerup",e=>{e.preventDefault();
  const now=performance.now();
  if(now-lastTap<450){lastTap=-1e9;off();return;}
  lastTap=now;hint(2500);});
 d.addEventListener("touchmove",e=>e.preventDefault(),{passive:false});
 document.addEventListener("keydown",e=>{
  if(!d.classList.contains("on"))return;
  e.stopPropagation();e.preventDefault();off();},true);
 const stop0=stop;
 stop=function(){off();return stop0.apply(this,arguments);};
})();
</script></body></html>
"""


READ_TEMPLATE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Full Read Through — __PLAY__</title>
<style>
 body{font-family:"Segoe UI Variable Display","Segoe UI",system-ui,"Helvetica Neue",Arial,sans-serif;
      font-weight:500;letter-spacing:.012em;max-width:640px;margin:0 auto;
      padding:0 1rem 5rem;background:#0a0f1e;color:#e8e6df;line-height:1.55}
 #top{position:-webkit-sticky;position:sticky;top:0;background:#0a0f1e;
      padding:1rem 0 .6rem;z-index:5;border-bottom:1px solid #1a2440}
 h1{font-size:1.3rem;font-weight:800;letter-spacing:.03em;margin:0 0 .2rem;color:#ffd75e}
 .muted{color:#7d87a3;font-size:.85rem;font-weight:400}
 select,button{font-size:1rem;padding:.45rem .8rem;margin:.4rem .3rem 0 0;
      border:1px solid #2b3a5e;border-radius:8px;background:#111a30;color:#e8e6df;cursor:pointer}
 button.primary{background:#0d1526;color:#ffd75e;border:1px solid #ffd75e;
      text-shadow:0 0 6px #ffb347,0 0 14px #ff9d1c;
      box-shadow:0 0 8px rgba(255,183,71,.45),inset 0 0 8px rgba(255,183,71,.15)}
 #voxwrap{display:none;font-size:.85rem;color:#9aa4c0}
 .acthead{color:#ffd75e;font-weight:700;margin:1.2rem 0 .3rem;letter-spacing:.05em}
 .row{padding:.28rem .5rem;border-radius:8px;cursor:pointer;font-size:.98rem}
 .row:hover{background:#111a30}
 .row .nm{font-variant:small-caps;font-weight:700;color:#c9d2ea;margin-right:.35rem}
 .row.now{background:#131d38;outline:1px solid #ffd75e}
 .row.sfx{color:#7d87a3;font-style:italic}
 #pausebtn{position:fixed;bottom:1.2rem;right:1.2rem;width:3.1rem;height:3.1rem;
      border-radius:50%;font-size:1.15rem;line-height:1;padding:0;display:none;
      background:#0d1526;border:1px solid #3a4a75;color:#ffd75e;
      box-shadow:0 2px 10px rgba(0,0,0,.6),0 0 8px rgba(255,183,71,.2)}
 #backbtn{position:fixed;bottom:1.2rem;left:1.2rem;font-size:.75rem;
      color:#7d87a3;background:#0d1526;border:1px solid #2b3a5e;
      border-radius:999px;padding:.35rem .8rem;text-decoration:none;z-index:6;
      box-shadow:0 2px 8px rgba(0,0,0,.5)}
 #backbtn:hover{border-color:#ffd75e;color:#e8e6df}
 #build{position:fixed;bottom:.3rem;left:0;right:0;text-align:center;
      font-size:.58rem;color:#20294a;pointer-events:none}
 /* Dark screen (2026-11-15): the whole page goes black to save the
    battery while a run carries on; a double tap brings it back. */
 #darkbtn{font-size:.85rem;color:#9aa4c0}
 #dark{display:none;position:fixed;inset:0;z-index:1000;background:#000;
      touch-action:none;-webkit-user-select:none;user-select:none;
      -webkit-tap-highlight-color:transparent;cursor:none;
      align-items:center;justify-content:center}
 #dark.on{display:flex}
 #darkhint{color:#777;font-size:1rem;line-height:1.5;text-align:center;
      padding:0 2rem;opacity:0;transition:opacity .6s}
 #dark.hint #darkhint{opacity:1}
</style></head><body>
<div id="top">
<h1>&#127911; Full Read Through <span class="muted">— __PLAY____YEARTAG__</span></h1>
<div class="muted">The whole play, performed aloud. Press play, or tap
any line to start from there.</div>
<select id="scope"></select>
<select id="spd"><option value="0.5">50% Speed</option>
<option value="0.75">75% Speed</option>
<option value="1" selected>Normal speed</option>
<option value="1.35">Faster</option><option value="1.7">Fastest</option></select>
<label id="voxwrap"><input type="checkbox" id="voxchk"> &#127908; Real voices</label>
<button class="primary" id="startbtn">&#127821; Play</button>
<button id="darkbtn" title="black screen to save battery; double tap to bring it back">&#128267; Dark screen</button>
</div>
<div id="script"></div>
<a id="backbtn" href="__HOME__">&#8592; Back to Cast List</a>
<button id="pausebtn" title="pause">&#9208;</button>
<div id="dark"><div id="darkhint">Dark screen is on, to save battery.<br>Double tap anywhere to bring the screen back.</div></div>
<div id="build">build __BUILD__</div>
<script>
const DATA=__DATA__;
const esc=s=>s.replace(/[&<>]/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;"}[c]));

// ---- real cast voices (same manifest as the practice pages) ----
let VOX=new Set();
const voxchk=document.getElementById("voxchk");
fetch("voices/manifest.json",{cache:"no-store"}).then(r=>r.ok?r.json():null).then(m=>{
 if(!m)return;
 for(const[c,ids]of Object.entries(m))ids.forEach(id=>VOX.add(c+"/"+id));
 // PARKED with the practice pages' box (Chris, 2026-11-30): hidden and
 // unticked, so the read-through is all browser voice. To bring it back,
 // show #voxwrap here and read "vox" from localStorage.
 voxchk.checked=false;
}).catch(()=>{});
voxchk.onchange=()=>localStorage.setItem("vox",voxchk.checked?"on":"off");
// Listener-chosen speed. Applies to robot voices, real clips (pitch
// preserved) and effect waits alike; changes take hold on the next line.
const spdSel=document.getElementById("spd");
let SPD=+(localStorage.getItem("rtspd")||1)||1;
if([...spdSel.options].some(o=>+o.value===SPD))spdSel.value=String(SPD);else SPD=1;
spdSel.onchange=()=>{SPD=+spdSel.value;localStorage.setItem("rtspd",spdSel.value);
 // A robot voice can't change gears mid-sentence (next line catches
 // up), but a playing clip can: retune it right now.
 liveClips.forEach(a=>{a.playbackRate=SPD;});};
let liveClips=new Set(),ttsGen=0,netVoiceOff=0,netFails=0;
function hush(){ttsGen++;speechSynthesis.cancel();
 liveClips.forEach(a=>{a.onended=null;a.onerror=null;a.pause();});
 liveClips.clear();}

// ---- synthesized sound effects (same as the practice pages) ----
let AC=null;
function tone(f,t0,d,type,gain){const o=AC.createOscillator(),g=AC.createGain();
 o.type=type||"sine";o.frequency.value=f;g.gain.setValueAtTime(gain||.25,AC.currentTime+t0);
 g.gain.exponentialRampToValueAtTime(.001,AC.currentTime+t0+d);
 o.connect(g).connect(AC.destination);o.start(AC.currentTime+t0);o.stop(AC.currentTime+t0+d);}
function noise(t0,d){const b=AC.createBuffer(1,AC.sampleRate*d,AC.sampleRate),ch=b.getChannelData(0);
 for(let i=0;i<ch.length;i++)ch[i]=(Math.random()*2-1)*Math.pow(1-i/ch.length,2);
 const s=AC.createBufferSource(),g=AC.createGain();g.gain.value=.4;s.buffer=b;
 s.connect(g).connect(AC.destination);s.start(AC.currentTime+t0);}
const SFX={
 doorbell(){tone(659,0,.4,"sine");tone(523,.35,.6,"sine");},
 bell(){for(let i=0;i<4;i++)tone(880,i*.15,.12,"square",.12);},
 phone(){for(let r=0;r<2;r++)for(let i=0;i<10;i++)tone(1000+(i%2)*180,r*1.1+i*.05,.05,"square",.1);},
 crash(){noise(0,.7);tone(180,0,.4,"sawtooth",.15);},
 church(){[392,330,294,262].forEach((f,i)=>tone(f,i*.7,1.6,"sine",.3));},
 slam(){noise(0,.18);tone(70,0,.25,"sine",.5);},
 bump(){[0,.4,.8].forEach(t=>{noise(t,.1);tone(90,t,.15,"sine",.4);});},
 scream(){const o=AC.createOscillator(),g=AC.createGain();o.type="sawtooth";
  o.frequency.setValueAtTime(950,AC.currentTime);
  o.frequency.exponentialRampToValueAtTime(320,AC.currentTime+.9);
  g.gain.setValueAtTime(.18,AC.currentTime);
  g.gain.exponentialRampToValueAtTime(.001,AC.currentTime+.9);
  o.connect(g).connect(AC.destination);o.start();o.stop(AC.currentTime+.9);},
 voices(){[0,.25,.55,.8,1.1].forEach((t,i)=>tone(140+(i%3)*40,t,.22,"sine",.14));},
 gasp(){tone(300,0,.12,"sine",.2);tone(520,.1,.25,"sine",.25);},
 sing(){[262,330,392,523].forEach((f,i)=>tone(f,i*.28,.26,"sine",.2));},
};
function playSfx(n){if(!n)return 0;if(!AC)AC=new (window.AudioContext||window.webkitAudioContext)();SFX[n]();
 return n==="church"?3000:n==="phone"?2300:n==="slam"?500:n==="bump"?1300
  :n==="voices"?1500:n==="sing"?1400:n==="scream"?1000:n==="gasp"?600:1200;}

// ---- voices (same picker as the practice pages) ----
const FEM=/female|zira|hazel|susan|heather|catherine|linda|samantha|karen|serena|kate|fiona|moira|tessa|libby|sonia|aria|jenny|michelle/i;
const MASC=/male|david|mark|george|richard|james|ryan|daniel|alex|fred|oliver|thomas|guy|william|sean/i;
const rank=v=>/natural|neural/i.test(v.name)?0:/google/i.test(v.name)?1:2;
function pickVoice(p,who){
 let vs=speechSynthesis.getVoices().filter(v=>v.lang&&v.lang.startsWith("en"));
 if(!vs.length)return null;
 if(performance.now()<netVoiceOff){const own=vs.filter(v=>v.localService);if(own.length)vs=own;}
 const gender=v=>FEM.test(v.name)?"f":MASC.test(v.name)?"m":"?";
 let pool=vs.filter(v=>gender(v)===p.g);
 if(!pool.length)pool=vs;
 const wantGB=p.style==="proper";
 const accent=pool.filter(v=>wantGB?v.lang.includes("GB"):v.lang.includes("US"));
 pool=accent.length?accent:pool;
 pool.sort((a,b)=>rank(a)-rank(b));
 const best=pool.filter(v=>rank(v)===rank(pool[0]));
 let h=0;for(const ch of (who||""))h=(h*31+ch.charCodeAt(0))>>>0;
 return best[h%best.length];
}
const IOS=/iPad|iPhone|iPod/.test(navigator.userAgent)
 ||(navigator.platform==="MacIntel"&&navigator.maxTouchPoints>1);
function ttsSpeak(t,pace,who,done,again){if(!t){done();return;}const u=new SpeechSynthesisUtterance(t);
 const p=(DATA.voices&&DATA.voices[who])||{g:"m",style:"casual",mult:1};
 const v=pickVoice(p,who);if(v)u.voice=v;
 let r=(pace||1.3)*(p.mult||1);
 if(IOS)r=1+(r-1)*.3;
 // The listener's speed multiplies AFTER the iOS squeeze: the squeeze
 // corrects the platform's fast reading, and the chosen 50%/Fastest
 // still means what it says relative to that corrected base.
 r*=SPD;
 u.rate=r;
 u.pitch=(v&&rank(v)===0)?1:(p.g==="f"?1.1:.85);
 let fin=false,began=false;const gen=ttsGen,online=!!v&&v.localService===false;
 const fin1=()=>{if(!fin){fin=true;clearTimeout(guard);clearTimeout(late);done();}};
 u.onstart=()=>{began=true;if(online)netFails=0;};
 u.onend=fin1;u.onerror=fin1;
 const est=1200+t.split(" ").length*430/u.rate;
 const guard=setTimeout(fin1,est+2500);
 // An online voice that cannot be reached never starts and holds every
 // later voice behind it (see the practice page): after four seconds a
 // built-in voice says the line and online voices rest.
 const late=online&&!again?setTimeout(()=>{
  if(fin||began||gen!==ttsGen)return;
  fin=true;clearTimeout(guard);u.onstart=u.onend=u.onerror=null;
  netFails++;netVoiceOff=performance.now()+Math.min(10,2*netFails)*60000;
  speechSynthesis.cancel();
  setTimeout(()=>{if(gen===ttsGen)ttsSpeak(t,pace,who,done,true);},150);
 },4000):0;
 speechSynthesis.speak(u);}
function speak(t,pace,who,done,lid){
 if(!t){done();return;}
 if(lid&&who&&voxchk.checked&&VOX.has(who+"/"+lid)){
  const a=new Audio("voices/"+who.replace(/ /g,"_")+"/"+lid+".mp3");
  liveClips.add(a);
  // Listener-chosen speed is not the farce nudge: an explicit choice
  // applies to real voices too, pitch preserved.
  a.playbackRate=SPD;a.preservesPitch=true;
  let fin=false;
  const ok=()=>{if(!fin){fin=true;liveClips.delete(a);done();}};
  const bad=()=>{if(!fin){fin=true;liveClips.delete(a);ttsSpeak(t,pace,who,done);}};
  a.onended=ok;a.onerror=bad;
  a.play().catch(bad);
  return;
 }
 ttsSpeak(t,pace,who,done);
}

// ---- the reading ----
const scriptEl=document.getElementById("script");
const scope=document.getElementById("scope");
const startbtn=document.getElementById("startbtn"),pausebtn=document.getElementById("pausebtn");
let idx=0,endAt=0,running=false,paused=false,token=0,pickedFrom=null;
function render(){
 let h="",act="";
 DATA.items.forEach((it,i)=>{
  if(it.act&&it.act!==act){act=it.act;h+='<div class="acthead">'+act+"</div>";}
  if(!it.t){h+='<div class="row sfx" data-i="'+i+'">\\u{1F514} (sound: '+it.x+')</div>';return;}
  const together=it.sim&&it.sim.length;
  const av=together?"\\u{1F5E3}":(DATA.avatars&&DATA.avatars[it.s]||"");
  const names=together?[it.s].concat(it.sim.map(p=>p.s)).join(" + "):it.s;
  h+='<div class="row" data-i="'+i+'"><span class="nm">'+av+" "+names+'.</span>'+esc(it.t)+"</div>";
 });
 scriptEl.innerHTML=h;
}
render();
function buildScope(){
 const add=(v,t)=>{const o=document.createElement("option");o.value=v;o.textContent=t;scope.appendChild(o);};
 add("all","From the top");
 [...new Set(DATA.items.map(it=>it.act).filter(Boolean))].forEach(a=>add("act:"+a,a));
}
buildScope();
// The cast page links straight to an act: ?act=2 preselects Act II.
const actQ=new URLSearchParams(location.search).get("act");
if(actQ){const want="act:Act "+["","I","II","III"][+actQ];
 if([...scope.options].some(o=>o.value===want))scope.value=want;}
function rangeFor(){
 const v=scope.value;
 if(v.startsWith("act:")){
  const a=v.slice(4);
  const idxs=DATA.items.map((it,i)=>[it,i]).filter(x=>x[0].act===a).map(x=>x[1]);
  return [idxs[0],idxs[idxs.length-1]+1];
 }
 return [0,DATA.items.length];
}
function mark(i){
 scriptEl.querySelectorAll(".row.now").forEach(r=>r.classList.remove("now"));
 const r=scriptEl.querySelector('.row[data-i="'+i+'"]');
 if(r){r.classList.add("now");r.scrollIntoView({block:"center",behavior:"smooth"});}
}
function step(){
 if(!running||paused)return;
 if(idx>=endAt){stop();return;}
 const t=++token,it=DATA.items[idx];
 mark(idx);
 if(!it.t){const w=playSfx(it.x);
  setTimeout(()=>{if(t===token&&running&&!paused){idx++;step();}},(w+200)/SPD);return;}
 const w=playSfx(it.x);
 setTimeout(()=>{if(t!==token||!running||paused)return;
  // Together partners sound at the same moment. A partner with a real
  // clip overlays fine; a robot partner saying the IDENTICAL words is
  // skipped, because browser TTS is single-channel and would just say
  // the line twice in a row (and sometimes froze the queue doing it).
  (it.sim||[]).forEach(p=>{
   if((voxchk.checked&&VOX.has(p.s+"/"+p.l))||p.t!==it.t)
    speak(p.t,p.p,p.s,()=>{},p.l);
  });
  speak(it.t,it.p,it.s,()=>{if(t===token&&running&&!paused){idx++;
   setTimeout(step,120);}},it.l);},w/SPD);
}
// The top-bar button is the read-through's transport: Play, then Pause,
// then Resume, always visible in the sticky bar. The floating corner
// button mirrors it for thumb reach, but pausing never requires aiming
// at a button that floats over tappable script rows.
function syncButtons(){
 startbtn.innerHTML=!running?"\\u{1F34D} Play"
  :(paused?"\\u25B6 Resume":"\\u23F8 Pause");
 pausebtn.style.display=running?"inline-block":"none";
 pausebtn.textContent=paused?"\\u25B6":"\\u23F8";
}
function start(from){
 const [a,b]=rangeFor();
 idx=from!=null?from:a;endAt=b;
 if(idx<a||idx>=b){idx=a;}
 running=true;paused=false;syncButtons();
 if(!AC)AC=new (window.AudioContext||window.webkitAudioContext)();
 if(AC.state==="suspended")AC.resume();
 try{const u=new SpeechSynthesisUtterance(" ");u.volume=0;speechSynthesis.speak(u);}catch(_){/**/}
 lockWake();step();
}
function stop(){running=false;paused=false;unlockWake();hush();token++;
 syncButtons();}
function togglePause(){
 if(!running)return;
 if(paused){paused=false;step();}
 else{paused=true;token++;hush();}
 syncButtons();
}
startbtn.onclick=()=>{running?togglePause():start(pickedFrom);};
scriptEl.addEventListener("click",e=>{
 const r=e.target.closest(".row");if(!r)return;
 const i=+r.dataset.i;
 if(running){token++;hush();idx=i;paused=false;syncButtons();setTimeout(step,120);}
 else{pickedFrom=i;mark(i);}
});
scope.onchange=()=>{if(running)stop();pickedFrom=null;};
pausebtn.onclick=togglePause;
let autoPaused=false;
document.addEventListener("visibilitychange",()=>{
 if(document.hidden&&running&&!paused){pausebtn.onclick();autoPaused=true;}
 else if(!document.hidden&&running){lockWake();
  if(paused&&autoPaused){autoPaused=false;pausebtn.onclick();}}});
let wake=null;
async function lockWake(){try{
 if("wakeLock" in navigator&&!wake){wake=await navigator.wakeLock.request("screen");
  wake.addEventListener("release",()=>{wake=null;});}}catch(_){/**/}}
function unlockWake(){if(wake){wake.release().catch(()=>{});wake=null;}}
// ---- dark screen (Chris, 2026-11-15) ----
// A phone must stay awake with the page in front for the mic and the voice
// to work, so the battery goes on a lit screen nobody is looking at. This
// covers the page in black (black pixels are off on an OLED phone) while
// the run carries on underneath. One tap shows how to get back; a double
// tap, or any key, brings the screen back. One tap alone does nothing, so
// a pocket or a stand cannot undo it or press what is underneath. It also
// lifts by itself when the run ends.
(function(){
 const d=document.getElementById("dark"),b=document.getElementById("darkbtn");
 if(!d||!b)return;
 let hintT=0,lastTap=-1e9;
 const hint=ms=>{d.classList.add("hint");clearTimeout(hintT);
  hintT=setTimeout(()=>d.classList.remove("hint"),ms);};
 const off=()=>{clearTimeout(hintT);d.classList.remove("on","hint");};
 b.onclick=()=>{d.classList.add("on");lastTap=-1e9;hint(4000);b.blur();
  try{SESS.dark=(SESS.dark||0)+1;}catch(_){/**/}};
 d.addEventListener("pointerup",e=>{e.preventDefault();
  const now=performance.now();
  if(now-lastTap<450){lastTap=-1e9;off();return;}
  lastTap=now;hint(2500);});
 d.addEventListener("touchmove",e=>e.preventDefault(),{passive:false});
 document.addEventListener("keydown",e=>{
  if(!d.classList.contains("on"))return;
  e.stopPropagation();e.preventDefault();off();},true);
 const stop0=stop;
 stop=function(){off();return stop0.apply(this,arguments);};
})();
</script></body></html>
"""


def build_read_through(speeches, outdir, build, cfg):
    """The extra cast member: the whole play as one listen-along page.
    Every speech in order, real voices where they exist, the same
    synthesized effects, tap-to-start-anywhere."""
    items = []
    for s in speeches:
        if s["speaker"] and s["say"]:
            ent = {"s": s["speaker"], "t": s["say"],
                   "l": line_id(s["speaker"], s["say"]),
                   "p": pace_of(s["text"]), "x": s["sfx"],
                   "act": s["act"]}
            # A together group is ONE moment here: the partners simply
            # sound at the same time, like on stage. (The practice
            # pages' wait-for-the-runner machinery has no place in a
            # listen-along and froze it.)
            if (s.get("gid") and items
                    and items[-1].get("gid") == s["gid"]):
                items[-1]["sim"].append(ent)
                continue
            if s.get("gid"):
                ent["gid"] = s["gid"]
                ent["sim"] = []
            items.append(ent)
        elif s["sfx"]:
            items.append({"s": "", "t": "", "x": s["sfx"],
                          "act": s["act"]})
    data = {"items": items, "voices": cfg["voices"],
            "avatars": cfg["avatars"]}
    html = (READ_TEMPLATE
            .replace("__BUILD__", build)
            .replace("__YEARTAG__", year_tag(cfg))
            .replace("__PLAY__", cfg["title"])
            .replace("__HOME__", cfg["home"])
            .replace("__DATA__", json.dumps(data, ensure_ascii=False)))
    path = os.path.join(outdir, cfg["prefix"] + "FULL_READ_THROUGH.html")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(html)
    print("%-14s %4d speeches -> %s"
          % ("READ THROUGH", len(items), path))


def build_play(cfg, outdir):
    # utf-8-sig: Windows editors and PowerShell love to prepend a BOM, and
    # an invisible byte glued to the first name silently drops that
    # character's every line.
    cast = [l.strip() for l in open(cfg["cast"], encoding="utf-8-sig")
            if l.strip()]
    speeches = parse(cfg["raw"], cast, cfg)
    loose = loose_words(speeches)
    os.makedirs(outdir, exist_ok=True)
    # The Full Script overlay reads the clean copy whole, in script order,
    # directions and act headings included (Chris, 2026-11-05): every
    # paragraph parse() kept, as written, one file per play.
    script, act = [], None
    for i, s in enumerate(speeches):
        if s["act"] != act:
            act = s["act"]
            script.append({"h": act})
        script.append({"i": i, "s": s["speaker"] or "", "t": s["text"]})
    script_name = cfg["prefix"] + "script.json"
    with open(os.path.join(outdir, script_name), "w", encoding="utf-8") as fh:
        json.dump(script, fh, ensure_ascii=False)
    print("== %s — by %s == (%d loose words get bounded leeway)"
          % (cfg["title"], cfg["author"], len(loose)))

    for name, members in load_tracks(cfg, cast):
        lines, prev = [], -1
        for i, s in enumerate(speeches):
            if s["speaker"] in members and s["say"]:
                # Everything between their last line and this one: the talk
                # and the noises they stand through on stage. Structured so
                # Full Scene mode can perform it, voice by voice.
                gap = []
                for g in speeches[prev + 1:i]:
                    # A together partner plays WITH the line, not before.
                    if s.get("gid") and g.get("gid") == s["gid"]:
                        continue
                    if g["speaker"] and g["say"]:
                        gap.append({"s": g["speaker"], "t": g["say"],
                                    "l": line_id(g["speaker"], g["say"]),
                                    "m": mood_of(g["text"]),
                                    "p": pace_of(g["text"]),
                                    "x": g["sfx"]})
                    elif g["sfx"]:
                        gap.append({"s": "", "t": "", "m": NEUTRAL,
                                    "p": 1.3, "x": g["sfx"]})
                body = s["text"]
                if body.upper().startswith(s["speaker"].upper()):
                    body = body[len(s["speaker"]):]
                rec = {"i": i, "act": s["act"], "say": s["say"],
                       "tx": body.lstrip(" .:").strip(),
                       "l": line_id(s["speaker"], s["say"]),
                       "page": s.get("page", 0),
                       "cue": cue_for(speeches, i), "gap": gap}
                if len(members) > 1:
                    # one actor, several characters: the line says which
                    rec["who"] = s["speaker"]
                if s.get("gid"):
                    rec["sim"] = [
                        {"s": g["speaker"], "t": g["say"],
                         "l": line_id(g["speaker"], g["say"]),
                         "m": mood_of(g["text"])}
                        for g in speeches
                        if g.get("gid") == s["gid"] and g is not s]
                lines.append(rec)
                prev = i
        if not lines:
            continue
        runs = runs_for(speeches, members)
        data = {"lines": lines, "runs": runs, "voices": cfg["voices"],
                "avatars": cfg["avatars"], "loose": loose,
                "alias": HEARD_AS}
        if len(members) > 1:
            data["mine"] = members
        build = datetime.datetime.now().strftime("%b %d, %I:%M %p")
        stem = cfg["prefix"] + name.replace(" ", "_")
        html = (TEMPLATE
                .replace("__TESTS__", json.dumps(tests_for(stem, lines)))
                .replace("__AVATAR__", cfg["avatars"].get(name, ""))
                .replace("__NAME__", name)
                .replace("__YEARTAG__", year_tag(cfg))
                .replace("__PLAY__", cfg["title"])
                .replace("__HOME__", cfg["home"])
                .replace("__COUNT__", str(len(lines)))
                .replace("__BUILD__", build)
                .replace("__SCRIPT__", script_name)
                .replace("__CHIME__", chime_b64())
                .replace("__BEAT__", chime_b64(BEAT))
                .replace("__DATA__", json.dumps(data, ensure_ascii=False)))
        path = os.path.join(outdir,
                            cfg["prefix"] + name.replace(" ", "_") + ".html")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(html)
        print("%-14s %4d lines, %2d scene-runs -> %s"
              % (name, len(lines), len(runs), path))

    build_read_through(
        speeches, outdir,
        datetime.datetime.now().strftime("%b %d, %I:%M %p"), cfg)


def main():
    keys = sys.argv[1:] or list(PLAYS)
    bad = [k for k in keys if k not in PLAYS]
    if bad:
        sys.exit("unknown play key(s) %s — known: %s"
                 % (", ".join(bad), ", ".join(PLAYS)))
    for k in keys:
        build_play(PLAYS[k], os.path.join("private", "handouts"))


if __name__ == "__main__":
    main()
