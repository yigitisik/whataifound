#!/usr/bin/env python3
"""Pre-render the registry into static HTML, and generate per-entry pages, llms.txt and the sitemap.

Why this exists
---------------
index.html used to ship an empty <main id="list"> that app.js filled in after fetching
data/entries.json. Google renders JS eventually, but the AI crawlers robots.txt explicitly
invites (GPTBot, ClaudeBot, PerplexityBot, CCBot) largely do not, so every one of them
arrived at a registry of AI discoveries that contained no AI discoveries.

This writes the entries into the markup that ships, so the content is there before a line
of JavaScript runs. data/entries.json stays the single source of truth; app.js still owns
search, filtering and re-rendering, and simply skips its first paint when the server-rendered
markup is already in place (see the data-prerendered flag on #list).

The card markup below is a port of card() in app.js and must stay in step with it: a
mismatch means the DOM visibly changes on hydration. verify-parity.py checks this.

    python3 scripts/build-site.py

Outputs (all git-tracked, all deployed):
    index.html          # <main id="list"> filled in, stats + updated date baked in
    finding/<id>.html   # one citable page per entry, with ClaimReview JSON-LD
    llms.txt            # markdown map of the registry for LLM crawlers
    sitemap.xml         # 3 core pages + one URL per entry

SITE must match index.html, methodology.html, visuals.html, robots.txt and build-feed.py.
"""
import html
import json
import math
import os
import re
import sys
from decimal import ROUND_HALF_UP, Decimal
# No datetime import on purpose: every date written by this script comes from
# data/entries.json. The output is committed and CI rebuilds it, so anything derived
# from the clock would make the build non-reproducible and fail the drift check on a
# later day. See build_sitemap().
from urllib.parse import quote, urlparse

import texmath

SITE = "https://whataifound.org"
# Where a reader is sent to contest a grade. Every finding page links here with the entry
# and its current grades prefilled, so a challenge arrives as a reviewable issue rather
# than an email. The repo URL is also hand-written in the static HTML headers and footers;
# this constant covers only what the build generates.
REPO = "https://github.com/yigitisik/whataifound"

# GitHub Discussions has to be switched on in repo settings before any /discussions URL
# resolves; until then every one of them 404s, which is worse than not offering the link.
# Flip this to True once it is enabled. DISCUSSION_CATEGORY must be a category that
# actually exists: "general" is created by default, "findings" is not.
DISCUSSIONS = False
DISCUSSION_CATEGORY = "general"

# Every page in the site, in nav order. One list so the nav, the sitemap and llms.txt
# cannot disagree about what exists; adding a page means adding a line here.
PAGES = [
    ("/", "Registry", "weekly", "1.0"),
    ("/review", "Review queue", "weekly", "0.6"),
    ("/visuals", "Visuals", "weekly", "0.7"),
    ("/methodology", "Methodology", "monthly", "0.7"),
    ("/contributors", "Contributors", "monthly", "0.5"),
]

# Pages that carry the shared chrome but do not belong in the nav. /account is a
# per-reader surface reached from the header control, and /privacy is a footer link
# rather than a destination, so putting either in the nav would crowd a bar that is
# already tight at 1180px. The flag is whether the page belongs in the sitemap: a
# privacy policy should be indexable, an account dashboard should not.
#   (path, in_sitemap, changefreq, priority)
CHROME_PAGES = [
    ("/privacy", True, "yearly", "0.2"),
    ("/account", False, None, None),
    # Indexable, and deliberately so: this is the page that answers "how do I contribute
    # without a GitHub account", which is the question the whole in-UI path exists for.
    ("/contribute", True, "monthly", "0.6"),
    # The door itself. Indexable for the same reason /contribute is: "how do I get an
    # account here" is a question worth answering from a search result. Not in PAGES,
    # because the nav is already tight at 1180px and this is reached from the header
    # control that sits four pixels away from where the nav would put it.
    ("/signin", True, "monthly", "0.3"),
    # Maintainers only. Every row on it comes from a session-authenticated request, so an
    # indexed copy would be an empty shell in search results.
    ("/admin", False, None, None),
    # Indexable, and not in the nav. It was in PAGES for exactly one build: .eyebrow is a
    # wrapping flex row, and a sixth item widened .pagenav enough to push the sign-in and
    # GitHub cluster onto a second line. check-mobile.py did not catch it because nothing
    # overflowed; the masthead just grew a row. The page is reached from the footer, which
    # is on every page including all 70 findings, and from the methodology page.
    ("/registries", True, "monthly", "0.4"),
    # The machine-readable surface, described for a human. /api/dataset, the bulk downloads
    # and the generated formats were each documented in a different place (docs/SCHEMA.md,
    # llms.txt, the footer), which meant a consumer had to already know what to look for.
    # Indexable and named by path on purpose: an agent looking for developer resources looks
    # for /developers before it reads prose.
    ("/developers", True, "monthly", "0.5"),
    # Not in the nav, and reached from the footer. Wanted for its own sake, since "how do I
    # report that an entry is wrong" is the question the correction path exists to answer,
    # and it is also the page anything checking whether this project is a real one goes to.
    ("/contact", True, "yearly", "0.3"),
]
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# ---------------------------------------------------------------- vocabulary
# The grading scales come from data/vocab.json, which is the single source of truth:
# these tables, app.js's copies, the methodology page and llms.txt are all derived from
# it, so a label or definition is edited in exactly one place. Array order is display
# order (strongest to weakest).
with open(os.path.join(ROOT, "data", "vocab.json")) as _f:
    VOCAB = json.load(_f)

VER = VOCAB["verification"]
AUT = VOCAB["autonomy"]
VER_LABEL = {v["slug"]: v["label"] for v in VER}
AUT_LABEL = {a["slug"]: a["label"] for a in AUT}

# Positions on the two axes of the evidence/autonomy matrix. Both are derived here so
# data/vocab.json stays the only place a grade is defined.
#
# Autonomy is a plain ladder, so rank comes straight from display order (documented in
# vocab.json as most-to-least AI-driven): reordering the vocabulary reorders the axis.
AUT_RANK = {a["slug"]: len(AUT) - 1 - i for i, a in enumerate(AUT)}

# Verification is NOT a plain ladder: three grades are negative findings, and they mean
# different things. "Already known" is a correct result that simply wasn't new, whereas
# "Disputed" and "Refuted" are evidence the claim is wrong. Ranking them 1-2 on the same
# scale as "Claimed" would put a refuted result above nothing at all, so the axis is
# signed instead: evidence for the claim above zero, evidence against it below.
# Formal outranks Independent here even though both carry rating 5 in vocab.json, since
# a machine-checked proof is the stronger of the two for this chart's purpose.
VER_SCORE = {
    "formal": 4, "independent": 3, "peer-reviewed": 3, "author-verified": 2,
    "claimed": 1, "known": -1, "disputed": -2, "refuted": -3,
}
_missing = [v["slug"] for v in VER if v["slug"] not in VER_SCORE]
if _missing:                      # a new grade must be placed deliberately, not defaulted
    raise SystemExit(f"VER_SCORE in build-site.py is missing: {', '.join(_missing)}")

# How each verification grade maps onto a schema.org Rating, so a machine reading
# ClaimReview gets the same ordering a reader gets from the pill colours. 5 = the
# claim stands up; 1 = it does not. "known" is a true result that is not new, so it
# sits mid-scale rather than at the bottom.
VER_RATING = {v["slug"]: (v["rating"], v["rating_label"]) for v in VER}

# Display names for the `field` values in use. A new field needs a line in vocab.json.
# The build refuses to run otherwise, rather than printing a raw slug like
# "computer-science" into a headline.
FIELD_LABEL = VOCAB["fields"]

# Where else a result is registered, and what that registration mechanically guarantees.
# Not a grade and not a ranking: a registration is evidence about one artifact, not a
# verdict on the finding, and an entry without one is not thereby weaker. Most of the
# registry is outside mathematics, where no such registry exists at all. Modelled on
# FIELD_LABEL rather than on the graded arrays, so a new registry needs no pill colour.
REGISTRY = VOCAB.get("registries") or {}

# What kind of record each registry keeps, which decides how a registration reads on a
# finding page. Three very different things were about to end up under one heading: a
# machine check of an artifact, a tracker of the problem's standing in the literature, and
# a parallel listing of the same result. Calling all three "machine-checked elsewhere"
# would have been false for two of them, so the role picks the heading.
#
# Medicine adds two more of the same kind of distinction. A trial registration fixes what a
# study said it would measure before it reported, and a regulatory record says a device may
# be sold; neither is a check of the result, and neither belongs under "also recorded at".
#
# Display order, not importance: the mechanical check is the load-bearing one, so it
# leads, and the parallel listing is the weakest evidence, so it closes.
REG_ROLE_HEADING = {
    "verification": "Machine-checked elsewhere",
    "trial": "Trial registration",
    "regulatory": "Regulatory authorization",
    "problem": "The open problem",
    "registry": "Also recorded at",
}
REG_ROLE_ORDER = list(REG_ROLE_HEADING)
# The short form for llms.txt, where the line has no room for a heading. Same roles, and
# validate_vocab() pins both tables to the vocabulary so neither can fall behind it.
REG_ROLE_SHORT = {
    "verification": "machine-checked record",
    "trial": "trial registration",
    "regulatory": "regulatory record",
    "problem": "open-problem record",
    "registry": "also listed at",
}

# What each source link is: the original work, the claim about it, or the case against.
# Not a grade - see the note in vocab.json. Array order is display order, and it is the
# order the rows appear in on a card, so it reads original work -> claim -> pushback.
SRC = VOCAB["source_kinds"]
SRC_ORDER = [k["slug"] for k in SRC]
SRC_LABEL = {k["slug"]: k["label"] for k in SRC}
SRC_CHIP = {k["slug"]: k["chip"] for k in SRC}

# What each recorded edit to an entry is. Not a grade either: it classifies a change,
# so that editorial rule 2 (never delete; downgrade and annotate) is visible on the
# site rather than only in the git log.
REV = VOCAB["revision_kinds"]
REV_LABEL = {k["slug"]: k["label"] for k in REV}
REV_CHIP = {k["slug"]: k["chip"] for k in REV}
# The build owns `added`: it synthesises one per entry from the `added` field, so it is
# the one kind an entry may not carry itself. Writing it by hand would either duplicate
# that row or backdate it, and neither is visible in a diff of a 3000-line data file.
REV_KIND_BUILD_OWNED = "added"
REV_KINDS_AUTHORABLE = [k["slug"] for k in REV if k["slug"] != REV_KIND_BUILD_OWNED]

# The three triage signals a reader can raise from the UI. Vocabulary rather than three
# hardcoded strings because they are named in four places that must agree: the buttons
# on a finding page, the counts on the review queue, the CHECK constraint in
# db/002_signals.sql, and the validation in api/signals.js. Only the first two are
# generated from here; the API gets them through api/_lib/registry.js, and the SQL
# names them literally, which is why validate_vocab() pins the list.
SIG = VOCAB["signal_kinds"]
SIG_ORDER = [k["slug"] for k in SIG]
SIG_LABEL = {k["slug"]: k["label"] for k in SIG}
SIG_SHORT = {k["slug"]: k["short"] for k in SIG}

LAB_LOGO = {
    "Anthropic": "assets/external-logos/anthropic.svg",
    "OpenAI": "assets/external-logos/openai.svg",
    "OpenAI / Harmonic": "assets/external-logos/openai.svg",
    "Google DeepMind": "assets/external-logos/deepmind.svg",
    "Google": "assets/external-logos/google.svg",
    "Axiom Math": "assets/external-logos/axiom.svg",
    "Epic Systems": "assets/external-logos/epic.svg",
    "Epic Systems / Microsoft Research / Yale School of Medicine": "assets/external-logos/epic.svg",
    "Harmonic": "assets/external-logos/harmonic.svg",
    "MIT": "assets/external-logos/mit.svg",
    "MIT / Broad Institute": "assets/external-logos/mit.svg",
    "MIT / Broad Institute / Harvard": "assets/external-logos/mit.svg",
    "MIT / Columbia / University of Washington": "assets/external-logos/mit.svg",
    "Microsoft Research": "assets/external-logos/microsoft.svg",
}
LAB_MARK = {
    "FutureHouse": ("F", "#7a5cd0"),
    "Lawrence Berkeley National Laboratory": ("LB", "#1d4e89"),
    "Independent": ("IN", "#7c7a72"),
}
DOMAIN_NAME = {
    "nature.com": "Nature", "arxiv.org": "arXiv", "news.ycombinator.com": "Hacker News",
    "en.wikipedia.org": "Wikipedia", "quantamagazine.org": "Quanta",
    "theregister.com": "The Register", "deepmind.google": "DeepMind",
    "spectrum.ieee.org": "IEEE Spectrum", "github.com": "GitHub",
    "ncbi.nlm.nih.gov": "NIH PMC", "techcrunch.com": "TechCrunch",
    "the-decoder.com": "The Decoder", "unite.ai": "Unite.AI", "hackmd.io": "HackMD",
    "allthings.how": "AllThings.how", "turingpost.com": "Turing Post",
    "techjacksolutions.com": "Tech Jacks", "nobelprize.org": "Nobel Prize",
    "actu.epfl.ch": "EPFL", "storage.googleapis.com": "DeepMind",
    # The card face shows this name instead of the link title, so an unmapped host
    # renders as a raw domain there and looks broken. Every host in entries.json
    # needs a line; the build warns when one is missing.
    "science.org": "Science", "biorxiv.org": "bioRxiv", "cell.com": "Cell",
    "pmc.ncbi.nlm.nih.gov": "NIH PMC", "iopscience.iop.org": "IOP",
    "pubs.rsc.org": "Materials Horizons", "blog.google": "Google",
    "microsoft.com": "Microsoft", "nasa.gov": "NASA", "nih.gov": "NIH",
    "news.mit.edu": "MIT News", "ox.ac.uk": "Oxford",
    "engineering.princeton.edu": "Princeton", "sakana.ai": "Sakana AI",
    "arcinstitute.org": "Arc Institute", "bakerlab.org": "Baker Lab",
    "evolutionaryscale.ai": "EvolutionaryScale", "insilico.com": "Insilico",
    "math.inc": "Math Inc.", "flywire.ai": "FlyWire", "scrollprize.org": "Vesuvius Challenge",
    "asimov.press": "Asimov Press", "physicsworld.com": "Physics World",
    "sciencedaily.com": "ScienceDaily", "officechai.com": "OfficeChai",
    "x.com": "X", "scottaaronson.blog": "Scott Aaronson",
    "terrytao.wordpress.com": "Terence Tao", "xenaproject.wordpress.com": "Kevin Buzzard",
    "simonwillison.net": "Simon Willison", "alexisgallagher.com": "Alexis Gallagher",
    "jacobianfun.org": "jacobianfun.org", "openai.com": "OpenAI",
    "journalofinfection.com": "Journal of Infection", "cam.ac.uk": "Cambridge",
    "cdn.openai.com": "OpenAI", "proofatlas.ai": "ProofAtlas",
    "scientificamerican.com": "Scientific American", "zenodo.org": "Zenodo",
    "openproblemgarden.org": "Open Problem Garden", "doi.org": "DOI",
    "vibemathed.com": "VibeMathed", "www-cdn.anthropic.com": "Anthropic",
    "chatgpt.com": "ChatGPT", "primegaps.axiommath.ai": "Axiom Math",
    "news.mcmaster.ca": "McMaster University", "alpo.ge": "Levent Alpöge",
    "researchgate.net": "ResearchGate",
    "thelancet.com": "The Lancet", "nejm.org": "NEJM", "ai.nejm.org": "NEJM AI",
    "medrxiv.org": "medRxiv", "frontiersin.org": "Frontiers",
    "lunduniversity.lu.se": "Lund University", "ascopost.com": "The ASCO Post",
    "healthcaredive.com": "Healthcare Dive", "contagionlive.com": "Contagion Live",
    "research.google": "Google Research",
    "aclanthology.org": "ACL Anthology", "xianqin.org": "Xianqin",
    "phys.org": "Phys.org", "siliconangle.com": "SiliconANGLE",
}


def enc_uri_component(s):
    """JavaScript's encodeURIComponent, which urllib.parse.quote is not.

    quote() percent-encodes ! ' ( ) *; encodeURIComponent leaves them alone. app.js
    uses encodeURIComponent on youtube_id, so quote() would emit different bytes and
    fail verify-parity on any id containing those characters.
    """
    return quote(str(s), safe="!'()*-._~")


def esc(s):
    """The exact escape app.js's esc() performs: & < > " and nothing else.

    Notably NOT html.escape(), which also encodes ' as &#x27;, which would make the
    server-rendered markup differ from the client-rendered markup on any entry with
    an apostrophe, which is most of them.
    """
    if s is None:
        return ""
    return (str(s).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


def prose(s):
    """Entry prose as HTML: esc() on the words, MathML for each \\(formula\\).

    The port of prose() in app.js. card() runs every prose field through it, so the
    card parity check in verify-parity.py covers this too. See scripts/texmath.py.
    """
    return texmath.prose(s, esc)


# The same prose with each formula as readable Unicode, for surfaces that cannot carry
# markup: meta descriptions and JSON-LD. Python-only; app.js never needs it.
plain = texmath.plain


def attr(s):
    """Escape for an HTML attribute in a hand-written template (not a card() port)."""
    return html.escape(str(s or ""), quote=True)


def json_ld(obj):
    """Serialise a JSON-LD graph for embedding in a <script> block.

    Inside <script>, the HTML parser looks for the literal "</script" before the JSON
    parser ever sees the text, so an entry whose title or claim contained "</script>"
    would terminate the block early and inject the remainder as markup. The escape is
    on the JSON string level (\\u003c is the same character to a JSON reader), so the
    structured data is unchanged for consumers. <!-- and --> get the same treatment,
    since they can also confuse the parser inside a script element.

    The registry is a single hand-maintained file, so this is defence in depth rather
    than a live hole, but the whole point of the pipeline is that adding an entry
    means editing JSON and nothing else, and that has to stay true for any string.
    """
    return (json.dumps(obj, indent=2, ensure_ascii=False)
            .replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026"))


# ------------------------------------------------------------ card() port
# Everything from here to card() mirrors app.js line for line. Whitespace matters:
# it is reproduced so a diff against the hydrated DOM is empty.

def lab_mark(lab):
    src = LAB_LOGO.get(lab)
    if src:
        return (f'<span class="labchip img" aria-hidden="true"><img src="{esc(src)}" '
                f'alt="" width="19" height="19" loading="lazy" decoding="async"></span>')
    if lab in LAB_MARK:
        t, c = LAB_MARK[lab]
    else:
        t, c = (lab or "?").strip()[:1].upper(), "#7c7a72"
    return f'<span class="labchip" style="--lc:{c}" aria-hidden="true">{esc(t)}</span>'


def domain_of(url):
    try:
        h = urlparse(url).hostname or ""
        h = re.sub(r"^www\.", "", h)
        return DOMAIN_NAME.get(h, h)
    except Exception:
        return ""


def ref_row(s):
    dom = domain_of(s.get("url", ""))
    label = s.get("label") or ""
    i = label.find(": ")
    if i > 0 and label[:i].strip().lower() == dom.lower():
        label = label[i + 2:]
    return (f'<a class="ref" href="{esc(s.get("url"))}" target="_blank" rel="noopener">'
            f'<span class="ref-dom">{esc(dom)}</span><span class="ref-t">{esc(label)}</span>'
            f'<span class="ref-a">↗</span></a>')


# --- port of receipts() and groupedRefs() in app.js. Keep the markup identical;
# verify-parity.py diffs the two and fails the build on any drift.
RECEIPT_MAX = 3


def receipts(e):
    """The card face: what each link is, without opening the disclosure."""
    src = e.get("sources") or []
    rows = ""
    for kind in SRC_ORDER:
        of = [s for s in src if s.get("kind") == kind]
        if not of:
            # A missing challenge is the one absence worth stating.
            if kind == "challenge":
                rows += (f'<div class="rc-row"><dt class="rc-k k-{esc(kind)}">{esc(SRC_CHIP[kind])}</dt>'
                         f'<dd class="rc-v rc-none">none linked</dd></div>')
            continue
        # Visible text is the domain; the full title becomes the accessible name and
        # hover text, so two papers from the same host are still tellable apart.
        shown = "".join(
            f'<a class="rc-l" href="{esc(s.get("url"))}" target="_blank" rel="noopener" '
            f'title="{esc(s.get("label"))}" aria-label="{esc(s.get("label"))}">'
            f'{esc(domain_of(s.get("url", "")))}'
            f'<span class="rc-a" aria-hidden="true">↗</span></a>'
            for s in of[:RECEIPT_MAX])
        extra = (f'<span class="rc-more">+{len(of) - RECEIPT_MAX}</span>'
                 if len(of) > RECEIPT_MAX else "")
        rows += (f'<div class="rc-row"><dt class="rc-k k-{esc(kind)}">{esc(SRC_CHIP[kind])}</dt>'
                 f'<dd class="rc-v">{shown}{extra}</dd></div>')
    return f'<dl class="receipts">{rows}</dl>' if rows else ""


def grouped_refs(src):
    """The same links inside the disclosure, grouped and with their full titles."""
    out = ""
    for kind in SRC_ORDER:
        of = [s for s in (src or []) if s.get("kind") == kind]
        if not of:
            continue
        out += (f'<div class="field reveal kind k-{esc(kind)}"><b>{esc(SRC_LABEL[kind])}</b>'
                f'<div class="refs">{"".join(ref_row(s) for s in of)}</div></div>')
    return out


def page_nav(current):
    """The bar that links every page to every other page.

    Before this, each sub-page could only go back to the registry, so getting from the
    review queue to the contributors page meant two hops through the homepage. It is
    generated from PAGES rather than hand-written into five files, because five
    hand-maintained copies of a nav is five chances for one to fall out of date.

    `current` is the path of the page being built, or None on finding pages, which are
    below all of these rather than beside them.
    """
    # One link per line: .pagenav is inline-flex, so the whitespace is not rendered, and
    # adding or renaming a destination shows as one line rather than as the whole nav.
    items = [f'<a href="{path}"'
             + (' aria-current="page"' if path == current else "")
             + f'>{esc(label)}</a>'
             for path, label, _, _ in PAGES]
    # The carriage: one bar that chrome.js slides under whichever link the mouse is on and
    # parks under the current page. Empty and hidden until it has been measured, so with
    # no script the aria-current tab is the whole signal, as it always was.
    items.append('<span class="pn-ink" aria-hidden="true"></span>')
    return (f'<nav class="pagenav" aria-label="Site">{NL}'
            + NL.join(items) + f'{NL}</nav>')


# ------------------------------------------------------------------ shared chrome
# One definition, used two ways: injected between the HEADER/FOOTER markers in the five
# hand-written pages, and called directly by entry_page(). 404.html is the documented
# exception and carries its own inlined copy, so it still renders if styles.css fails.
#
# THE RULE, if you add to the chrome: it is emitted one element per line, and you may
# break only between children of a flex container, a grid container, or a block-level
# element. Never between inline children. Whitespace-only text nodes are dropped between
# flex and grid items and collapse away between block siblings, but between inline
# elements a newline renders as a space and moves the layout. The interior of any <p> is
# where this bites, and those are left whole on purpose.
#
# Checked against styles.src.css: .eyebrow flex, .brand inline-flex, .pagenav inline-flex,
# .eyebrow-right flex, .doors inline-flex, .theme-seg inline-flex, .about-grid grid,
# .about-links flex, footer, .about-col and .about-fine block.
NL = "\n"

# The gradient id has to be unique within a page (a duplicate collides and the second
# mark renders blank), so this is the only place a page gets one.
# Broken per element: whitespace outside <text> is not rendered in SVG, so a change to one
# path shows as one line rather than swapping the whole 830-byte mark.
BRAND_MARK = NL.join([
    '<svg class="mark" viewBox="0 0 24 24" width="21" height="21" aria-hidden="true">',
    '<defs><linearGradient id="mk-i" x1="0" y1="0" x2="1" y2="1">'
    '<stop offset="0" stop-color="#5aa9e6"/>'
    '<stop offset="0.5" stop-color="#7c6cf0"/>'
    '<stop offset="1" stop-color="#d98a4a"/>'
    '</linearGradient></defs>',
    '<path class="m1a" d="M2.6 12 L12 2.6 L21.4 12" fill="none" stroke="url(#mk-i)"'
    ' stroke-opacity="0.75" stroke-width="1.5" stroke-linejoin="round" stroke-linecap="round"/>',
    '<path class="m1b" d="M2.6 12 L12 21.4 L21.4 12" fill="none" stroke="currentColor"'
    ' stroke-width="1.5" stroke-linejoin="round" stroke-linecap="round"/>',
    '<path class="m2" d="M6.9 8.75 L17.1 8.75 L18.35 10.05 L5.65 10.05 Z" fill="url(#mk-i)"'
    ' fill-opacity="0.75"/>',
    '<path class="m3" d="M9.9 11.4 h4.2 v1.1 h-1.35 v4.4 h1.35 v1.1 h-4.2 v-1.1 h1.35 v-4.4'
    ' h-1.35 z" fill="url(#mk-i)"/>',
    '</svg>',
])

# The four-colour G, the only form Google's branding guidelines permit on a sign-in
# control. It is the one place on the site where a mark is not drawn in currentColor, and
# that is the point: it names the provider before the click rather than after it. Same
# geometry as assets/external-logos/google.svg, which the registry uses for Google as a
# lab; here it is doing the other job the mark does, and the two never appear together.
GOOGLE_MARK = (
    '<svg viewBox="0 0 24 24" width="17" height="17" aria-hidden="true">'
    '<path fill="#4285F4" d="M22.56 12.25c0-.78-.07-1.53-.2-2.25H12v4.26h5.92c-.26 1.37-1.04'
    ' 2.53-2.21 3.31v2.77h3.57c2.08-1.92 3.28-4.74 3.28-8.09z"/>'
    '<path fill="#34A853" d="M12 23c2.97 0 5.46-.98 7.28-2.66l-3.57-2.77c-.98.66-2.23'
    ' 1.06-3.71 1.06-2.86 0-5.29-1.93-6.16-4.53H2.18v2.84C3.99 20.53 7.7 23 12 23z"/>'
    '<path fill="#FBBC05" d="M5.84 14.09c-.22-.66-.35-1.36-.35-2.09s.13-1.43.35-2.09V7.07H2.18'
    'C1.43 8.55 1 10.22 1 12s.43 3.45 1.18 4.93l2.85-2.22.81-.62z"/>'
    '<path fill="#EA4335" d="M12 5.38c1.62 0 3.06.56 4.21 1.64l3.15-3.15C17.45 2.09 14.97 1 12'
    ' 1 7.7 1 3.99 3.47 2.18 7.07l3.66 2.84c.87-2.6 3.3-4.53 6.16-4.53z"/></svg>')

GH_MARK = (
    '<svg viewBox="0 0 16 16" width="18" height="18" aria-hidden="true"><path fill="currentColor"'
    ' fill-rule="evenodd" d="M8 0C3.58 0 0 3.58 0 8c0 3.54 2.29 6.53 5.47 7.59.4.07.55-.17.55-.38'
    ' 0-.19-.01-.82-.01-1.49-2.01.37-2.53-.49-2.69-.94-.09-.23-.48-.94-.82-1.13-.28-.15-.68-.52'
    '-.01-.53.63-.01 1.08.58 1.23.82.72 1.21 1.87.87 2.33.66.07-.52.28-.87.51-1.07-1.78-.2-3.64'
    '-.89-3.64-3.95 0-.87.31-1.59.82-2.15-.08-.2-.36-1.02.08-2.12 0 0 .67-.21 2.2.82.64-.18 1.32'
    '-.27 2-.27.68 0 1.36.09 2 .27 1.53-1.04 2.2-.82 2.2-.82.44 1.1.16 1.92.08 2.12.51.56.82 1.27'
    '.82 2.15 0 3.07-1.87 3.75-3.65 3.95.29.25.54.73.54 1.48 0 1.07-.01 1.93-.01 2.2 0 .21.15.46'
    '.55.38A8.01 8.01 0 0 0 16 8c0-4.42-3.58-8-8-8z"/></svg>')

# Page counts and Core Web Vitals, the same block the hand-written pages carry. A finding
# page is what an answer engine links to, so without it a visit from a chat lands
# uncounted. The two stubs are inline scripts the CSP allows by hash, so they must stay
# byte-identical to index.html's or check-integrity.py stops the build.
ANALYTICS = NL.join([
    '<!-- Vercel Web Analytics + Speed Insights (see index.html for notes). -->',
    '<script>window.va=window.va||function(){(window.vaq=window.vaq||[]).push(arguments);};</script>',
    '<script defer src="/_vercel/insights/script.js"></script>',
    '<script>window.si=window.si||function(){(window.siq=window.siq||[]).push(arguments);};</script>',
    '<script defer src="/_vercel/speed-insights/script.js"></script>',
])

# Light / System / Dark. Wired by chrome.js, which loads on every page: app.js owns 47 KB
# of filtering and charts and is not on the sub-pages, which is exactly why the switcher
# used to be missing from them.
THEME_SEG = NL.join([
    '<span class="theme-seg" role="group" aria-label="Colour theme">',
    '<button type="button" class="th" data-mode="light" aria-label="Light theme"'
    ' aria-pressed="false" title="Light">'
    '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"'
    ' stroke-linecap="round" aria-hidden="true"><circle cx="12" cy="12" r="4.2"/>'
    '<path d="M12 2.5v2.3M12 19.2v2.3M4.4 4.4l1.6 1.6M18 18l1.6 1.6M2.5 12h2.3M19.2 12h2.3'
    'M4.4 19.6l1.6-1.6M18 6l1.6-1.6"/></svg></button>',
    '<button type="button" class="th" data-mode="system" aria-label="System theme"'
    ' aria-pressed="false" title="System">'
    '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"'
    ' stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
    '<rect x="3" y="4" width="18" height="12.5" rx="2"/><path d="M8.5 20.5h7M12 16.5v4"/>'
    '</svg></button>',
    '<button type="button" class="th" data-mode="dark" aria-label="Dark theme"'
    ' aria-pressed="false" title="Dark">'
    '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"'
    ' stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
    '<path d="M20.5 13.3A8 8 0 1 1 10.7 3.5 6.3 6.3 0 0 0 20.5 13.3z"/></svg></button>',
    '</span>',
])


# The two doors, in one control: a pull request and signing in are the two equal ways in
# that CONTRIBUTING.md describes, so they read as a pair of alternatives rather than as two
# unrelated controls that happen to be adjacent.
#
# The sign-in half carries the word, and it is an accent *edge*, the same language
# .pagenav a[aria-current] uses, not a filled pill, so the GitHub door keeps its footing
# beside it. No Google mark: which provider signs you in is a property of the next screen,
# which is also why this points at /signin rather than straight at Google.
#
# The row measures the same signed in and out. The word is wider than the identicon that
# replaces it, so .acct carries a min-width equal to the button's own width and nothing
# reflows when the session resolves.
SIGNIN_LINK = (
    '<a class="door door-in" href="/signin" data-signin'
    ' aria-label="Sign in" title="Sign in">'
    '<span>Sign in</span></a>')

DOORS_SEG = NL.join([
    '<span class="doors" role="group" aria-label="Ways to contribute">',
    f'<a class="door" href="{REPO}" target="_blank" rel="noopener"'
    ' aria-label="Source and pull requests on GitHub" title="Source on GitHub">'
    f'{GH_MARK}</a>',
    # chrome.js replaces the contents of this span with the account menu once /api/me
    # answers, so the identicon lands inside the segment where the G was.
    f'<span class="acct" data-acct>{SIGNIN_LINK}</span>',
    '</span>',
])


def site_header(current, extra_class=""):
    """The eyebrow every page carries: brand, nav, GitHub and the theme switcher.

    `current` is the page's path, or None on a finding page, which sits below the nav
    rather than beside it. `extra_class` carries the home page's intro animation hooks.
    """
    cls = ("eyebrow " + extra_class).strip()
    return NL.join([
        f'<div class="{esc(cls)}">',
        f'<a class="brand" href="/" aria-label="whataifound.org home">{BRAND_MARK}',
        f'<span class="wm">what<span class="ai">ai</span>found.org</span></a>',
        f'{page_nav(current)}',
        f'<span class="eyebrow-right">',
        # The two contribution doors, then the theme switcher, then the stamp: three
        # controls of falling consequence, left to right. Pre-rendered signed out, which
        # is what a crawler and a reader with no session both see. `return_to` is filled
        # in by chrome.js from the current URL, so signing in from a finding page comes
        # back to that page.
        f'{DOORS_SEG}',
        f'{THEME_SEG}',
        # There is deliberately no "last updated" stamp here. It was the one piece of
        # chrome that moved when the data moved, so adding a single registration to
        # data/entries.json rewrote the masthead of all 155 generated pages and buried
        # the real diff in them. The build date is still published, in feed.xml's
        # lastBuildDate, in GENERATED on /api/dataset and as sitemap lastmod, and the
        # footer citation carries the retrieval year for a reader who wants to cite.
        f'</span></div>',
    ])


def site_footer():
    """One footer on every page.

    Compact: a link index, one line of fine print and the operator line, under a rule
    rather than in a card. Colour lives in the column headings and the hover states. The reading pages (a finding,
    its sources and citation) end just above it, and a footer that competed for attention
    there was costing more than it gave. The editorial policy and the contribution pitch
    each have a page of their own, so the footer links to them instead of restating them.
    """
    # One line per element, per the rule on NL above. The columns are grid items and the
    # .about-links lists are flex containers, so every break here falls between flex, grid
    # or block children and none of them renders as a space. The prose paragraphs stay
    # whole: their content is inline, and breaking inside one would show up on the page.
    return NL.join([
        '<footer id="about">',
        '<div class="about-grid">',

        '<section class="about-col f-site">',
        '<h2 class="lbl">Registry</h2>',
        '<p class="about-links">',
        '<a href="/methodology">Methodology</a>',
        '<a href="/review">Review queue</a>',
        '<a href="/contributors">Contributors</a>',
        '<a href="/contact" title="Corrections, submissions, security and who maintains this">Contact</a>',
        # The only route to /privacy from a page that is not /account or /contribute.
        '<a href="/privacy">Privacy</a>',
        '</p>',
        '</section>',

        '<section class="about-col f-data">',
        '<h2 class="lbl">Data</h2>',
        '<p class="about-links">',
        '<a href="/data/entries.json" download>Download JSON</a>',
        '<a href="/api/dataset">API</a>',
        '<a href="/developers">Developers</a>',
        '<a href="/feed.xml">RSS</a>',
        '<a href="/feed.json">JSON Feed</a>',
        '</p>',
        '</section>',

        '<section class="about-col f-help">',
        '<h2 class="lbl">Contribute</h2>',
        '<p class="about-links">',
        '<a href="/contribute">Submit a check</a>',
        f'<a href="{REPO}/blob/main/GOVERNANCE.md" target="_blank" rel="noopener">Roles</a>',
        f'<a class="gh-link" href="{REPO}" target="_blank" rel="noopener">{GH_MARK}Repository</a>',
        '</p>',
        '</section>',

        # Outbound, on every page including every finding page. Linking to the
        # neighbours is what makes this the place to start rather than one of five
        # places to check. Generated from the registries map so the list cannot drift
        # from the one the finding pages and /registries render from.
        '<section class="about-col f-reg">',
        '<h2 class="lbl">Other registries</h2>',
        '<p class="about-links">',
        *[f'<a href="{esc(m["home"])}" target="_blank" rel="noopener">{esc(m["name"])}</a>'
          for m in REGISTRY.values()],
        '<a href="/registries">What each one checks</a>',
        '</p>',
        '</section>',

        '</div>',

        '<div class="about-fine">',
        '<p>An independent, volunteer editorial project. Grades are good-faith judgments from '
        'public information, provided "as is" without warranty, and may change as evidence '
        'emerges; nothing here is scientific, legal or investment advice. Not affiliated '
        'with or endorsed by any laboratory or company named; names and logos are their '
        'owners\' trademarks, used for identification only. Data under '
        '<a href="https://creativecommons.org/licenses/by/4.0/" target="_blank"'
        f' rel="noopener license">CC&nbsp;BY&nbsp;4.0</a> (<a href="{SITE}/LICENSE">license</a>).</p>',
        '<p class="cite">Cite as: whataifound.org (2026). <em>whataifound.org: A Registry of '
        'AI Scientific and Mathematical Discoveries.</em> Retrieved '
        f'<span id="cite-date">2026</span> from {SITE}/</p>',
        # The operator line, kept in step with the footer on isik.co: same identity, same
        # one-line descriptor, same sibling-project link. Naming the company is the point of
        # the sentence rather than decoration, which is the bar reader-facing copy has to
        # clear here, and it stays one line so the footer does not grow a paragraph.
        '<p class="colophon">© 2026 '
        '<a href="https://isik.co" target="_blank" rel="noopener">Isik &amp; Co.</a>'
        ' · Technology, manufacturing, consulting and trade · '
        '<a href="https://confusionmatrixpro.com" target="_blank" rel="noopener">'
        'confusionmatrixpro.com<span aria-hidden="true"> ↗</span></a></p>',
        '</div>',
        '</footer>',
    ])


HANDLE_RE = r"[a-z0-9]+(?:-[a-z0-9]+)*"
GITHUB_RE = r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?"


def person(p):
    """One credited person.

    The name links to their profile here if they have one and to GitHub otherwise: a site
    handle is an identity this project can speak to, and a profile crediting the same work
    beats an unrelated GitHub account.

    Both values become an href, so both are matched against their own character set rather
    than trusted. An ORCID gets a separate mark because it identifies a researcher rather
    than an account. The mark says the iD is self-reported: nothing here authenticates it
    through ORCID, and a bare iD mark reads as a claim that something did.
    """
    name = esc(p.get("name"))
    handle = str(p.get("handle") or "").lstrip("@")
    gh = str(p.get("github") or "").lstrip("@")

    if handle and re.fullmatch(HANDLE_RE, handle):
        name = f'<a href="/u/{esc(handle)}">{name}</a>'
    elif gh and re.fullmatch(GITHUB_RE, gh):
        name = (f'<a href="https://github.com/{esc(gh)}" target="_blank" '
                f'rel="noopener">{name}</a>')

    marks = ""
    orcid = str(p.get("orcid") or "")
    if re.fullmatch(r"[0-9]{4}-[0-9]{4}-[0-9]{4}-[0-9]{3}[0-9X]", orcid):
        marks += (f' <a class="credit-orcid" href="https://orcid.org/{esc(orcid)}" '
                  f'target="_blank" rel="noopener" '
                  f'title="ORCID {esc(orcid)}, self-reported">iD</a>')
    note = f' <span class="credit-note">{esc(p["note"])}</span>' if p.get("note") else ""
    # Inline content only, no list item. Two callers want this: credit_block() puts it in a
    # <ul> and wraps each in <li> itself, and the contributor roll puts it in a <p>. An <li>
    # returned from here landed inside that <p>, which is invalid and renders a stray list
    # marker hanging outside the card's padding.
    return f'{name}{marks}{note}'


def credit_block(e):
    """Who built this registry entry, as distinct from who made the discovery.

    `lab` and `humans` credit the discovery. These credit the people who put the record
    here and checked it, which is the currency the project pays contributors in. Rendered
    on finding pages only: card() is mirrored in app.js and enforced by verify-parity.py,
    and there is no reason to carry a second dual-maintained renderer for this.
    """
    rows = ""
    for field, label in (("contributors", "Contributed by"), ("reviewers", "Reviewed by")):
        people = e.get(field) or []
        if people:
            items = "".join(f'<li>{person(p)}</li>' for p in people)
            rows += (f'<div class="credit-row"><b>{label}</b>'
                     f'<ul>{items}</ul></div>')
    if not rows:
        return ""
    return (f'<h2 class="lbl">Credit</h2><div class="credit">{rows}</div>')


def history_block(e):
    """This entry's own history: when it arrived, and everything that moved since.

    Same merge and tiebreak as build_activity(), scoped to one entry: the authored
    `revisions` plus the single synthesised `added` event, newest first. Every entry has at
    least one row, so this is never empty.

    An entry that has never been regraded folds; one that has moved stays open, because a
    reader looking at a downgraded grade has to see that it was downgraded without opening
    anything. Folded, not dropped: a crawler that does not run scripts still reads it.

    Dates are absolute, never relative, for the reason at the top of this file.
    """
    events = [(r["date"], r["kind"], r.get("note", ""), r.get("url"))
              for r in (e.get("revisions") or [])]
    if e.get("added"):
        events.append((e["added"], REV_KIND_BUILD_OWNED,
                       f'Entered the registry graded '
                       f'{VER_LABEL.get(e["verification"], e["verification"])} and '
                       f'{AUT_LABEL.get(e["autonomy"], e["autonomy"])}.', None))
    if not events:
        return ""
    # Newest first, then by kind so a same-day pair is ordered deterministically: CI
    # rebuilds this file and diffs the bytes, so ties must not float.
    events.sort(key=lambda ev: (ev[0], ev[1]), reverse=True)

    rows = ""
    for date, kind, note, url in events:
        link = (f' <a class="hist-src" href="{esc(url)}" target="_blank" rel="noopener">'
                f'source ↗</a>') if url else ""
        rows += (f'\n    <li class="hist-row">'
                 f'<time class="hist-date" datetime="{esc(date)}">{esc(date)}</time>'
                 f'<span class="pill r r-{esc(kind)}">{esc(REV_CHIP.get(kind, kind))}</span>'
                 f'<span class="hist-note">{esc(note)}{link}</span></li>')
    foot = (f'\n  <p class="hist-foot">Entries are never deleted. A grade that does not '
            f'hold up is downgraded on the record, with the reason beside it.</p>')
    if e.get("revisions"):
        return (f'\n  <h2 class="lbl">History of this entry</h2>'
                f'\n  <ol class="hist">{rows}\n  </ol>{foot}')
    n = len(events)
    return (f'\n  <details class="fold">'
            f'\n  <summary>Entry history ({n} event{"" if n == 1 else "s"})</summary>'
            f'\n  <ol class="hist">{rows}\n  </ol>{foot}'
            f'\n  </details>')


def years_open(e):
    """Port of app.js yearsOpen(). How long the problem stood, derived, never stored.

    validate() has already rejected any entry whose date is not YYYY-MM-DD, so the slice
    is safe without a guard.
    """
    if e.get("year_posed") is None:
        return None
    n = int(str(e["date"])[:4]) - e["year_posed"]
    return n if n >= 0 else None


def open_meta(e):
    n = years_open(e)
    if n is None:
        return ""
    span = "same year" if n == 0 else f"open {n} yr{'' if n == 1 else 's'}"
    return f"<div><dt>Posed</dt><dd>{e['year_posed']} · {span}</dd></div>"


def video_rows(e, pad):
    """The click-to-load video facades, shared by card() and entry_page().

    Nothing is requested from YouTube until the play button is pressed; chrome.js swaps
    the facade for the iframe on click, on every page that can hold one. `pad` is the
    indent of the inner lines, so card() keeps the exact bytes verify-parity.py diffs
    against app.js while a finding page nests at its own depth.
    """
    p, q = " " * pad, " " * (pad - 2)
    return "".join(
        f'<div class="vid" data-yt="{esc(v["youtube_id"])}">\n'
        f'{p}<button class="vid-play" type="button" aria-label="Play video: {esc(v["label"])}">&#9654;</button>\n'
        f'{p}<span class="vid-meta"><span class="vid-t">{esc(v["label"])}</span>'
        f'<span class="vid-ch">{esc(v["channel"])}</span></span>\n'
        f'{p}<a class="vid-ext" href="https://www.youtube.com/watch?v={enc_uri_component(v["youtube_id"])}" '
        f'target="_blank" rel="noopener">YouTube ↗</a>\n'
        f'{q}</div>'
        for v in e["videos"])


def card(e):
    """Port of card() in app.js. Output must match it character for character."""
    def f(label, val):
        return f'<div class="field reveal"><b>{label}</b><p>{prose(val)}</p></div>' if val else ""

    checks = "".join(
        f'<p>{esc(c.get("who"))}: <em>{prose(c.get("outcome"))}</em>'
        + (f' · <a href="{esc(c["url"])}" target="_blank" rel="noopener">link ↗</a>' if c.get("url") else "")
        + "</p>"
        for c in (e.get("independent_checks") or []))

    def refs(arr):
        return '<div class="refs">' + "".join(ref_row(s) for s in (arr or [])) + "</div>"

    humans = (f'<p class="withppl"><span>With</span><b>{esc(", ".join(e["humans"]))}</b></p>'
              if e.get("humans") else "")
    tags = ('<div class="tags">'
            + "".join(f'<a class="tag-chip" href="/?tag={enc_uri_component(t)}">{esc(t)}</a>'
                      for t in e["tags"])
            + "</div>") if e.get("tags") else ""
    detail = f'<p class="detail">{prose(e["detail"])}</p>' if e.get("detail") else ""
    checks_block = (f'<div class="field checks reveal"><b>Independent checks</b>{checks}</div>'
                    if checks else "")
    sources_block = grouped_refs(e.get("sources"))
    disc_block = (f'<div class="field reveal"><b>Community discussion</b>{refs(e["discussion"])}</div>'
                  if e.get("discussion") else "")

    if e.get("videos"):
        videos_block = (f'<div class="field reveal"><b>Video explainers</b>\n'
                        f'          {video_rows(e, 12)}\n'
                        f'          <p class="vid-note">Nothing loads from YouTube until you press play.</p>\n'
                        f'        </div>')
    else:
        videos_block = ""

    return f'''<article class="entry" id="e-{esc(e["id"])}" data-ver="{esc(e["verification"])}">
    <div class="rail">
      <div class="lab">{lab_mark(e.get("lab"))}<span class="lab-name">{esc(e.get("lab"))}</span></div>
      <div class="rdate">{esc(e.get("date"))}</div>
      <div class="rpills">
        <span class="pill v v-{esc(e["verification"])}">{esc(VER_LABEL.get(e["verification"], e["verification"]))}</span>
        <span class="pill a a-{esc(e["autonomy"])}">{esc(AUT_LABEL.get(e["autonomy"], e["autonomy"]))}</span>
      </div>
      <dl class="rmeta">
        <div><dt>Model</dt><dd>{esc(e.get("model"))}</dd></div>
        <div><dt>Field</dt><dd>{esc(e.get("field"))}</dd></div>
        {open_meta(e)}
      </dl>
    </div>
    <div class="body">
      <h2><a class="entry-link" href="/finding/{esc(e["id"])}">{esc(e["title"])}</a><a class="permalink" href="#e-{esc(e["id"])}" data-permalink="e-{esc(e["id"])}" aria-label="Copy link to this entry" title="Copy link to this entry">#</a></h2>
      <p class="claim">{prose(e["claim"])}</p>
      {detail}
      {humans}
      {tags}
      {receipts(e)}
      <details>
        <summary>Novelty check, caveats &amp; sources</summary>
        {f("Novelty check", e.get("novelty_check"))}
        {f("Caveats", e.get("caveats"))}
        {checks_block}
        {sources_block}
        {disc_block}
        {videos_block}
      </details>
    </div>
  </article>'''


# ------------------------------------------------------------------ table view
# A hand-port of tableView() in app.js, byte for byte, and the third pair verify-parity.py
# guards. Both layouts are pre-rendered into #list and CSS shows one, because the table is
# the default view: rendering it client-side instead would mean either a visible swap from
# cards to table on every load, or putting the 143 KB of registry JSON back on the critical
# path to avoid one. Pre-rendering both costs about 18 KB and avoids both.
TABLE_COLS = [
    {"label": "Date", "sort": "date-desc", "alt": "date-asc"},
    {"label": "Finding", "sort": "title"},
    {"label": "Lab", "sort": "lab"},
    {"label": "Model"},
    {"label": "Verification", "sort": "evidence"},
    {"label": "Autonomy", "sort": "autonomy"},
    {"label": "Field"},
]


def table_view(entries, sort="date-desc", sortable=True):
    """Port of tableView() in app.js. Output must match it character for character.

    `sortable` is a hub-page concession and must stay default-true, or verify-parity.py
    starts comparing this against a tableView() that does not have the flag. The hub pages
    do not load app.js, so a sort button there is a control that looks live and is not;
    they render plain headers and leave sorting to the registry, which is the page that
    actually has the machinery.
    """
    head = ""
    for c in TABLE_COLS:
        if not c.get("sort") or not sortable:
            head += f'<th scope="col">{c["label"]}</th>'
            continue
        active = sort == c["sort"] or (c.get("alt") and sort == c.get("alt"))
        nxt = c["alt"] if (c.get("alt") and sort == c["sort"]) else c["sort"]
        direction = "none" if not active else ("ascending" if sort == "date-asc" else "descending")
        head += (f'<th scope="col" aria-sort="{direction}"><button type="button" class="th-sort'
                 f'{" on" if active else ""}" data-sort="{nxt}">{c["label"]}</button></th>')
    rows = "".join(
        f'''<tr>
      <td class="t-date">{esc(e.get("date"))}</td>
      <td class="t-title"><a href="/finding/{esc(e["id"])}">{esc(e["title"])}</a></td>
      <td title="{esc(e.get("lab"))}">{esc(e.get("lab"))}</td>
      <td title="{esc(e.get("model"))}">{esc(e.get("model"))}</td>
      <td><span class="pill v v-{esc(e["verification"])}">{esc(VER_LABEL.get(e["verification"], e["verification"]))}</span></td>
      <td><span class="pill a a-{esc(e["autonomy"])}">{esc(AUT_LABEL.get(e["autonomy"], e["autonomy"]))}</span></td>
      <td title="{esc(e.get("field"))}">{esc(e.get("field"))}</td>
    </tr>'''
        for e in entries)
    cols = "".join(f'<col class="c-{c}">'
                   for c in ["date", "title", "lab", "model", "ver", "aut", "field"])
    return (f'<div class="tablewrap"><table class="regtable">\n'
            f'    <caption class="vh">All findings in the registry, sortable by column.</caption>\n'
            f'    <colgroup>{cols}</colgroup>\n'
            f'    <thead><tr>{head}</tr></thead><tbody>{rows}</tbody></table></div>')


# ------------------------------------------------------------------ evidence matrix
# A hand-port of matrixCard() in app.js, byte for byte. The homepage leads with this chart,
# and the hero is pre-rendered for the same reason the entries are: the AI crawlers
# robots.txt invites do not run JavaScript, and a hero whose only content is an empty
# <div> tells them nothing. app.js still owns the copy visuals.html mounts.
#
# verify-parity.py runs the real matrixCard() under Node and diffs it against what this
# writes, so the two cannot drift silently. Change one, change the other, in the same PR.

# Autonomy is the axis this registry owns, so it is the colour key of both plots.
AUT_COLOR = {
    "autonomous": "var(--formal)", "ai-led": "var(--independent)",
    "collaborative": "var(--peer)", "ai-assisted": "var(--author)",
    "search-scaffold": "var(--disputed)", "retrieval": "var(--known)",
}

# One label per distinct verification score. Grades that share a score share a row, so the
# label names the row, not any single grade.
VROW = {4: "Formal", 3: "Independent / peer", 2: "Author verified", 1: "Claimed",
        -1: "Already known", -2: "Disputed", -3: "Refuted"}


def fixed1(x):
    """JS Number.prototype.toFixed(1).

    Not f"{x:.1f}": Python rounds halves to even, JS picks the larger n on a tie. Every
    coordinate on this chart is positive, so ROUND_HALF_UP against the exact binary value
    of the double reproduces toFixed. A half-pixel disagreement here is a parity failure.
    """
    return str(Decimal(x).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))


def matrix_card(entries):
    """The registry's two axes plotted against each other, as one <div class="qv-card">.

    `entries` must arrive in the order app.js's boot() sorts them (date descending): cell
    order follows first appearance, and a different order permutes the markup.
    """
    pts = [e for e in entries
           if VER_SCORE.get(e.get("verification")) is not None
           and AUT_RANK.get(e.get("autonomy")) is not None]
    missing = len(entries) - len(pts)
    if not pts:
        return ('<div class="qv-card"><h3 class="qv-title">Evidence vs. autonomy</h3>'
                '<p class="qv-empty">No entries carry both a verification grade and an '
                'autonomy grade yet.</p></div>')

    # Group by cell, keeping the entries so the tooltip can name them.
    cells = {}
    for e in pts:
        key = (AUT_RANK[e["autonomy"]], VER_SCORE[e["verification"]])
        cells.setdefault(key, {"ax": key[0], "vy": key[1], "list": []})["list"].append(e)

    # Axis domains come from the vocabulary, not the data, so an empty column or row still
    # shows: "nothing is autonomous and refuted" is a finding, and a chart that silently
    # dropped that column would hide it.
    ax_ranks = sorted(set(AUT_RANK.values()))
    vy_scores = sorted(set(VER_SCORE.values()))
    ax_min, ax_max = min(ax_ranks), max(ax_ranks)

    # Rows are positioned by their index in the score list, not by the score itself: the
    # scale skips 0 (there is no neutral grade), so spacing by value would leave a gap
    # twice the height of every other row straddling the zero line.
    W, H, PADL, PADR, PADT, PADB = 470, 310, 108, 12, 10, 70
    cw = (W - PADL - PADR) / (ax_max - ax_min + 1)
    ch = (H - PADT - PADB) / len(vy_scores)

    def cx(a):
        return PADL + (a - ax_min + 0.5) * cw

    def cy(v):
        return H - PADB - (vy_scores.index(v) + 0.5) * ch

    # Area-proportional radius: doubling the count doubles the ink, not the width.
    max_n = max(len(c["list"]) for c in cells.values())
    r_max = min(cw, ch) / 2 - 3

    def r_of(n):
        return max(3.5, r_max * math.sqrt(n / max_n))

    by_rank = {r: slug for slug, r in AUT_RANK.items()}

    # A single label per autonomy column, rotated: the full labels ("Search scaffold") do
    # not fit horizontally in a half-width card.
    label_y = H - PADB + 13
    xlabels = "".join(
        f'<text x="{fixed1(cx(a))}" y="{label_y}" class="mx-tick" text-anchor="end"'
        f' transform="rotate(-35 {fixed1(cx(a))} {label_y})">'
        f'{esc(AUT_LABEL.get(by_rank[a], by_rank[a]))}</text>'
        for a in ax_ranks)

    ylabels = "".join(
        f'<text x="{PADL - 9}" y="{fixed1(cy(v) + 3.5)}" class="mx-tick" text-anchor="end">'
        f'{esc(VROW.get(v, v))}</text>'
        for v in vy_scores)

    # Faint cell guides, plus the zero line: the boundary between evidence for a claim and
    # evidence against it is the one line on this axis worth drawing heavier.
    guides = "".join(
        f'<line x1="{PADL}" y1="{fixed1(cy(v))}" x2="{W - PADR}" y2="{fixed1(cy(v))}"'
        f' class="mx-guide"/>'
        for v in vy_scores)
    first_pos = next((i for i, v in enumerate(vy_scores) if v > 0), -1)
    if first_pos > 0:
        zero_y = H - PADB - first_pos * ch
        guides += (
            f'<line x1="{PADL}" y1="{fixed1(zero_y)}" x2="{W - PADR}" y2="{fixed1(zero_y)}"'
            f' class="mx-zero"/>'
            f'<text x="{W - PADR}" y="{fixed1(zero_y - 4)}" class="mx-zlab"'
            f' text-anchor="end">supports the claim ↑</text>'
            f'<text x="{W - PADR}" y="{fixed1(zero_y + 11)}" class="mx-zlab"'
            f' text-anchor="end">counts against it ↓</text>')

    dots = ""
    for c in cells.values():
        n = len(c["list"])
        slug = by_rank[c["ax"]]
        col = AUT_COLOR.get(slug, "var(--muted)")
        names = " · ".join(x["title"] for x in c["list"][:4]) + (
            f" · +{n - 4} more" if n > 4 else "")
        vlab, alab = VROW.get(c["vy"], c["vy"]), AUT_LABEL.get(slug)
        s = "" if n == 1 else "s"
        dots += (
            f'<circle cx="{fixed1(cx(c["ax"]))}" cy="{fixed1(cy(c["vy"]))}"'
            f' r="{fixed1(r_of(n))}"'
            f' fill="{col}" class="mx-dot" tabindex="0" role="img"'
            f' data-title="{esc(f"{alab} · {vlab}")}"'
            f' data-aut="{esc(f"{n} finding{s}")}"'
            f' data-autcol="{col}"'
            f' data-open="{esc(names)}"'
            f' aria-label="{esc(f"{alab}, {vlab}: {n} finding{s}.")}"></circle>')
        if n >= 4:
            dots += (f'<text x="{fixed1(cx(c["ax"]))}" y="{fixed1(cy(c["vy"]) + 3.5)}"'
                     f' class="mx-n" text-anchor="middle">{n}</text>')

    mid_y = (PADT + (H - PADB)) / 2
    axis_titles = (
        f'<text x="{(PADL + (W - PADR)) // 2}" y="{H - 4}" class="sc-axis"'
        f' text-anchor="middle">More AI-driven →</text>'
        f'<text x="10" y="{fixed1(mid_y)}" class="sc-axis" text-anchor="middle"'
        f' transform="rotate(-90 10 {fixed1(mid_y)})">Better evidence →</text>')

    top = sorted(cells.values(), key=lambda c: len(c["list"]), reverse=True)[:3]
    summary = "; ".join(
        f'{AUT_LABEL.get(by_rank[c["ax"]])} and {VROW.get(c["vy"], c["vy"])}: {len(c["list"])}'
        for c in top)
    label = (f"Matrix of verification against autonomy for {len(pts)} findings. "
             f"Circle area is the number of findings in each combination. "
             f"Largest groups: {summary}.")
    note = (f'<p class="qv-foot">{missing} entr{"y" if missing == 1 else "ies"} not shown '
            f'(unrecognised grade).</p>') if missing else ""

    return ('<div class="qv-card"><h3 class="qv-title">Evidence vs. autonomy</h3>'
            '<div class="sc-wrap">'
            f'<svg class="sc" viewBox="0 0 {W} {H}" role="img" aria-label="{esc(label)}"'
            ' preserveAspectRatio="xMidYMid meet">'
            + guides + xlabels + ylabels + axis_titles + dots + '</svg>'
            '<div class="sc-tip" hidden aria-hidden="true"></div>'
            '</div>'
            f'<p class="qv-foot">Circle area = findings in that combination. '
            f'All {len(pts)} entries carry both grades.</p>'
            + note + '</div>')


# ------------------------------------------------------- chart builders (ported)
# Ports of hbarsHtml(), yearCard() and topicCard() in app.js, which owns the copies
# /visuals mounts. Both implementations render the same two cards on two pages of the
# same site, so verify-parity.py diffs them the way it already does for matrixCard().


def js_round(x):
    """JS Math.round: ties go up, where Python's round() goes to even.

    round(0.5) is 0 in Python and 1 in JS, and a bar width one percent out is a parity
    failure. Every value here is a non-negative ratio, so floor(x + 0.5) is exactly the
    spec definition over the range that can actually occur.
    """
    return math.floor(x + 0.5)


# Chart labels for the `field` slugs, duplicated from FIELD_SHORT in app.js for the same
# reason DOMAIN_NAME is: the chart is rendered by both, so both need the table. These are
# deliberately NOT vocab.json's `fields` names, which are the prose forms used on the
# methodology page and in llms.txt: a 138px label column cannot hold "Materials science".
# Adding a field means adding it to both files; verify-parity.py fails if they disagree.
FIELD_SHORT = {
    "mathematics": "Mathematics", "computer-science": "Computer science",
    "biology": "Biology", "materials": "Materials", "physics": "Physics",
    "chemistry": "Chemistry", "medicine": "Medicine", "neuroscience": "Neuroscience",
    "astronomy": "Astronomy", "archaeology": "Archaeology", "engineering": "Engineering",
    "climate": "Climate", "economics": "Economics",
}


def hbars_html(rows, name):
    """Port of app.js hbarsHtml(). Rows are (label, count, swatch, title, cls)."""
    rows = [tuple(r) + (None,) * (5 - len(r)) for r in rows]
    top = max([r[1] for r in rows] + [1])
    label = name + ". " + "; ".join(f"{l}: {c}" for l, c, _, _, _ in rows)
    out = f'<div class="hbars" role="img" aria-label="{esc(label)}">'
    for l, c, sw, tt, cls in rows:
        swatch = f'<i class="sw" style="background:{sw}"></i>' if sw else ""
        out += (f'<div class="hbar{" " + cls if cls else ""}"'
                f' title="{esc(tt or f"{l}: {c}")}">'
                f'<span class="hbar-label">{swatch}{esc(l)}</span>'
                f'<span class="hbar-track"><span class="hbar-fill"'
                f' style="width:{js_round(c / top * 100)}%"></span></span>'
                f'<span class="hbar-val">{c}</span></div>')
    return out + "</div>"


def year_card(entries):
    """Port of app.js yearCard(). Findings per year, empty years drawn not skipped."""
    years = [int(e["date"][:4]) for e in entries]
    by_year = [(y, years.count(y)) for y in range(min(years), max(years) + 1)]
    ymax = max([c for _, c in by_year] + [1])
    label = "Findings per year. " + "; ".join(f"{y}: {c}" for y, c in by_year)
    bars = f'<div class="vbars" role="img" aria-label="{esc(label)}">'
    for y, c in by_year:
        bars += (f'<div class="vbar" title="{y}: {c} finding{"" if c == 1 else "s"}">'
                 f'<span class="vbar-val">{c}</span>'
                 f'<span class="vbar-fill"'
                 f' style="height:{max(js_round(c / ymax * 72), 2)}px"></span>'
                 f'<span class="vbar-x">\'{str(y)[2:]}</span></div>')
    bars += "</div>"
    return ('<div class="qv-card"><h3 class="qv-title">Findings per year</h3>'
            + bars + "</div>")


def topic_card(entries, cap=0, cls=""):
    """Port of app.js topicCard(). `cap` is a height budget, not a ranking.

    The tail aggregates into one labelled row rather than being dropped, so the column
    still sums to the registry. /visuals passes 0 and gets every topic; the home page
    passes a cap, because the card is a quarter of the width there.
    """
    counts = {}
    for e in entries:
        if e.get("field") is not None:
            counts[e["field"]] = counts.get(e["field"], 0) + 1
    # Stable sort on count descending, so ties keep first-appearance order, which is
    # what Array.prototype.sort gives app.js over the same entry order.
    rows = [(FIELD_SHORT.get(f, f), c)
            for f, c in sorted(counts.items(), key=lambda kv: -kv[1])]
    head = rows[:cap - 1] if cap and len(rows) > cap else rows
    rest = rows[len(head):]
    out = list(head)
    if rest:
        out.append((f"+{len(rest)} more topics", sum(c for _, c in rest), None,
                    f"{len(rest)} further topics: "
                    + ", ".join(f"{l} ({c})" for l, c in rest), "is-rollup"))
    return (f'<div class="qv-card{" " + cls if cls else ""}">'
            '<h3 class="qv-title">By topic area</h3>'
            + hbars_html(out, "By topic area") + "</div>")


def evidence_card(entries):
    """The evidence chain: how many entries link each kind of source.

    Counted per entry rather than per link: "how many findings have an original work behind
    them" is the question, and one paper cited twice is not two papers.

    Scaled to the registry, not to the tallest row, because this is coverage rather than a
    ranking: a bar is the share of entries carrying that kind of link at all, so a kind
    nearly every entry has must read as nearly full and a rare one as nearly empty. Rows follow vocabulary order
    (original work, claim, pushback), not count order, because that sequence is the point.

    Rows use the short `chip` form: the label column is 86px in the home page's strip and
    "Independent commentary" ellipsises. The long form stays in the tooltip and aria-label.

    Ported in app.js as evidenceCard(); verify-parity.py diffs the two.
    """
    n = len(entries)
    per_kind = {k: 0 for k in SRC_ORDER}
    for e in entries:
        for kind in {s.get("kind") for s in (e.get("sources") or [])}:
            if kind in per_kind:
                per_kind[kind] += 1
    label = ("Entries linking each kind of source, out of " + str(n) + ". "
             + "; ".join(f"{SRC_LABEL[k]}: {per_kind[k]}" for k in SRC_ORDER))
    bars = f'<div class="hbars" role="img" aria-label="{esc(label)}">'
    for k in SRC_ORDER:
        c = per_kind[k]
        bars += (f'<div class="hbar" title="{esc(SRC_LABEL[k])}: {c} of {n} entries">'
                 f'<span class="hbar-label">'
                 f'<i class="sw" style="background:var(--src-{esc(k)})"></i>'
                 f'{esc(SRC_CHIP[k])}</span>'
                 f'<span class="hbar-track"><span class="hbar-fill"'
                 f' style="width:{js_round(c / n * 100)}%"></span></span>'
                 f'<span class="hbar-val">{c}</span></div>')
    bars += "</div>"
    no_challenge = n - per_kind.get("challenge", 0)
    return ('<div class="qv-card"><h3 class="qv-title">Evidence chain</h3>' + bars
            + f'<p class="qv-foot">Of {n} entries. '
              f'<a href="/review">{no_challenge} link no counterargument</a>: '
              f'a gap, not a consensus.</p></div>')


def standing_card(entries, cap, cls=""):
    """How long each problem had stood before it fell.

    The one place the registry can say something about the problems rather than about the
    systems that closed them. Longest first, then newest result, then id: the same
    deterministic shape as the activity feed, and for the same reason (CI diffs these
    bytes and ties must not float).

    `cap` is a height budget like topic_card()'s: the home page shows four in a
    quarter-width card, /visuals shows more across the full row. `cls` is unused here for
    the same reason topic_card()'s is: nothing pre-renders the wide variant, but the two
    implementations have to read as the same function or the parity check stops being
    obvious to whoever edits one of them.
    """
    spans = [(years_open(e), e) for e in entries if years_open(e) is not None]
    standing = sorted(spans, key=lambda p: (p[0], p[1].get("date", ""), p[1].get("id", "")),
                      reverse=True)
    rows = ""
    for yrs, e in standing[:cap]:
        rows += (f'<li><a href="/finding/{esc(e["id"])}">'
                 f'<b>{yrs} yr</b><span>{esc(e["title"])}</span>'
                 f'<em>posed {e["year_posed"]} · {esc(e.get("model") or "Unknown")}</em>'
                 f'</a></li>')
    return (f'<div class="qv-card{" " + cls if cls else ""}">'
            '<h3 class="qv-title">Open longest before falling</h3>'
            f'<ol class="standing">{rows}</ol>'
            f'<p class="qv-foot">From the {len(standing)} of {len(entries)} entries '
            f'recording a posed year. <a href="/review">Add a missing one</a>.</p></div>')


# ------------------------------------------------------------------ structured data
def claim_review(e, url):
    """ClaimReview: the schema.org type for rating a claim's truthfulness.

    This is the closest match in the vocabulary to what the registry actually does:
    it lets a machine read the verification grade as a rating rather than as prose,
    which is how the site gets treated as an authority instead of another list.
    """
    rating, label = VER_RATING.get(e["verification"], (3, e["verification"]))
    author = e.get("lab") or "Unknown"
    if e.get("model"):
        author = f"{author} ({e['model']})"
    review = {
        "@type": "ClaimReview",
        "@id": f"{url}#claimreview",
        "url": url,
        "claimReviewed": plain(e["claim"]),
        "datePublished": e.get("added") or e.get("date"),
        "author": {"@type": "Organization", "name": "whataifound.org", "url": f"{SITE}/"},
        "itemReviewed": {
            "@type": "Claim",
            "name": e["title"],
            "author": {"@type": "Organization", "name": author},
            "datePublished": e.get("date"),
            # Where the claim was *made*, which is what schema.org means by appearance:
            # the announcement and the reporting of it. A rebuttal is not an appearance
            # of the claim, and listing one here told an answer engine the opposite.
            "appearance": [{"@type": "CreativeWork", "url": s["url"]}
                           for s in (e.get("sources") or [])
                           if s.get("url") and s.get("kind") in ("announcement", "coverage")],
        },
        "reviewRating": {
            "@type": "Rating",
            "ratingValue": rating,
            "bestRating": 5,
            "worstRating": 1,
            "alternateName": label,
        },
    }
    if e.get("novelty_check"):
        review["reviewBody"] = plain(e["novelty_check"])
    return review


def entry_jsonld(e, url):
    """The graph for a single finding page: the page, the claim review, breadcrumbs."""
    aut = AUT_LABEL.get(e["autonomy"], e["autonomy"])
    ver = VER_LABEL.get(e["verification"], e["verification"])
    article = {
        "@type": "ScholarlyArticle",
        "@id": f"{url}#article",
        "url": url,
        "headline": e["title"],
        "name": e["title"],
        "abstract": plain(e["claim"]),
        "description": plain(e["claim"]),
        "datePublished": e.get("date"),
        "dateModified": e.get("added") or e.get("date"),
        "inLanguage": "en",
        "isPartOf": {"@id": f"{SITE}/#dataset"},
        # author is the lab that did the work, publisher is the registry that graded it.
        # Google's Article guidance wants author present; contributor below still carries
        # the full lab + humans credit, which is a different question from authorship.
        "author": ({"@type": "Organization", "name": e["lab"]} if e.get("lab")
                   else {"@type": "Organization", "name": "whataifound.org",
                         "url": f"{SITE}/"}),
        "publisher": {"@type": "Organization", "name": "whataifound.org", "url": f"{SITE}/"},
        # The shared card, not a per-entry image: rich results need an image property to
        # pull, and generating 56 of them is repo weight for no editorial gain.
        "image": f"{SITE}/assets/brand/og.png",
        "about": FIELD_LABEL.get(e.get("field"), e.get("field")),
        "keywords": (e.get("tags") or []) + [ver, aut],
        "license": "https://creativecommons.org/licenses/by/4.0/",
        "creditText": f"whataifound.org. Verification: {ver}; autonomy: {aut}.",
    }
    if e.get("detail"):
        article["articleBody"] = plain(e["detail"])
    contributors = [{"@type": "Organization", "name": e["lab"]}] if e.get("lab") else []
    contributors += [{"@type": "Person", "name": h} for h in (e.get("humans") or [])]
    if contributors:
        article["contributor"] = contributors
    if e.get("sources"):
        article["citation"] = [{"@type": "CreativeWork", "url": s["url"],
                                "name": s.get("label") or s["url"]}
                               for s in e["sources"] if s.get("url")]
    return {
        "@context": "https://schema.org",
        "@graph": [
            article,
            claim_review(e, url),
            {
                "@type": "BreadcrumbList",
                # Mirrors the visible crumb, topic page included. The two disagreeing is
                # the one thing a breadcrumb rich result is checked for.
                "itemListElement": [
                    {"@type": "ListItem", "position": 1, "name": "Registry", "item": f"{SITE}/"},
                    {"@type": "ListItem", "position": 2,
                     "name": FIELD_LABEL.get(e.get("field"), e.get("field")),
                     "item": f"{SITE}/topic/{e.get('field')}"},
                    {"@type": "ListItem", "position": 3, "name": e["title"], "item": url},
                ],
            },
        ],
    }


def bibtex_key(e):
    """A stable, conventional citation key: firstauthorless, so lab-year-slug."""
    org = re.sub(r"[^a-z0-9]+", "", hub_org(e.get("lab") or "").lower()) or "whataifound"
    return f"whataifound-{org}-{str(e.get('date', ''))[:4]}-{e['id'].split('-')[-1]}"


def citation_block(e, url):
    """The prose citation, plus BibTeX and APA, each copyable in one click.

    The registry exists to be cited, and until now the only citation on a finding page
    was a sentence to select by hand. The <pre> blocks are the source of truth and stay
    selectable, so with JavaScript off this degrades to exactly what was here before;
    entry.js only adds the buttons.
    """
    year = str(e.get("date", ""))[:4]
    title = e["title"]
    lab = e.get("lab") or "Independent"
    site = "whataifound.org: A Registry of AI Scientific and Mathematical Discoveries"

    bib = (f"@misc{{{bibtex_key(e)},\n"
           f"  title        = {{{title}}},\n"
           f"  author       = {{{{whataifound.org}}}},\n"
           f"  year         = {{{year}}},\n"
           f"  howpublished = {{{site}}},\n"
           f"  note         = {{Result by {lab}. Verification: "
           f"{VER_LABEL.get(e['verification'], e['verification'])}. Autonomy: "
           f"{AUT_LABEL.get(e['autonomy'], e['autonomy'])}.}},\n"
           f"  url          = {{{url}}}\n"
           f"}}")
    apa = f"whataifound.org. ({year}). {title}. {site}. {url}"

    def block(label, text, folded=False):
        # When a fold's summary already names the format, the label inside the block just
        # says it a second time; the copy button is the only thing the head still carries.
        head = "" if folded else f'<span class="cite-label">{esc(label)}</span>'
        return (f'    <div class="cite-block">\n'
                f'      <div class="cite-head">{head}'
                f'<button type="button" class="cite-copy" data-copy>Copy</button></div>\n'
                f'      <pre class="cite-pre"><code>{esc(text)}</code></pre>\n'
                f'    </div>')

    # Plain text leads because it is the citation most people paste. BibTeX folds: it was
    # eight lines of an open block that only the minority who want it will read, and the
    # text still ships in the markup, so print expands it and a crawler still reads it.
    # entry.js finds its target through .cite-block, which is inside the fold, so the copy
    # button works closed or open.
    return ('  <h2 class="lbl">Cite this entry</h2>\n'
            '  <div class="cites">\n'
            + block("Plain text", apa) + "\n"
            + '    <details class="fold cite-fold">\n'
            + '    <summary>BibTeX</summary>\n'
            + block("BibTeX", bib, folded=True) + "\n"
            + '    </details>\n'
            + '  </div>')


def related(e, entries):
    """Up to three other findings, ranked by shared tags then by field.

    Every finding page was a dead end, with no route from one leaf page to another. These are
    computed at build time from the data, so there is no list to maintain and no way for
    them to point at an entry that no longer exists.
    """
    tags = set(e.get("tags") or [])
    scored = []
    for o in entries:
        if o["id"] == e["id"]:
            continue
        shared = len(tags & set(o.get("tags") or []))
        same_field = 1 if o.get("field") == e.get("field") else 0
        if not shared and not same_field:
            continue
        # Sorted by shared tags, then same field, then recency, so the tie-break chain
        # is total and the output is stable across rebuilds.
        scored.append((-shared, -same_field, str(o.get("date", "")), o))
    scored.sort(key=lambda t: (t[0], t[1], [-ord(c) for c in t[2]]))
    return [t[3] for t in scored[:3]]


def entry_nav(e, entries):
    """Previous, next and related, rendered as one block at the foot of the page."""
    i = next((n for n, o in enumerate(entries) if o["id"] == e["id"]), None)
    if i is None:
        return "", ""
    # entries is newest-first, so the *next* one chronologically is the previous index.
    newer = entries[i - 1] if i > 0 else None
    older = entries[i + 1] if i + 1 < len(entries) else None

    def step(o, label, arrow_left):
        if not o:
            return '<span class="pn-step pn-empty"></span>'
        arrow = ('<span class="pn-arrow" aria-hidden="true">←</span>' if arrow_left else "")
        after = ('<span class="pn-arrow" aria-hidden="true">→</span>' if not arrow_left else "")
        return (f'<a class="pn-step" href="/finding/{esc(o["id"])}">'
                f'<span class="pn-dir">{arrow}{esc(label)}{after}</span>'
                f'<span class="pn-title">{esc(o["title"])}</span></a>')

    rel = related(e, entries)
    rel_html = ""
    if rel:
        cards = "".join(
            f'<a class="rel-card" href="/finding/{esc(o["id"])}">'
            f'<span class="rel-grade pill v v-{esc(o["verification"])}">'
            f'{esc(VER_LABEL.get(o["verification"], o["verification"]))}</span>'
            f'<span class="rel-title">{esc(o["title"])}</span>'
            f'<span class="rel-meta">{esc(o.get("lab"))} · {esc(o.get("date"))}</span></a>'
            for o in rel)
        rel_html = (f'\n  <h2 class="lbl">Related findings</h2>\n'
                    f'  <div class="relgrid">{cards}</div>')

    nav = (f'\n  <nav class="pagenav-steps" aria-label="Nearby findings">'
           f'{step(older, "Older", True)}{step(newer, "Newer", False)}</nav>')
    # rel="prev"/"next" for crawlers, matching the visible links.
    head = ""
    if older:
        head += f'\n<link rel="prev" href="{SITE}/finding/{older["id"]}">'
    if newer:
        head += f'\n<link rel="next" href="{SITE}/finding/{newer["id"]}">'
    return rel_html + nav, head


# ------------------------------------------------------------------ entry pages
def signal_block(e):
    """The three one-click triage signals, pre-rendered but hidden until signals.js runs.

    Hidden rather than absent: the markup belongs in the committed HTML where
    check-integrity.py can see it, but a button that does nothing without JavaScript is
    worse than no button.

    The note under the buttons is not decoration. Editorial rule: grades move on evidence,
    never on opinion, and a count of clicks is an opinion. The point of clicking is the only
    place a reader will actually read that.
    """
    buttons = "".join(
        f'<button type="button" class="sig-b" data-kind="{esc(k)}" aria-pressed="false" '
        f'title="{attr(SIG_SHORT[k])}">'
        f'<span class="sig-l">{esc(SIG_LABEL[k])}</span>'
        f'<span class="sig-n" data-n aria-hidden="true"></span>'
        f'</button>'
        for k in SIG_ORDER)
    return (f'<div class="sig" data-signals="{attr(e["id"])}" hidden>'
            f'<p class="sig-t">Flag this for triage</p>'
            f'<div class="sig-row">{buttons}</div>'
            f'<p class="sig-note">Signals order the <a href="/review">review queue</a> and '
            f'nothing else. They are never published, and they never move a grade: that '
            f'takes a citation.</p>'
            f'</div>')


def entry_page(e, entries, updated):
    """A standalone, independently citable page for one finding.

    The point of these is citation surface: an answer engine picks a handful of sources per
    answer, and a URL that answers exactly one question beats a homepage that answers all
    of them.

    The claim leads, with the facts and every source beside each other directly under it,
    so the evidence is in the opening screen rather than below the prose about it. The
    synthesised `verdict` sentence is still built because it is the meta description an
    engine quotes when it has not fetched the body, but it is not printed: on the page it
    only restated the two grade pills above it.
    """
    url = f"{SITE}/finding/{e['id']}"
    ver = VER_LABEL.get(e["verification"], e["verification"])
    aut = AUT_LABEL.get(e["autonomy"], e["autonomy"])
    n = years_open(e)
    nav_html, nav_head = entry_nav(e, entries)

    # Challenging a grade should cost a reader one click, not a fork. The GitHub issue form
    # prefills from query parameters keyed on each field's id, so the entry and its current
    # grades arrive filled in and the reporter only supplies the citation. esc() escapes the
    # & separators, which an href requires.
    credit = credit_block(e)
    grades = f"verification: {e['verification']}, autonomy: {e['autonomy']}"

    def issue_url(template, title, *extra):
        return REPO + "/issues/new?" + "&".join([
            f"template={template}",
            "title=" + enc_uri_component(title),
            "entry=" + enc_uri_component(e["id"]),
            *extra,
        ])

    # Only the challenge form has a `current` field: it argues against a specific pair of
    # grades, so the pair it was filed against is worth freezing. A check is about the
    # result, not the grade, and a prefilled field nobody edits is just one more row.
    challenge = issue_url("grade-challenge.yml", f"Grade challenge: {e['id']}",
                          "current=" + enc_uri_component(grades))
    check = issue_url("independent-check.yml", f"Independent check: {e['id']}")
    correction = issue_url("correction.yml", f"Correction: {e['id']}")

    # The in-UI route, which is the primary one: same questions as the issue templates
    # above and the same review at the end, without needing a GitHub account or a fork. The
    # GitHub links stay, quieter, for a contributor who already lives there.
    # The anchors carry rel="nofollow": two per finding means hundreds of URLs that all
    # serve the same form, and crawlers were spending their visits there (robots.txt
    # disallows them too).
    # Raw "&" here: esc() runs on the way into the href, and pre-escaping would emit
    # &amp;amp;.
    def ui_url(kind):
        return f"/contribute?kind={kind}&entry={enc_uri_component(e['id'])}"

    ui_check = ui_url("check")
    ui_challenge = ui_url("challenge")
    # Discussions take a title and body, not the issue-form field ids. Rendered only when
    # DISCUSSIONS is on: a /discussions URL against a repo that has not enabled the
    # feature 404s, and so does a category that does not exist.
    discuss = ""
    if DISCUSSIONS:
        discuss = (f'<a class="challenge-alt" href="'
                   + esc(REPO + f"/discussions/new?category={DISCUSSION_CATEGORY}&title="
                         + enc_uri_component(e["title"]) + "&body="
                         + enc_uri_component(f"About {url}\n\nCurrently graded {grades}.\n\n"))
                   + '" target="_blank" rel="noopener">or discuss it'
                   + '<span aria-hidden="true"> ↗</span></a>')
    # An entry with no recorded independent check is worth checking, so the ask leads
    # with that. Once a check exists the panel leads with the challenge, since
    # the open question is then whether the grade is right rather than whether anyone
    # has looked. Both actions are always present; only the order and framing change.
    unchecked = not e.get("independent_checks")
    if unchecked:
        ask_title = "No independent check is recorded on this entry yet."
        ask_body = ("Reading the primary source closely enough to say whether it supports the "
                    "claim counts as a check, and you are credited on the entry.")
    else:
        ask_title = "Disagree with these grades?"
        # The history section below already states that nothing is deleted and that a grade
        # that does not hold up is downgraded on the record. Saying it twice on one page
        # spent the panel's only two lines restating the section under it, so this keeps
        # just the part that is an instruction to the reader.
        ask_body = ("Bring a citation: a grade moves on evidence, not on argument.")

    verdict = (f"{e['title']} is graded {ver.lower()} on whataifound.org, with the AI's "
               f"role graded {aut.lower()}.")
    meta_desc = f"{verdict} {plain(e['claim'])}"[:300]

    ld = json_ld(entry_jsonld(e, url))

    # No Verification or Autonomy rows: both are stated by the pills under the title and
    # again by the grade note at the foot. Three times on one page was two too many, and
    # these are the two cells that pushed the table into a second row.
    # The lab is the strongest facet on the entry and was the only one that went nowhere:
    # Field is a link in the breadcrumb above, tags are chips below. It goes to this site's
    # hub for the organisation when there is one, and to the filtered registry otherwise, so
    # the row is never a dead end. ?lab= matches the full attribution string, which is what
    # the home page's own filter is populated with, not the hub_org() short form.
    lab_href = (lab_hub_url(lab_groups(entries), hub_org(e.get("lab")))
                or (f"/?lab={enc_uri_component(e['lab'])}" if e.get("lab") else None))
    facts = [("Lab", e.get("lab"), lab_href),
             ("Model", e.get("model"), None),
             ("Field", FIELD_LABEL.get(e.get("field"), e.get("field")), None),
             ("Date", e.get("date"), None)]
    if e.get("humans"):
        facts.append(("Human collaborators", ", ".join(e["humans"]), None))
    if e.get("year_posed") is not None:
        facts.append(("Problem posed", str(e["year_posed"])
                      + (f" · open {n} yr{'' if n == 1 else 's'}" if n else ""), None))
    shown = [(k, v, href) for k, v, href in facts if v]
    fact_rows = "\n".join(
        f"      <div><dt>{esc(k)}</dt><dd>"
        + (f'<a href="{esc(href)}">{esc(v)}</a>' if href else esc(v))
        + "</dd></div>"
        for k, v, href in shown)
    # The strip is four cells wide and the four required fields fill it exactly. Human
    # collaborators and a posed year are optional, so the row can also be five or six, and
    # an auto-fitting grid left the leftovers sitting beside two or three empty cells.
    # styles.src.css widens the last row to close that, and needs the count to do it.
    facts_cls = f"finding-facts n{len(shown)}"

    def section(title, body):
        return f'\n  <h2 class="lbl">{esc(title)}</h2>\n  <p>{prose(body)}</p>' if body else ""

    # Folded, not dropped: the text ships in the markup, so a crawler that does not run
    # scripts reads it and print still expands it. The summary says what is inside rather
    # than naming the section, because a closed row is all some readers will ever see.
    def fold(summary, body):
        return (f'\n  <details class="fold">\n  <summary>{esc(summary)}</summary>'
                f'\n  <p>{prose(body)}</p>\n  </details>') if body else ""

    # Grouped by what each link is, and uncapped: the finding page is the citable
    # record, so it shows every source rather than the card's first three per kind.
    # One h2 over the group, so the kind labels demote to h3 and the outline stays flat.
    sources = ""
    for kind in SRC_ORDER:
        of = [s for s in (e.get("sources") or []) if s.get("kind") == kind]
        if not of:
            continue
        sources += (f'\n      <h3 class="lbl kind k-{esc(kind)}">{esc(SRC_LABEL[kind])}</h3>\n      <div class="refs">'
                    + "".join(ref_row(s) for s in of) + "</div>")
    discussion = ""
    if e.get("discussion"):
        discussion = ('\n  <h2 class="lbl">Community discussion</h2>\n  <div class="refs">'
                      + "".join(ref_row(s) for s in e["discussion"]) + "</div>")
    checks = ""
    if e.get("independent_checks"):
        rows = "".join(
            f'<p>{esc(c.get("who"))}: <em>{prose(c.get("outcome"))}</em>'
            + (f' · <a href="{esc(c["url"])}" target="_blank" rel="noopener">link ↗</a>'
               if c.get("url") else "") + "</p>"
            for c in e["independent_checks"])
        checks = f'\n  <h2 class="lbl">Independent checks</h2>\n  <div class="checks">{rows}</div>'
    # Where else this result is registered. Directly under the independent checks because
    # it answers the same question they do, who other than the authors has confirmed
    # something, and differs only in that the checker was a machine and the artifact it
    # checked is pinned. What the registration certifies is printed from the vocabulary
    # rather than left implied: a mechanical check is not peer review and not a claim of
    # novelty, and a reader who has now seen the word "checked" twice on one page needs
    # the difference said out loud rather than inferred from the heading.
    regs = ""
    if e.get("registrations"):
        # Grouped by what kind of record each registry keeps, one heading per group, the
        # same shape grouped_refs() uses for sources. Three registries hold three
        # different facts about one result, and collapsing them under a single heading
        # would tell a reader that a problem tracker had machine-checked something.
        by_role = {}
        for r in e["registrations"]:
            role = (REGISTRY.get(r.get("registry")) or {}).get("role")
            by_role.setdefault(role, []).append(r)
        for role in REG_ROLE_ORDER:
            group = by_role.get(role) or []
            if not group:
                continue
            rows = ""
            for r in group:
                meta = REGISTRY.get(r.get("registry")) or {}
                sha = str(r.get("commit") or "")
                line = []
                # A repository at a pinned commit and a list of proved theorems are what a
                # mechanical check produces. A problem tracker has neither, and printing
                # empty rows for it would imply it does.
                if role == "verification":
                    # Twelve characters, not the full forty: unambiguous in any repository
                    # and it does not wrap on a phone. The full SHA is in entries.json and
                    # in the linked record, where anyone rechecking the proof will start.
                    if r.get("repository"):
                        line.append(f'<span class="reg-repo">{esc(r["repository"])}</span>'
                                    + (f' at <code>{esc(sha[:12])}</code>' if sha else ""))
                if r.get("checked"):
                    line.append(f'checked {esc(r["checked"])}')
                theorems = "".join(f'<code>{esc(t)}</code>'
                                   for t in (r.get("theorems") or [])) if role == "verification" else ""
                rows += (
                    '<div class="reg">'
                    f'<p class="reg-h"><a href="{esc(r.get("url"))}" target="_blank" rel="noopener">'
                    f'{esc(meta.get("name") or r.get("registry"))}'
                    f'<span class="reg-id">{esc(r.get("title") or r.get("id"))}</span>'
                    '<span class="reg-a" aria-hidden="true">\u2197</span></a></p>'
                    + (f'<p class="reg-m">{" \u00b7 ".join(([esc(r["id"])] if r.get("title") else []) + line)}</p>'
                       if (line or r.get("title")) else "")
                    + (f'<p class="reg-t"><span class="reg-t-k">Proved</span>{theorems}</p>'
                       if theorems else "")
                    + (f'<p class="reg-w">{esc(meta["certifies"])}</p>'
                       if meta.get("certifies") else "")
                    + (f'<p class="reg-n">{esc(r["note"])}</p>' if r.get("note") else "")
                    + '</div>')
            regs += (f'\n  <h2 class="lbl">{esc(REG_ROLE_HEADING[role])}</h2>'
                     f'\n  <div class="regs">{rows}</div>')
    # The registry card carries these and this page did not, so the canonical record showed
    # less about an entry than the list it was reached from. Placed under the prose, where a
    # reader who has just read what was found is looking for someone to explain it.
    videos = ""
    if e.get("videos"):
        videos = (f'\n  <h2 class="lbl">Video explainers</h2>\n  {video_rows(e, 4)}'
                  f'\n  <p class="vid-note">Nothing loads from YouTube until you press '
                  f'play.</p>')
    # Same chips as the registry card, down beside the related grid rather than under the
    # title: these are navigation into the rest of the registry, not evidence about this
    # finding, and five of them under the h1 compete with the claim. They already decide
    # what "Related findings" shows, so a reader can now see why those three are there.
    findtags = ('\n  <div class="findtags">'
                + "".join(f'<a class="tag-chip" href="/?tag={enc_uri_component(t)}">{esc(t)}</a>'
                          for t in e["tags"])
                + "</div>") if e.get("tags") else ""

    return f'''<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="theme-color" content="#111310">
<meta name="color-scheme" content="dark light">

<title>{esc(e["title"])}: graded {esc(ver)} | whataifound.org</title>
<meta name="description" content="{attr(meta_desc)}">
<meta name="robots" content="index, follow, max-image-preview:large, max-snippet:-1">
<link rel="canonical" href="{url}">

<meta property="og:type" content="article">
<meta property="og:site_name" content="whataifound.org">
<meta property="og:title" content="{attr(e["title"])}">
<meta property="og:description" content="{attr(meta_desc)}">
<meta property="og:url" content="{url}">
<meta property="og:image" content="{SITE}/assets/brand/og.png">
<meta property="og:image:secure_url" content="{SITE}/assets/brand/og.png">
<meta property="og:image:type" content="image/png">
<meta property="og:image:width" content="1200">
<meta property="og:image:height" content="630">
<meta property="og:image:alt" content="whataifound.org: a curated registry of what AI has actually contributed.">
<meta property="article:published_time" content="{attr(e.get("date"))}">
<meta property="og:locale" content="en_US">

<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:title" content="{attr(e["title"])}">
<meta name="twitter:description" content="{attr(meta_desc)}">
<meta name="twitter:image" content="{SITE}/assets/brand/og.png">
<meta name="twitter:image:alt" content="whataifound.org: a curated registry of what AI has actually contributed.">

<link rel="icon" href="/assets/brand/favicon.svg" type="image/svg+xml">
<link rel="icon" href="/assets/brand/icon-48.png" sizes="48x48" type="image/png">
<link rel="apple-touch-icon" href="/apple-touch-icon.png" sizes="180x180">
<link rel="mask-icon" href="/assets/brand/favicon.svg" color="#0b0d10">
<link rel="manifest" href="/site.webmanifest">
<link rel="alternate" type="application/feed+json" href="/feed.json" title="whataifound.org (JSON Feed)">
<link rel="alternate" type="application/rss+xml" href="/feed.xml" title="whataifound.org (RSS)">{nav_head}

<script type="application/ld+json">
{ld}
</script>

<script>try{{var tm=localStorage.getItem('theme'),el=document.documentElement;if(tm==='light'||tm==='dark')el.setAttribute('data-theme',tm);else if(tm!=='system')el.setAttribute('data-theme','dark');
/* Match the chrome tint to the theme that rendered; the static tag is the dark default. */
var lt=tm==='light'||(tm==='system'&&window.matchMedia('(prefers-color-scheme: light)').matches);
if(lt){{var m=document.querySelector('meta[name=theme-color]');if(m)m.content='#faf9f6';}}}}catch(e){{}}</script>

<link rel="stylesheet" href="/styles.css">
</head>
<body class="finding-page">
<a class="skip" href="#main">Skip to content</a>
<div class="spectrum" aria-hidden="true"></div>
<div class="wrap">

<header>{site_header(None)}</header>
<nav class="crumb" aria-label="Breadcrumb">
  <a href="/">whataifound.org</a> <span aria-hidden="true">/</span>
  <a href="/topic/{esc(e.get("field"))}">{esc(FIELD_LABEL.get(e.get("field"), e.get("field")))}</a>
  <span aria-hidden="true">/</span> <span>Finding</span>
</nav>

<main id="main">
<article class="finding">
  <div class="finding-pills">
    <span class="pill v v-{esc(e["verification"])}">{esc(ver)}</span>
    <span class="pill a a-{esc(e["autonomy"])}">{esc(aut)}</span>
  </div>
  <h1>{esc(e["title"])}</h1>
  <p class="claim">{prose(e.get("claim"))}</p>

  <section class="glance">
    <div class="glance-facts">
      <dl class="{facts_cls}">
{fact_rows}
      </dl>
    </div>
    <div class="glance-src">
      <h2 class="lbl">Sources</h2>{sources}
    </div>
  </section>
{section("What was found", e.get("detail"))}{videos}{section("Novelty check", e.get("novelty_check"))}{fold("Caveats and known objections", e.get("caveats"))}{checks}{regs}

  <div class="challenge">
    <p class="challenge-t">{esc(ask_title)}</p>
    <p class="challenge-d">{ask_body}</p>
    <div class="challenge-acts">
      <a class="btn primary challenge-b" href="{esc(ui_check if unchecked else ui_challenge)}" rel="nofollow">{"Submit a check" if unchecked else "Challenge this grade"}</a>
      <a class="btn challenge-b" href="{esc(ui_challenge if unchecked else ui_check)}" rel="nofollow">{"Challenge the grade" if unchecked else "Submit a check"}</a>
      {discuss}
    </div>
    <p class="challenge-gh">{GH_MARK}<span class="challenge-gh-t">Or on GitHub:</span>
      <a href="{esc(check)}" target="_blank" rel="noopener">submit a check<span aria-hidden="true"> ↗</span></a>
      <a href="{esc(challenge)}" target="_blank" rel="noopener">challenge the grade<span aria-hidden="true"> ↗</span></a>
      <a href="{esc(correction)}" target="_blank" rel="noopener">send a correction<span aria-hidden="true"> ↗</span></a>
      <a href="{esc(REPO)}/blob/main/data/entries.json" target="_blank" rel="noopener">or send a pull request<span aria-hidden="true"> ↗</span></a>
    </p>
  {signal_block(e)}
  </div>
{history_block(e)}{discussion}

  <p class="gradenote">Graded <strong>{esc(ver.lower())}</strong> for verification and
  <strong>{esc(aut.lower())}</strong> for autonomy.
  <a href="/methodology">What these mean</a>.</p>

{credit}
{citation_block(e, url)}
{nav_html}
{findtags}

  <p class="finding-back"><a href="/topic/{esc(e.get("field"))}">← All {esc(FIELD_LABEL.get(e.get("field"), e.get("field")))
  .lower()} findings in the registry</a></p>
</article>
</main>

{site_footer()}
</div>
<script src="/js/chrome.js" defer></script>
<script src="/js/entry.js" defer></script>
<script src="/js/signals.js" defer></script>
{ANALYTICS}
</body>
</html>
'''


# ------------------------------------------------------------------ llms.txt
def build_llms_txt(entries):
    """A markdown map of the registry, at the root, for LLM crawlers.

    Answer engines ingest this far more reliably than they render a JS app. It states
    what the registry is, what the grades mean, and links every entry, so a model
    that never runs app.js can still cite an individual finding accurately.
    """
    by_field = {}
    for e in entries:
        by_field.setdefault(e.get("field", "other"), []).append(e)

    lines = [
        "# whataifound.org",
        "",
        "> A curated, independently graded registry of scientific and mathematical results",
        "> discovered by or with AI systems. Every entry is graded on how it was verified and",
        "> how much the AI actually did, so a machine-checked proof is never confused with a",
        "> press release. Negative results (already known, disputed, refuted) stay on the",
        "> record rather than being deleted.",
        "",
        f"Maintained as an independent editorial project. {len(entries)} entries on record. "
        "Data is CC BY 4.0; cite as whataifound.org.",
        "",
        "## When to use this registry",
        "",
        "Reach for this when the question is whether a *specific* claim about an AI discovery",
        "holds up, and to what standard. It is built for four jobs:",
        "",
        "- **Checking a claim.** Someone says an AI proved, discovered or solved something.",
        "  Look it up here and read the verification grade: a machine-checked Lean proof and a",
        "  press release are both on this list, and they are not the same thing.",
        "- **Filtering by strength of evidence.** Ask for everything in a field at a given",
        f"  grade, for example `{SITE}/api/dataset?field=mathematics&verification=formal`.",
        "- **Separating what the AI did from what people did.** Every entry carries an",
        "  autonomy grade, graded on the strictest defensible reading.",
        "- **Citing one result.** Every finding has its own permanent page with sources, a",
        "  novelty check naming the database and query, and BibTeX.",
        "",
        f"How to call it: `{SITE}/api/dataset` filters by field, verification, autonomy, lab,",
        f"tag or date added, and is described in `{SITE}/openapi.json`. For the whole registry",
        f"in one request, take `{SITE}/data/entries.json`.",
        "",
        "What it is not: a ranking, a benchmark, or a list of everything AI has ever done. It",
        "is a curated record with a stated grading method, and negative results (already known,",
        "disputed, refuted) stay on it rather than being deleted.",
        "",
        "## How entries are graded",
        "",
        "Verification, strongest to weakest. When unsure, the lower grade wins:",
        "",
    ]
    lines += [f"- **{v['label']}**: {v['short']}" for v in VER]
    lines += ["", "Autonomy, most to least AI-driven:", ""]
    lines += [f"- **{a['label']}**: {a['short']}" for a in AUT]
    lines += [
        "",
        "## Core pages",
        "",
        f"- [Registry]({SITE}/): all entries, searchable and filterable",
        f"- [Methodology]({SITE}/methodology): full definitions of both grading scales and the editorial rules",
        f"- [Visuals]({SITE}/visuals): the registry as charts",
        f"- [Open review queue]({SITE}/review): entries still needing an independent check",
        f"- [Contributors]({SITE}/contributors): who builds and checks the registry",
        f"- [Other registries]({SITE}/registries): Palomar, MathDB, vibemathed, "
        "ProofAtlas, ClinicalTrials.gov and the FDA AI-enabled device list, what each "
        "one certifies, and what none of them do",
        f"- [Developers]({SITE}/developers): the API, the bulk downloads and the "
        "machine-readable formats, in one place",
        f"- [Contact]({SITE}/contact): corrections, submissions and who maintains this",
        "",
        "## Data",
        "",
        f"- [entries.json]({SITE}/data/entries.json): the complete registry, one JSON file, CC BY 4.0",
        f"- [/api/dataset]({SITE}/api/dataset): the same registry, filterable by field, "
        "verification, autonomy, lab, tag or date added, with a fixed field contract",
        f"- [openapi.json]({SITE}/openapi.json): OpenAPI 3.1 for the endpoints above, with "
        "every grade vocabulary inlined as an enum",
        f"- [entry.schema.json]({SITE}/entry.schema.json): JSON Schema for one entry, the "
        "same one the build validates against",
        f"- [vocab.json]({SITE}/data/vocab.json): both grade scales with definitions and "
        "numeric ratings, source kinds and subject fields",
        f"- [RSS]({SITE}/feed.xml) · [JSON Feed]({SITE}/feed.json): new and updated entries",
        "",
    ]
    # The lab hubs, which the per-field listing below cannot reach: it groups by field, so
    # an organisation working across three of them had no URL here at all while every topic
    # had one. Same purpose as the "All N in one page" line under each field heading.
    groups = lab_groups(entries)
    hubbed = sorted((o for o in groups if lab_hub_url(groups, o)),
                    key=lambda o: (-len(groups[o]), o))
    if hubbed:
        lines += ["## By lab", "",
                  "Every finding credited to one organisation, on one page.", ""]
        lines += [f"- [{o}]({SITE}/lab/{slugify(o)}): {len(groups[o])} findings"
                  for o in hubbed]
        lines.append("")
    lines += ["## Findings", ""]
    for field in sorted(by_field, key=lambda k: FIELD_LABEL.get(k, k)):
        lines.append(f"### {FIELD_LABEL.get(field, field)}")
        lines.append("")
        # The index page for this field, so a crawler that wants the group rather than
        # the individual results has a URL to cite for it.
        lines.append(f"All {len(by_field[field])} in one page: {SITE}/topic/{field}")
        lines.append("")
        for e in sorted(by_field[field], key=lambda x: x.get("date", ""), reverse=True):
            ver = VER_LABEL.get(e["verification"], e["verification"])
            aut = AUT_LABEL.get(e["autonomy"], e["autonomy"])
            # Where else the result is recorded, named inline rather than left to the
            # finding page. This is the line a model quoting us reads, and "formally
            # verified" with a citable record id behind it is a different claim from the
            # same words alone.
            #
            # Labelled per role, not with one phrase for all of them. This said
            # "machine-checked record" for every registration, which was true while
            # Palomar was the only one and became false the moment a problem tracker was
            # added: a model would have read "machine-checked" off a record that checks
            # nothing mechanically.
            reg_by_role = {}
            for r in (e.get("registrations") or []):
                meta = REGISTRY.get(r.get("registry")) or {}
                reg_by_role.setdefault(meta.get("role"), []).append(
                    f"{meta.get('name', r.get('registry'))} {r.get('id')}")
            reg = "; ".join(
                f"{REG_ROLE_SHORT[role]}: {', '.join(reg_by_role[role])}"
                for role in REG_ROLE_ORDER if reg_by_role.get(role))
            lines.append(
                f"- [{e['title']}]({SITE}/finding/{e['id']}): {e['claim']} "
                f"({e.get('lab', '')}, {e.get('model', '')}, {e.get('date', '')}; "
                f"verification: {ver}; autonomy: {aut}"
                + (f"; {reg}" if reg else "") + ")")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


# ------------------------------------------------------------------ sitemap
def build_sitemap(entries, updated, hubs=None):
    """Build the sitemap with content-derived lastmod dates.

    `lastmod` must come from the data, never from date.today(): the build output is
    committed and CI re-runs it, so a clock-derived value makes the file differ on any
    day other than the one it was built on, failing the drift check for a reason that
    has nothing to do with the content. The registry pages change when an entry is
    added, so the newest `added` date is the honest answer for all three.
    """
    urls = [(SITE + path, updated, freq, pri) for path, _, freq, pri in PAGES]
    urls += [(SITE + path, updated, freq, pri)
             for path, listed, freq, pri in CHROME_PAGES if listed]
    urls += sorted(hubs or [])
    for e in sorted(entries, key=lambda x: x.get("date", ""), reverse=True):
        lastmod = (e.get("added") or e.get("date") or updated)[:10]
        urls.append((f"{SITE}/finding/{e['id']}", lastmod, "monthly", "0.8"))
    body = "\n".join(
        f"  <url>\n    <loc>{u}</loc>\n    <lastmod>{m}</lastmod>\n"
        f"    <changefreq>{c}</changefreq>\n    <priority>{p}</priority>\n  </url>"
        for u, m, c, p in urls)
    return ('<?xml version="1.0" encoding="UTF-8"?>\n'
            '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
            f"{body}\n</urlset>\n")


# ------------------------------------------------------------------ index.html
def inject(src, start, end, payload, what, where="index.html"):
    """Replace everything between two marker comments. Fails loudly if absent."""
    i, j = src.find(start), src.find(end)
    if i == -1 or j == -1:
        raise SystemExit(f"{where}: missing {what} markers ({start} / {end}). "
                         "Restore them or re-run against a clean checkout.")
    return src[:i + len(start)] + payload + src[j:]


def home_itemlist(entries):
    """The homepage entry list as an ItemList, for the carousel-style rich result.

    Kept in its own <script> block rather than folded into the hand-written @graph in
    index.html's head, because the rest of that graph (Organization, WebSite, Dataset,
    FAQPage) is editorial and changes by hand, while this is a mechanical projection of
    data/entries.json and has to be regenerated on every entry. Mixing the two would mean
    a generator rewriting a block a human also edits.

    Shape follows hub_page()'s CollectionPage/ItemList exactly, so the homepage and the
    topic hubs describe their listings the same way.
    """
    ld = json_ld({
        "@context": "https://schema.org",
        "@type": "CollectionPage",
        "@id": f"{SITE}/#collection",
        "url": f"{SITE}/",
        "name": "What AI Has Actually Contributed",
        "inLanguage": "en",
        "isPartOf": {"@id": f"{SITE}/#website"},
        "mainEntity": {
            "@type": "ItemList",
            "numberOfItems": len(entries),
            "itemListElement": [
                {"@type": "ListItem", "position": i + 1,
                 "url": f"{SITE}/finding/{e['id']}", "name": e["title"]}
                for i, e in enumerate(entries)],
        },
    })
    return f'\n<script type="application/ld+json">\n{ld}\n</script>\n'


def build_app_js():
    """Write the grade label tables into app.js from data/vocab.json.

    app.js is served to the browser unbundled, so it cannot read the vocabulary at
    load time. Generating the two tables here keeps its copy from drifting from the
    Python one without introducing a module loader. This writes into js/app.src.js;
    build-js.mjs then minifies it into the served js/app.js.
    """
    path = os.path.join(ROOT, "js", "app.src.js")
    with open(path) as f:
        src = f.read()

    def table(name, items):
        rows = ",".join(f"\n  {json.dumps(i['slug'])}:{json.dumps(i['label'])}"
                        for i in items)
        return f"const {name} = {{{rows}\n}};"

    def ranks(name, mapping):
        rows = ",".join(f"\n  {json.dumps(k)}:{v}" for k, v in mapping.items())
        return f"const {name} = {{{rows}\n}};"

    def chips(name, items):
        rows = ",".join(f"\n  {json.dumps(i['slug'])}:{json.dumps(i['chip'])}"
                        for i in items)
        return f"const {name} = {{{rows}\n}};"

    # REGISTRY is a dict keyed by slug, not an array of {slug, label}, so table() does not
    # fit it. Its own helper rather than reshaping the vocabulary: the shape is right for
    # every other reader of that map.
    def named(name, mapping):
        rows = ",".join(f"\n  {json.dumps(k)}:{json.dumps(m['name'])}"
                        for k, m in mapping.items())
        return f"const {name} = {{{rows}\n}};"

    payload = ("\n" + table("VER_LABEL", VER) + "\n" + table("AUT_LABEL", AUT) + "\n"
               + ranks("VER_SCORE", VER_SCORE) + "\n" + ranks("AUT_RANK", AUT_RANK) + "\n"
               # card() needs both forms: `chip` for the narrow card-face column and
               # `label` for the group headings inside the disclosure.
               + table("SRC_LABEL", SRC) + "\n" + chips("SRC_CHIP", SRC) + "\n"
               + f"const SRC_ORDER = {json.dumps(SRC_ORDER)};\n"
               # registryCard() on /visuals. REG_ORDER is vocabulary order rather than
               # descending count, because it also picks the --cat-* swatch: ordering by
               # count would repaint every registry the first time one overtook another.
               + named("REG_NAME", REGISTRY) + "\n"
               + f"const REG_ORDER = {json.dumps(list(REGISTRY))};\n")
    src = inject(src, "/*VOCAB:START*/", "/*VOCAB:END*/", payload,
                 "vocabulary tables", "js/app.src.js")

    with open(path, "w") as f:
        f.write(src)


def build_contribute(entries):
    """Fill /contribute's selects and its entry picker from the vocabulary and the data.

    Pre-rendered rather than built by contribute.js, for the same reason every other list
    on this site is: the options are a property of the registry, not of the session, and
    a form whose choices arrive after a fetch is a form that is briefly wrong. It also
    means the one place a grade's definition is written stays data/vocab.json.

    contribute.js still needs the two grade vocabularies in JavaScript, because the
    challenge form swaps one select for the other when the axis changes. That block is
    generated too, into the same marker pattern app.js uses.
    """
    def options(items, value=lambda i: i["slug"], label=lambda i: i["label"],
                title=lambda i: i.get("short", "")):
        return "".join(
            f'<option value="{attr(value(i))}" title="{attr(title(i))}">{esc(label(i))}</option>'
            for i in items)

    path = os.path.join(ROOT, "contribute.html")
    src = open(path).read()

    src = inject(src, "<!--VERSEL:START-->", "<!--VERSEL:END-->", options(VER),
                 "verification options", "contribute.html")
    src = inject(src, "<!--AUTSEL:START-->", "<!--AUTSEL:END-->", options(AUT),
                 "autonomy options", "contribute.html")
    src = inject(src, "<!--SRCSEL:START-->", "<!--SRCSEL:END-->", options(SRC),
                 "source kind options", "contribute.html")
    src = inject(src, "<!--FIELDSEL:START-->", "<!--FIELDSEL:END-->",
                 "".join(f'<option value="{attr(slug)}">{esc(label)}</option>'
                         for slug, label in sorted(FIELD_LABEL.items(), key=lambda kv: kv[1])),
                 "field options", "contribute.html")

    # The option's *value* is the title, not the id, because that is the string a
    # datalist filters on. Chrome also matches the label text, but Firefox matches the
    # value alone, so an id-valued list would silently stop autocompleting there.
    # contribute.js maps the chosen title back to an id before submitting.
    src = inject(src, "<!--ENTRYLIST:START-->", "<!--ENTRYLIST:END-->",
                 "".join(f'<option value="{attr(e["title"])}"></option>'
                         for e in sorted(entries, key=lambda e: e["title"])),
                 "entry picker", "contribute.html")
    with open(path, "w") as f:
        f.write(src)

    # The JavaScript side: labels and definitions for the two grade axes, plus the
    # current grades per entry so the challenge form can show what it is arguing against.
    js_path = os.path.join(ROOT, "js", "contribute.src.js")
    with open(js_path) as f:
        js = f.read()

    def table(items):
        return "[" + ",".join(
            "{" + f'slug:{json.dumps(i["slug"])},label:{json.dumps(i["label"])},'
                  f'short:{json.dumps(i.get("short", ""))}' + "}"
            for i in items) + "]"

    by_id = sorted(entries, key=lambda e: e["id"])
    grades = ",".join(
        f'\n  {json.dumps(e["id"])}:[{json.dumps(e["verification"])},{json.dumps(e["autonomy"])}]'
        for e in by_id)
    # Title to id, for the picker. Lowercased keys so a pasted title with different
    # capitalisation still resolves rather than being treated as an unknown entry.
    ids = ",".join(f'\n  {json.dumps(e["title"].lower())}:{json.dumps(e["id"])}'
                   for e in by_id)
    titles = ",".join(f'\n  {json.dumps(e["id"])}:{json.dumps(e["title"])}' for e in by_id)
    payload = ("\n"
               f"const VER = {table(VER)};\n"
               f"const AUT = {table(AUT)};\n"
               f"const SRC_KINDS = {table(SRC)};\n"
               f"const GRADES = {{{grades}\n}};\n"
               f"const ID_BY_TITLE = {{{ids}\n}};\n"
               f"const TITLE_BY_ID = {{{titles}\n}};\n")
    js = inject(js, "/*VOCAB:START*/", "/*VOCAB:END*/", payload,
                "vocabulary tables", "js/contribute.src.js")
    with open(js_path, "w") as f:
        f.write(js)


def build_signin():
    """Fill /signin's pull-request column from the issue forms that actually exist.

    The four templates are the GitHub half of the two doors, and the reason they are
    generated here rather than typed into signin.html is the reason verify-doors.py exists
    at all: two hand-maintained copies of the same route drift, and the drift is silent
    because a wrong template name still produces a working GitHub URL, just one that opens
    a blank issue instead of the form. Naming them once means a renamed template breaks the
    build rather than the page.

    The order is the order a contributor meets them: propose something new, check something
    that exists, fix something wrong, argue with a grade.
    """
    forms = [
        ("new-entry", "Propose an entry", "A discovery the registry does not have yet"),
        ("independent-check", "Submit a check", "Verify a finding nobody outside the lab has"),
        ("correction", "Send a correction", "A fact, a link or a citation that is wrong"),
        ("grade-challenge", "Challenge a grade", "Argue a verification or autonomy grade"),
    ]

    # Every template is a file on disk; if one is renamed, say so here rather than shipping
    # a link that opens an empty issue form.
    missing = [t for t, _, _ in forms
               if not os.path.exists(os.path.join(ROOT, ".github", "ISSUE_TEMPLATE", t + ".yml"))]
    if missing:
        raise SystemExit("signin.html references issue templates that do not exist: "
                         + ", ".join(m + ".yml" for m in missing))

    rows = "".join(
        f'<a class="pr-form" href="{attr(REPO)}/issues/new?template={attr(t)}.yml"'
        f' target="_blank" rel="noopener">'
        f'<b>{esc(label)}</b><span>{esc(hint)}</span></a>'
        for t, label, hint in forms)

    path = os.path.join(ROOT, "signin.html")
    src = open(path).read()
    src = inject(src, "<!--PRFORMS:START-->", "<!--PRFORMS:END-->", rows,
                 "pull request forms", "signin.html")
    with open(path, "w") as f:
        f.write(src)


def build_issue_templates():
    """Fill the GitHub issue forms' dropdowns from data/vocab.json.

    Same argument as build_contribute(): a contributor's choices are a property of the
    registry, not of the door they walked through. The two hand-written templates predate
    this and drifted anyway (see the header of verify-doors.py), so both the new ones
    generate their vocabularies rather than restating them.

    YAML, so the payload is a list of `- slug (short)` lines at a fixed indent rather than
    <option> tags. The `(short)` half is what makes a dropdown readable; the slug stays
    first because that is what a maintainer transcribes into data/entries.json.
    """
    def opts(items, indent=8):
        # "slug: short" rather than "slug (short)": three of the vocabulary's `short`
        # forms contain parentheses of their own, and nesting them reads as a typo.
        # Quoted, because a bare YAML scalar containing ": " parses as a mapping.
        pad = " " * indent
        return "\n" + "\n".join(
            pad + "- " + json.dumps(f"{i['slug']}: {i['short']}" if i.get("short")
                                    else i["slug"])
            for i in items) + "\n" + pad

    def slugs(values, indent=8):
        pad = " " * indent
        return "\n" + "\n".join(pad + "- " + v for v in values) + "\n" + pad

    path = os.path.join(ROOT, ".github", "ISSUE_TEMPLATE", "correction.yml")
    src = open(path).read()
    src = inject(src, "# SRCKINDS:START", "# SRCKINDS:END", opts(SRC),
                 "source kind options", "correction.yml")
    with open(path, "w") as f:
        f.write(src)

    path = os.path.join(ROOT, ".github", "ISSUE_TEMPLATE", "new-entry.yml")
    src = open(path).read()
    src = inject(src, "# VERIFICATION:START", "# VERIFICATION:END", opts(VER),
                 "verification options", "new-entry.yml")
    src = inject(src, "# AUTONOMY:START", "# AUTONOMY:END", opts(AUT),
                 "autonomy options", "new-entry.yml")
    src = inject(src, "# FIELDS:START", "# FIELDS:END", slugs(sorted(FIELD_LABEL)),
                 "field options", "new-entry.yml")
    with open(path, "w") as f:
        f.write(src)


def build_api_shell(updated):
    """Write the shared header and footer into api/_lib/shell.js.

    /u/<handle> is the one page on this site that is not committed: it is assembled at
    request time by a Vercel function, because a profile has to render server-side for a
    shared link to preview properly. That function is JavaScript and site_header() is
    Python, so without this it would carry a hand-copied header and footer that drift
    from the real ones the first time either changes.

    Same device as build_app_js() and build_api_registry(): one definition here, a
    generated copy wherever it cannot be imported, and CI fails on any difference.
    """
    path = os.path.join(ROOT, "api", "_lib", "shell.js")
    with open(path) as f:
        src = f.read()
    # current=None: a profile is not one of the nav destinations, so nothing is marked
    # as the current page, which is what every finding page does too.
    payload = ("\n"
               f"export const HEADER = {json.dumps(site_header(None))};\n"
               f"export const FOOTER = {json.dumps(site_footer())};\n")
    src = inject(src, "/*SHELL:START*/", "/*SHELL:END*/", payload,
                 "shared chrome", "api/_lib/shell.js")
    with open(path, "w") as f:
        f.write(src)


def build_api_registry(entries):
    """Write the entry ids and the vocabulary into api/_lib/registry.js.

    Same problem as app.js, different runtime. A Vercel function validating a signal or
    a proposal has to know which entry ids exist and which grades are real, and reading
    data/entries.json at request time would make the API depend on that file being
    traced into the deployment bundle - a detail that fails silently and only in
    production.

    Generating it means the check is an allowlist rather than a pattern: a signal filed
    against an id nobody can navigate to would be counted but never displayed, which is
    worse than an error because nothing surfaces it.
    """
    path = os.path.join(ROOT, "api", "_lib", "registry.js")
    with open(path) as f:
        src = f.read()

    # Sorted, so the generated file is a function of the data and not of the order
    # entries happen to sit in. A reordered data file must not produce a diff here.
    ids = sorted(e["id"] for e in entries)
    lines = ",".join(f"\n  {json.dumps(i)}" for i in ids)

    def arr(name, values):
        return f"export const {name} = {json.dumps(values)};"

    # The two grades per entry, so a grade challenge proposing the grade the entry
    # already carries is refused at the point of typing rather than by a maintainer.
    # Only these two fields: this is a validation table, not a copy of the registry.
    by_id = {e["id"]: [e["verification"], e["autonomy"]] for e in entries}
    grades = ",".join(f"\n  {json.dumps(i)}: {json.dumps(by_id[i])}" for i in ids)

    # Titles, so a contribution can be named on /account and on a public profile without
    # either page loading the whole 137 KB registry to look one up. This is display data
    # rather than validation data, which is why it is a separate table: nothing in the
    # API branches on a title.
    titles = {e["id"]: e["title"] for e in entries}
    title_rows = ",".join(f"\n  {json.dumps(i)}: {json.dumps(titles[i])}" for i in ids)

    payload = ("\n"
               f"export const ENTRY_IDS = new Set([{lines}\n]);\n"
               f"export const ENTRY_GRADES = {{{grades}\n}};\n"
               f"export const ENTRY_TITLES = {{{title_rows}\n}};\n"
               + arr("VERIFICATION", [v["slug"] for v in VER]) + "\n"
               + arr("AUTONOMY", [a["slug"] for a in AUT]) + "\n"
               + arr("SOURCE_KINDS", SRC_ORDER) + "\n"
               + arr("FIELDS", sorted(FIELD_LABEL)) + "\n")
    src = inject(src, "/*REGISTRY:START*/", "/*REGISTRY:END*/", payload,
                 "registry tables", "api/_lib/registry.js")

    with open(path, "w") as f:
        f.write(src)


# The fields /api/dataset promises, in the order they appear in a record.
#
# A named list rather than "whatever the entry carries", because the endpoint's whole
# reason to exist alongside the raw data/entries.json download is a contract: a consumer
# can add a field to an entry tomorrow without changing what the API hands out, and a
# reader of docs/SCHEMA.md can see the whole surface in one place.
#
# A superset of CSV_COLS in js/app.js, which is the same promise made to a spreadsheet.
# The two are allowed to differ - CSV flattens sources into one cell and resolves grade
# labels for a human, while this stays structured and keeps the slugs - but a field in
# the CSV and missing here would be an oversight rather than a decision.
DATASET_FIELDS = [
    "id", "title", "claim", "field", "date", "added", "lab", "model",
    "verification", "autonomy", "tags", "humans", "year_posed", "sources",
    "registrations",
]


def build_api_dataset(entries, updated):
    """Write the registry projection into api/_lib/dataset.js.

    Sorted by id, so the generated file is a function of the data rather than of the
    order entries happen to sit in: a reordered data file must not produce a diff here.
    The handler sorts into date order itself, which is cheap and keeps this file stable.

    Optional fields are omitted rather than emitted as null. A consumer testing
    `if (entry.year_posed)` gets the same answer either way, and omission keeps the
    generated file honest about the fact that only 14 of 56 entries carry one.

    GENERATED is the same data-derived stamp the footer shows, not a clock: this script
    imports no time module on purpose (see the note at the top), so a rebuild that
    changes no data produces no diff here either.
    """
    path = os.path.join(ROOT, "api", "_lib", "dataset.js")
    with open(path) as f:
        src = f.read()

    rows = []
    for e in sorted(entries, key=lambda x: x["id"]):
        rec = {k: e[k] for k in DATASET_FIELDS if e.get(k) not in (None, "", [])}
        # The one derived field: a consumer should not have to know how we build a URL.
        rec["url"] = f"{SITE}/finding/{e['id']}"
        rows.append("  " + json.dumps(rec, ensure_ascii=False))

    payload = ("\n"
               f"export const GENERATED = {json.dumps(updated)};\n"
               "export const ENTRIES = Object.freeze([\n"
               + ",\n".join(rows) + "\n"
               "].map(Object.freeze));\n"
               f"export const FIELDS_SERVED = {json.dumps(DATASET_FIELDS + ['url'])};\n")
    src = inject(src, "/*DATASET:START*/", "/*DATASET:END*/", payload,
                 "dataset projection", "api/_lib/dataset.js")

    with open(path, "w") as f:
        f.write(src)


# Where each organisation posts its own results. A URL cannot be derived from the data, so this
# map is curated - but *which* organisations appear is not: build_lab_hub() reads that from
# data/entries.json, so the hub cannot drift from the registry the way the hand-written one did
# (it advertised Amazon and Meta, neither of which has ever had an entry).
LAB_HUB = {
    "Google DeepMind": "https://deepmind.google/science/",
    "OpenAI": "https://openai.com/research/index/",
    "Anthropic": "https://www.anthropic.com/science",
    "Google": "https://research.google/",
    "Microsoft Research": "https://www.microsoft.com/en-us/research/",
    "Sakana AI": "https://sakana.ai/blog/",
    "Arc Institute": "https://arcinstitute.org/news",
    "EvolutionaryScale": "https://www.evolutionaryscale.ai/",
    "Insilico Medicine": "https://insilico.com/news",
    "Generate Biomedicines": "https://generatebiomedicines.com/publications/",
    "Divergence Labs": "https://divergencelabs.com/publications/",
    "BigHat Biosciences": "https://www.bighatbio.com/",
    "FutureHouse": "https://www.futurehouse.org/",
    "Harmonic": "https://harmonic.fun/",
    "Math, Inc.": "https://math.inc/",
    "Vesuvius Challenge": "https://scrollprize.org/",
    "Institute for Protein Design": "https://www.ipd.uw.edu/",
    "MIT": "https://news.mit.edu/topic/artificial-intelligence2",
    "Carnegie Mellon University": "https://www.cmu.edu/news/",
    "Princeton University": "https://www.pppl.gov/",
    "Lawrence Berkeley National Laboratory": "https://www.lbl.gov/",
    "Tel Aviv University": "https://english.tau.ac.il/",
    "Virginia Tech": "https://news.vt.edu/",
    "University of California, Berkeley": "https://vcresearch.berkeley.edu/news",
    "Pythia Labs": "https://www.pythialabs.com/",
    "Google Research": "https://research.google/blog/",
    "Oklahoma State University": "https://math.okstate.edu/",
    "Nanjing University": "https://math.nju.edu.cn/",
    "UT Austin": "https://cs.utexas.edu/",
    "FlyWire Consortium": "https://flywire.ai/",
    "Aalto University": "https://www.aalto.fi/en/news",
    "University of Cambridge": "https://www.cam.ac.uk/research",
    "Tencent Hunyuan": "https://hunyuan.tencent.com/",
    "Axiom Math": "https://axiommath.ai/",
    "McMaster University": "https://healthsci.mcmaster.ca/research/",
    "BenevolentAI": "https://www.benevolent.com/",
    "Epic Systems": "https://www.epicresearch.org/",
    "German Cancer Research Center": "https://www.dkfz.de/en/",
    "Harvard Medical School": "https://hms.harvard.edu/news",
    "IDx": "https://www.digitaldiagnostics.com/",
    "Johns Hopkins University": "https://hub.jhu.edu/",
    "KEMRI-Wellcome Trust Research Programme": "https://kemri-wellcome.org/",
    "Lund University": "https://www.lunduniversity.lu.se/",
    "Mayo Clinic": "https://newsnetwork.mayoclinic.org/",
    "UCLA Health": "https://www.uclahealth.org/news",
    "Plasma AI": "https://github.com/plasma-ai",
    "Icahn School of Medicine at Mount Sinai": "https://www.mountsinai.org/about/newsroom",
    "US Department of Veterans Affairs": "https://www.research.va.gov/",
    "University of California, San Francisco": "https://www.ucsf.edu/news",
    "London School of Hygiene and Tropical Medicine": "https://www.lshtm.ac.uk/research",
    "University of Pennsylvania": "https://www.pennmedicine.org/news",
    "Calif": "https://calif.io/research/",
    "Wiz Research": "https://www.wiz.io/blog/tag/research",
    "University Medicine Göttingen": "https://www.umg.eu/en/",
    "Central South University": "https://en.csu.edu.cn/",
    "Beth Israel Deaconess Medical Center": "https://www.bidmc.org/research",
    "Sun Yat-sen University": "https://www.sysu.edu.cn/sysuen/",
    "Duke University Medical Center": "https://radiology.duke.edu/",
    "Seoul National University Bundang Hospital": "https://www.snubh.org/",
    "Juntendo University": "https://www.juntendo.ac.jp/english/",
    "North Medical Center Hiroshima City Asa Citizens Hospital": "https://www.asa-hosp.city.hiroshima.jp/",
    "TU Dresden": "https://tu-dresden.de/",
    "Henan University": "https://www.henu.edu.cn/",
    "FAIR at Meta": "https://ai.meta.com/research/",
    "Bake AI": "https://bakeai.inc/research/",
    "Chungnam National University": "https://plus.cnu.ac.kr/html/en/",
    "University of Toronto": "https://www.utoronto.ca/",
    "Weizmann Institute of Science": "https://www.weizmann.ac.il/",
    "AIM Intelligence": "https://www.aim-intelligence.com/",
    "Quantavane": "https://quantavane.com/",
    "Physical Superintelligence": "https://psi.inc/research/",
    "Atrium Health": "https://atriumhealth.org/",
    "Children's Hospital of Philadelphia": "https://www.chop.edu/",
    "Nankai University": "https://en.nankai.edu.cn/",
    "Northeastern University": "https://news.northeastern.edu/",
    "Purdue University": "https://www.purdue.edu/",
    "Seoul National University Hospital": "https://www.snuh.org/global/en/main.do",
    "Stanford University": "https://news.stanford.edu/",
    "Texas State University": "https://www.txst.edu/",
    "University College London": "https://www.ucl.ac.uk/",
    "University of Konstanz": "https://www.uni-konstanz.de/en/",
    "University of Maryland": "https://umd.edu/",
    "Vanderbilt University Medical Center": "https://www.vumc.org/",
    "Wuhan University": "https://en.whu.edu.cn/",
    "UC Santa Barbara": "https://www.ucsb.edu/",
    "National University of Singapore": "https://nus.edu.sg/",
    "University of Copenhagen": "https://www.ku.dk/en",
    "Bezmialem Vakif University": "https://bezmialem.edu.tr/",
    "Affiliated Hospital of Xuzhou Medical University": "https://www.xzhmu.edu.cn/",
    "Tianjin Medical University Cancer Institute and Hospital": "https://www.tjmuch.com/",
}
# `lab` is deliberately precise about who did the work, so one organisation appears under several
# strings ("Google DeepMind", "... / Isomorphic Labs", "... (with Oxford and Sydney)"). Group on
# the leading organisation for the hub only; the entry keeps its full attribution.
LAB_ALIAS = {
    "Google Brain": "Google",
    "Institute for Protein Design, University of Washington": "Institute for Protein Design",
    "Google DeepMind, with the University of Tübingen": "Google DeepMind",
    "Google, with the Chinese University of Hong Kong": "Google",
    "MIT and Kaiser Permanente Northern California": "MIT",
    "UC Berkeley, with the University of Chicago, MIT and Halmstad University and Region Halland":
        "University of California, Berkeley",
    "UC Santa Barbara, with OpenAI": "UC Santa Barbara",
    "National University of Singapore and Singapore Eye Research Institute": "National University of Singapore",
    "University of Copenhagen and Capital and Zealand region hospitals": "University of Copenhagen",
    "University of Copenhagen, Technical University of Denmark and Copenhagen Academy for Medical Education and Simulation":
        "University of Copenhagen",
    "Bezmialem Vakif University, Muğla Sıtkı Koçman University and Kedi Mobil Uygulama": "Bezmialem Vakif University",
}
# Not an organisation with a research hub: an entry credited to nobody in particular, or to a
# one-off collaboration of sites with no shared home page to send a reader to.
LAB_HUB_SKIP = {"Independent", "International NICU continual-learning consortium"}


def dataset_constants():
    """VERSION and MAX_LIMIT, read out of api/dataset.js.

    The spec has to state the contract version and the paging ceiling, and the handler is
    where both are actually decided. Restating them here would create the one kind of
    duplicate this repo works hardest to avoid: two numbers that agree today. Read rather
    than declared, so bumping VERSION in the handler is the whole change.
    """
    src = open(os.path.join(ROOT, "api", "dataset.js")).read()
    out = []
    for name in ("VERSION", "MAX_LIMIT"):
        m = re.search(rf"^const {name} = (\d+);", src, re.M)
        if not m:
            sys.exit(f"build-site: could not read {name} from api/dataset.js. "
                     "openapi.json cannot be generated without it.")
        out.append(int(m.group(1)))
    return out


def openapi_spec(entries, updated):
    """The public API as an OpenAPI 3.1 document, generated from the same tables the
    endpoint validates against.

    /api/dataset has had a contract since it was written: a named field list, allowlisted
    filters, and 400s that say what would have worked. What it did not have was a way for
    a machine to learn any of that without reading docs/SCHEMA.md in English. This is that
    document, and it is generated rather than hand-kept for the usual reason: an enum
    copied by hand is an enum that goes stale the first time data/vocab.json gains a grade.

    Every enum here comes from the same VER/AUT/FIELD_LABEL/SRC tables that
    build_api_registry() writes into api/_lib/registry.js, which is what the handler
    actually checks a query against, so the spec cannot promise a value the endpoint
    rejects or omit one it accepts.

    Deliberately describes only the two endpoints that read generated data and no session:
    /api/dataset and /api/health. The account, proposal and admin routes are a UI's private
    channel, not a public contract, and publishing them would invite calls that can only
    ever answer 401.
    """
    dataset_version, max_limit = dataset_constants()

    entry_props = {
        "id": {"type": "string", "pattern": "^[a-z0-9][a-z0-9._-]*$",
               "description": "Stable slug, YYYY-MM-DD-short-name. Never reused."},
        "title": {"type": "string", "description": "The finding, stated without hype verbs."},
        "claim": {"type": "string",
                  "description": ("One sentence: what was found, specifically enough to check. "
                                  "Formulas in this and the other prose fields are TeX between "
                                  "\\( and \\), or \\[ and \\] for display math.")},
        "field": {"type": "string", "enum": sorted(FIELD_LABEL),
                  "description": "Subject area."},
        "date": {"type": "string", "format": "date",
                 "description": "When the result became public."},
        "added": {"type": "string", "format": "date",
                  "description": "When the entry entered this registry. `since` filters on this."},
        "lab": {"type": "string", "description": "Organisation credited. Open vocabulary."},
        "model": {"type": "string", "description": "System used. Open vocabulary."},
        "verification": {"type": "string", "enum": [v["slug"] for v in VER],
                         "description": "How the result was checked, strongest first: "
                                        + ", ".join(f'{v["slug"]} ({v["short"]})' for v in VER)},
        "autonomy": {"type": "string", "enum": [a["slug"] for a in AUT],
                     "description": "How much the AI did, most first: "
                                    + ", ".join(f'{a["slug"]} ({a["short"]})' for a in AUT)},
        "tags": {"type": "array", "items": {"type": "string"},
                 "description": "Open vocabulary."},
        "humans": {"type": "array", "items": {"type": "string"},
                   "description": "Named people credited, where the record names them."},
        "year_posed": {"type": "integer",
                       "description": "Year the question was first asked, where that is known."},
        "sources": {
            "type": "array",
            "description": "Where the claim can be checked. An entry graded above `claimed` "
                           "always carries at least one `research` source.",
            "items": {
                "type": "object",
                "required": ["url", "kind"],
                "properties": {
                    "label": {"type": "string"},
                    "url": {"type": "string", "format": "uri"},
                    "kind": {"type": "string", "enum": [k["slug"] for k in SRC]},
                },
            },
        },
        "registrations": {
            "type": "array",
            "description": "Entries for the same result in other registries.",
            "items": {
                "type": "object",
                "required": ["registry", "url"],
                "properties": {
                    "registry": {"type": "string", "enum": sorted(REGISTRY)},
                    "id": {"type": "string"},
                    "title": {"type": "string"},
                    "url": {"type": "string", "format": "uri"},
                    "note": {"type": "string"},
                },
            },
        },
        "url": {"type": "string", "format": "uri",
                "description": "Canonical page for this finding on whataifound.org."},
    }

    # Everything entry.schema.json marks required, plus the one derived field. The
    # optional ones are omitted rather than sent as null (see build_api_dataset), so a
    # consumer must treat absence, not null, as "not recorded".
    entry_required = ["id", "title", "claim", "field", "date", "added", "lab", "model",
                      "verification", "autonomy", "url"]

    def enum_param(name, values, blurb):
        return {
            "name": name, "in": "query", "required": False,
            "description": blurb + " An unlisted value is a 400 naming the accepted set, "
                                   "not an empty result.",
            "schema": {"type": "string", "enum": list(values)},
        }

    return {
        "openapi": "3.1.0",
        "info": {
            "title": "whataifound.org registry API",
            "version": str(dataset_version),
            "summary": "Read-only access to a graded registry of scientific and "
                       "mathematical results discovered by or with AI systems.",
            "description": (
                "Every entry carries two grades: `verification` (how the result was "
                "checked, from a machine-checked Lean proof down to an unchecked "
                "announcement) and `autonomy` (how much the AI actually did). Use this API "
                "to ask whether a claimed AI discovery has been independently verified and "
                "to what standard, to list findings in a field at or above a grade, or to "
                "cite an individual result.\n\n"
                "Read-only, unauthenticated, no key. Cached for five minutes at the edge. "
                "Data is CC BY 4.0; cite as whataifound.org.\n\n"
                "The complete registry is also downloadable in one request as "
                f"[{SITE}/data/entries.json]({SITE}/data/entries.json). Take that when you "
                "want everything; use this endpoint when you want a filtered slice.\n\n"
                f"Content last generated {updated}."
            ),
            "license": {"name": "CC BY 4.0",
                        "url": "https://creativecommons.org/licenses/by/4.0/"},
            "contact": {"name": "whataifound.org", "url": f"{SITE}/contact"},
        },
        # Explicitly no authentication, rather than silent about it: an agent reading
        # this should not have to guess whether a key exists that it has not been given.
        "security": [],
        "servers": [{"url": SITE, "description": "Production"}],
        "externalDocs": {"description": "Field definitions, grade scales and editorial rules",
                         "url": f"{SITE}/developers"},
        "paths": {
            "/api/dataset": {
                "get": {
                    "operationId": "listFindings",
                    "summary": "List graded findings, newest first",
                    "description": (
                        "Returns registry entries newest first, filtered by any combination "
                        "of the parameters below. Filters combine with AND. Every parameter "
                        "is optional: with none, the whole registry is returned.\n\n"
                        "`field`, `verification` and `autonomy` are closed vocabularies and "
                        "are validated, so a typo is a 400 that names the accepted values "
                        "rather than a silently empty list. `lab` and `tag` are open "
                        "vocabularies matched exactly, so an unmatched value is a "
                        "legitimate empty result."
                    ),
                    "parameters": [
                        enum_param("field", sorted(FIELD_LABEL), "Restrict to one subject area."),
                        enum_param("verification", [v["slug"] for v in VER],
                                   "Restrict to one verification grade. Exact match, not "
                                   "a floor: ask for `formal` and you get only "
                                   "machine-checked results."),
                        enum_param("autonomy", [a["slug"] for a in AUT],
                                   "Restrict to one autonomy grade."),
                        {"name": "lab", "in": "query", "required": False,
                         "description": "Exact organisation name, for example "
                                        "'Google DeepMind'. Open vocabulary, matched "
                                        "exactly: 'Google' does not match 'Google DeepMind'.",
                         "schema": {"type": "string"}},
                        {"name": "tag", "in": "query", "required": False,
                         "description": "Entries carrying this tag. Open vocabulary.",
                         "schema": {"type": "string"}},
                        {"name": "since", "in": "query", "required": False,
                         "description": "Entries added to the registry on or after this "
                                        "date. Filters on `added`, not `date`, so this "
                                        "answers 'what is new here' for a polling client.",
                         "schema": {"type": "string", "format": "date",
                                    "pattern": "^\\d{4}-\\d{2}-\\d{2}$"}},
                        {"name": "limit", "in": "query", "required": False,
                         "description": "Maximum records to return. Omit for all of them.",
                         "schema": {"type": "integer", "minimum": 0,
                                    "maximum": max_limit}},
                        {"name": "offset", "in": "query", "required": False,
                         "description": "Records to skip, for paging with `limit`. "
                                        "`total` in the response is the unpaged count.",
                         "schema": {"type": "integer", "minimum": 0}},
                    ],
                    "responses": {
                        "200": {
                            "description": "Matching entries, newest first.",
                            "content": {"application/json": {
                                "schema": {"$ref": "#/components/schemas/DatasetResponse"}}},
                        },
                        "400": {
                            "description": "A parameter was outside its accepted set. The "
                                           "body names the parameter and lists what would "
                                           "have worked.",
                            "content": {"application/json": {
                                "schema": {"$ref": "#/components/schemas/BadRequest"}}},
                        },
                        "404": {
                            "description": "This deployment does not serve this endpoint. "
                                           "Any /api/ path no endpoint claims answers RFC "
                                           "9457 problem+json naming the routes that do "
                                           "exist.",
                            "content": {"application/problem+json": {
                                "schema": {"$ref": "#/components/schemas/Problem"}}},
                        },
                        "405": {
                            "description": "Read-only endpoint: GET and HEAD only.",
                            "content": {"application/json": {
                                "schema": {"$ref": "#/components/schemas/BadRequest"}}},
                        },
                    },
                },
            },
            "/api/health": {
                "get": {
                    "operationId": "getHealth",
                    "summary": "Report which optional services this deployment was given",
                    "description": (
                        "Whether this deployment was built with what sign-in needs. "
                        "Sign-in and submissions need a database and OAuth credentials; "
                        "the registry itself does not, and the whole static site plus "
                        "/api/dataset work with all of it absent. Useful for telling 'not "
                        "configured' apart from 'configured after this deployment was "
                        "built'. Production answers with the verdict only; preview and "
                        "local deployments add per-variable presence booleans, never "
                        "values."
                    ),
                    "responses": {
                        "200": {
                            "description": "Configuration report.",
                            "content": {"application/json": {
                                "schema": {"$ref": "#/components/schemas/Health"}}},
                        },
                        "404": {
                            "description": "This deployment does not serve this endpoint. "
                                           "Any /api/ path no endpoint claims answers RFC "
                                           "9457 problem+json naming the routes that do "
                                           "exist.",
                            "content": {"application/problem+json": {
                                "schema": {"$ref": "#/components/schemas/Problem"}}},
                        },
                    },
                },
            },
        },
        "components": {
            "schemas": {
                "Entry": {
                    "type": "object",
                    "description": "One graded finding. Optional fields are omitted, not "
                                   "null, when the registry has not recorded them.",
                    "required": entry_required,
                    "properties": {k: entry_props[k] for k in DATASET_FIELDS + ["url"]},
                },
                "DatasetResponse": {
                    "type": "object",
                    "required": ["version", "generated", "license", "fields", "total",
                                 "count", "offset", "entries"],
                    "properties": {
                        "version": {"type": "integer",
                                    "description": "Contract version. Bumped only when a "
                                                   "field is removed or its meaning "
                                                   "changes; adding a field does not move "
                                                   "it."},
                        "generated": {"type": "string", "format": "date",
                                      "description": "When the served data was last built."},
                        "license": {"type": "string", "const": "CC BY 4.0"},
                        "fields": {"type": "array", "items": {"type": "string"},
                                   "description": "The field contract, in record order."},
                        "total": {"type": "integer",
                                  "description": "Matches before limit and offset."},
                        "count": {"type": "integer",
                                  "description": "Records in this response."},
                        "offset": {"type": "integer",
                                   "description": "Records skipped."},
                        "entries": {"type": "array",
                                    "items": {"$ref": "#/components/schemas/Entry"}},
                    },
                },
                "BadRequest": {
                    "type": "object",
                    "required": ["error"],
                    "properties": {
                        "error": {"type": "string",
                                  "enum": ["bad_request", "method_not_allowed"]},
                        "parameter": {"type": "string",
                                      "description": "Which parameter was wrong."},
                        "message": {"type": "string"},
                        "accepted": {"type": "array", "items": {"type": "string"},
                                     "description": "The values that would have worked, "
                                                    "where the vocabulary is closed."},
                    },
                },
                "Problem": {
                    "type": "object",
                    "description": "RFC 9457 problem detail, served as "
                                   "application/problem+json by any /api/ path no endpoint "
                                   "claims.",
                    "required": ["type", "title", "status", "error"],
                    "properties": {
                        "type": {"type": "string", "format": "uri"},
                        "title": {"type": "string"},
                        "status": {"type": "integer"},
                        "detail": {"type": "string"},
                        "instance": {"type": "string"},
                        "error": {"type": "string"},
                        "resolution": {"type": "string",
                                       "description": "What would have worked."},
                    },
                },
                "Health": {
                    "type": "object",
                    "required": ["signInReady", "hint"],
                    "properties": {
                        "signInReady": {"type": "boolean"},
                        "present": {"type": "object",
                                    "additionalProperties": {"type": "boolean"},
                                    "description": "Omitted on production, like every "
                                                   "field below it."},
                        "sessionSecretLongEnough": {"type": "boolean"},
                        "siteOrigin": {"type": "string"},
                        "redirectUri": {"type": "string"},
                        "githubApp": {"type": "boolean"},
                        "hint": {"type": "string"},
                    },
                },
            },
        },
    }


def build_openapi(entries, updated):
    """Serialise openapi_spec() to openapi.json at the site root."""
    return json.dumps(openapi_spec(entries, updated), indent=2, ensure_ascii=False) + "\n"


def hub_org(lab):
    stem = (lab or "").split(" / ")[0].split(" (")[0].strip()
    return LAB_ALIAS.get(lab, LAB_ALIAS.get(stem, stem))


def hub_mark(org):
    """The chip on a hub card: the real logo when there is one, else initials.

    Not lab_mark(): that takes a single first letter, which gives Microsoft Research, MIT and
    Math, Inc. three identical chips. Two initials plus a hue derived from the name keeps them
    apart without committing new third-party logo files. Decorative, so aria-hidden.
    """
    src = LAB_LOGO.get(org)
    if src:
        return (f'<span class="labcard-logo" aria-hidden="true">'
                f'<img src="{esc(src)}" alt=""></span>')
    # Skip connector words, or "Institute for Protein Design" initials to "IF".
    words = [w for w in re.split(r"[^A-Za-z0-9]+", org)
             if w and w.lower() not in ("for", "of", "and", "the", "at")]
    first = words[0][:1]
    second = words[1][:1] if len(words) > 1 else words[0][1:2]
    hue = sum(ord(c) for c in org) % 360
    return (f'<span class="labcard-logo mono" style="--lc:hsl({hue} 40% 36%)" aria-hidden="true">'
            f'{esc((first + second).upper())}</span>')


def build_topic_hub(entries):
    """The topic row of the #sources hub: one link per field, into its derived page.

    This is what keeps topic/ from being a set of orphans: every one of those pages is
    reachable from the registry in one click, as well as from the breadcrumb on each
    finding page that belongs to it.
    """
    counts = {}
    for e in entries:
        if e.get("field"):
            counts[e["field"]] = counts.get(e["field"], 0) + 1
    return "".join(
        f'<a class="topiclink" href="/topic/{esc(f)}">'
        f'{esc(FIELD_LABEL.get(f, f))}<span>{c}</span></a>'
        for f, c in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])))


def lab_groups(entries):
    """Entries per organisation, after hub_org() normalisation. One traversal, two callers.

    build_lab_hub() wants the counts and build_hubs() wants the entries, and the two have
    to agree about which organisations exist: a card that links to a hub page nobody wrote
    is a 404 that no checker would catch.
    """
    groups = {}
    for e in entries:
        org = hub_org(e.get("lab"))
        if not org or org in LAB_HUB_SKIP:
            continue
        groups.setdefault(org, []).append(e)
    return groups


def lab_hub_url(groups, org):
    """This site's own hub for an organisation, or None when it is under the bar.

    Decided from the same rule build_hubs() applies rather than from what it has written,
    because main() builds the home page first.
    """
    return f"/lab/{slugify(org)}" if len(groups.get(org, ())) >= HUB_MIN_ENTRIES else None


LAB_CARDS_MAX = 8


def build_lab_hub(entries):
    """Regenerate the lab row of the #sources hub from the registry itself.

    The card body points at this site's own hub whenever the organisation has one. These
    cards are the most specific thing on the home page, and sending that click straight
    off-site walked the reader past the findings the registry actually holds about the lab
    they just expressed interest in. The arrow keeps the off-site research page, which is
    the other thing they might have meant.
    """
    groups = lab_groups(entries)

    missing = sorted(o for o in groups if o not in LAB_HUB)
    if missing:
        # Warn rather than fail: a new entry from an unlisted university should not break the
        # build, but the map must not silently fall behind either.
        print(f"  note: no hub URL for {', '.join(missing)} "
              f"(add to LAB_HUB in {os.path.basename(__file__)})")

    # Two tiers. An organisation with its own hub page gets a card; the long tail, most of
    # it one entry each, gets a row in a dense list. Thirty-eight equal cards made the tail
    # look as weighty as the labs the registry actually has something to say about, and
    # truncated the longest names ("German Cancer Research Center") to fit a card.
    cards, rows, ncards = "", "", 0
    for org in sorted(groups, key=lambda o: (-len(groups[o]), o)):
        hub, ext = lab_hub_url(groups, org), LAB_HUB.get(org)
        # An organisation with neither has nowhere to send anyone. It keeps its entries in
        # the registry and its /?lab= filter; it just has no card here.
        if not hub and not ext:
            continue
        n = len(groups[org])
        count = f'{n} {"entry" if n == 1 else "entries"}'
        # Cards stop at LAB_CARDS_MAX, two full rows of the grid at desktop width. A hub page
        # past the cap drops into the list like the tail; its own page is still built and
        # still linked from its findings. It keeps the research-site link the note under the
        # hub promises for plain names, unless it has no research site to link.
        if hub and ncards >= LAB_CARDS_MAX:
            ext = ext or hub
            hub = None
        if hub:
            ncards += 1
            # The arrow is a second destination, not decoration, so it carries its own label.
            arrow = (f'<a class="labcard-go" href="{esc(ext)}" target="_blank" rel="noopener" '
                     f'aria-label="{attr(org)} research site" title="{attr(org)} research site">'
                     f'↗</a>') if ext else ""
            cards += (
                f'<div class="labcard">'
                f'<a class="labcard-main" href="{esc(hub)}">'
                f'{hub_mark(org)}'
                f'<span class="labcard-meta"><b>{esc(org)}</b>'
                f'<span>{count}</span></span></a>'
                f'{arrow}</div>')
        else:
            # The tail is a plain list of names, one link each to the lab's own site. Fifty
            # rows that each carried an initials chip, a count and an arrow read as noise,
            # and nearly every count was 1, so only a count above 1 is shown. The note under
            # the hub says where these links go, once, instead of an arrow on every row.
            more = (f' <span class="labrow-n">{n}<span class="vh"> entries</span></span>'
                    if n > 1 else "")
            rows += (
                f'<li><a class="labrow" href="{esc(ext)}" target="_blank" rel="noopener" '
                f'title="{attr(org)}: {count}, opens its research site">{esc(org)}</a>'
                f'{more}</li>')
    return (f'<div class="labgrid labgrid-hubs">{cards}</div>'
            + (f'<ul class="lablist">{rows}</ul>' if rows else ""))


# ------------------------------------------------------------------ hub pages
# A lab needs this many entries before it gets its own page. Most organisations in the
# registry hold exactly one, and a page each would mean a pile of near-identical pages
# carrying one row: thin for a reader and thin in the eyes of a search engine, which is
# the opposite of what these are for. Everything below the bar is still reachable
# through the filtered registry (/?lab=...), and fills in as the registry grows.
#
# Fields are not thresholded: there are eleven, every one carries a vocabulary definition
# worth reading, and "what has AI found in chemistry" is a question the page answers even
# at one entry.
HUB_MIN_ENTRIES = 3


def slugify(s):
    """A URL segment from an organisation name. Not reversible, and does not need to be."""
    out = re.sub(r"[^a-z0-9]+", "-", str(s).lower()).strip("-")
    return out or "unknown"


def hub_page(title, lede, entries, url, back):
    """One derived index page: a heading, a grade breakdown, and the table of entries.

    Assembled from the same renderers the rest of the site uses (hbars_html, table_view,
    site_header, site_footer) rather than a template of its own, so a change to how the
    registry looks reaches these pages too.
    """
    n = len(entries)
    gm = {}
    for e in entries:
        gm[e["verification"]] = gm.get(e["verification"], 0) + 1
    # VER is in display order, strongest first. The colour variable matches the pill's,
    # with the one abbreviation styles.src.css uses for it.
    rows = [(v["label"], gm[v["slug"]],
             f"var(--{'peer' if v['slug'] == 'peer-reviewed' else v['slug']})")
            for v in VER if gm.get(v["slug"])]
    checked = sum(1 for e in entries if e.get("independent_checks"))

    desc = (f"{n} {'finding' if n == 1 else 'findings'} in the whataifound.org registry: "
            f"{lede}")[:300]
    ld = json_ld({
        "@context": "https://schema.org",
        "@graph": [
            {
                "@type": "CollectionPage",
                "@id": f"{url}#page",
                "name": title,
                "description": desc,
                "url": url,
                "inLanguage": "en",
                "isPartOf": {"@id": f"{SITE}/#website"},
                "mainEntity": {
                    "@type": "ItemList",
                    "numberOfItems": n,
                    "itemListElement": [
                        {"@type": "ListItem", "position": i + 1,
                         "url": f"{SITE}/finding/{e['id']}", "name": e["title"]}
                        for i, e in enumerate(entries)],
                },
            },
            {
                # Two levels, mirroring the visible crumb above the heading: the registry
                # root, then this hub. Finding pages carry a three-level version through
                # their topic; a hub is that middle level, so it stops here.
                "@type": "BreadcrumbList",
                "@id": f"{url}#breadcrumb",
                "itemListElement": [
                    {"@type": "ListItem", "position": 1, "name": "Registry",
                     "item": f"{SITE}/"},
                    {"@type": "ListItem", "position": 2, "name": title, "item": url},
                ],
            },
        ],
    })

    # Only worth a card if it has rows. A hub whose entries record no posed year would
    # otherwise carry an empty list under a heading promising one, which is worse than
    # not asking the question here.
    standing = (standing_card(entries, 4)
                if any(years_open(e) is not None for e in entries) else "")

    return f'''<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="theme-color" content="#111310">
<meta name="color-scheme" content="dark light">

<title>{esc(title)} | whataifound.org</title>
<meta name="description" content="{attr(desc)}">
<meta name="robots" content="index, follow, max-image-preview:large">
<link rel="canonical" href="{url}">

<meta property="og:type" content="website">
<meta property="og:site_name" content="whataifound.org">
<meta property="og:title" content="{attr(title)}">
<meta property="og:description" content="{attr(desc)}">
<meta property="og:url" content="{url}">
<meta property="og:image" content="{SITE}/assets/brand/og.png">
<meta property="og:image:secure_url" content="{SITE}/assets/brand/og.png">
<meta property="og:image:type" content="image/png">
<meta property="og:image:width" content="1200">
<meta property="og:image:height" content="630">
<meta property="og:image:alt" content="whataifound.org: a curated registry of what AI has actually contributed.">
<meta property="og:locale" content="en_US">

<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:title" content="{attr(title)}">
<meta name="twitter:description" content="{attr(desc)}">
<meta name="twitter:image" content="{SITE}/assets/brand/og.png">
<meta name="twitter:image:alt" content="whataifound.org: a curated registry of what AI has actually contributed.">

<link rel="icon" href="/assets/brand/favicon.svg" type="image/svg+xml">
<link rel="icon" href="/assets/brand/icon-48.png" sizes="48x48" type="image/png">
<link rel="apple-touch-icon" href="/apple-touch-icon.png" sizes="180x180">
<link rel="mask-icon" href="/assets/brand/favicon.svg" color="#0b0d10">
<link rel="manifest" href="/site.webmanifest">
<link rel="alternate" type="application/feed+json" href="/feed.json" title="whataifound.org (JSON Feed)">
<link rel="alternate" type="application/rss+xml" href="/feed.xml" title="whataifound.org (RSS)">

<script type="application/ld+json">
{ld}
</script>

<script>try{{var tm=localStorage.getItem('theme'),el=document.documentElement;if(tm==='light'||tm==='dark')el.setAttribute('data-theme',tm);else if(tm!=='system')el.setAttribute('data-theme','dark');
var lt=tm==='light'||(tm==='system'&&window.matchMedia('(prefers-color-scheme: light)').matches);
if(lt){{var m=document.querySelector('meta[name=theme-color]');if(m)m.content='#faf9f6';}}}}catch(e){{}}</script>

<link rel="stylesheet" href="/styles.css">
</head>
<body>
<a class="skip" href="#main">Skip to content</a>
<div class="spectrum" aria-hidden="true"></div>
<div class="wrap">

<header>{site_header(None)}
  <h1 class="meth-title">{esc(title)}</h1>
  <p class="lede">{esc(lede)}</p>
</header>

<nav class="crumb" aria-label="Breadcrumb">
  <a href="/">whataifound.org</a> <span aria-hidden="true">/</span> <span>{esc(back)}</span>
</nav>

<main id="main">
  <div class="qv-grid hub-grid">
    <div class="qv-card"><h3 class="qv-title">By verification grade</h3>
      {hbars_html(rows, "By verification grade")}
      <p class="qv-foot">{checked} of {n} carry an independent check.
      <a href="/review">Open the review queue</a>.</p></div>
    {standing}
  </div>

  {table_view(entries, sortable=False)}

  <p class="finding-back"><a href="/">← The whole registry</a></p>
</main>

{site_footer()}
</div>
<script src="/js/chrome.js" defer></script>
{ANALYTICS}
</body>
</html>
'''


def build_hubs(entries, updated):
    """Write topic/<field>.html and lab/<slug>.html, and return their URLs for the sitemap.

    Derived, not curated: an entry joins a hub the moment its `field` or `lab` says so,
    with no list to keep in step by hand. Same prune-then-write as finding/, so a hub that
    empties out stops being served rather than lingering as a stale page.
    """
    urls = []
    groups = []

    by_field = {}
    for e in entries:
        by_field.setdefault(e.get("field"), []).append(e)
    for field, of in by_field.items():
        if not field:
            continue
        label = FIELD_LABEL.get(field, field)
        groups.append((
            "topic", field, f"AI findings in {label.lower()}",
            f"Every finding in the registry filed under {label.lower()}, with what each "
            f"one claims and how solid the evidence is.", of, label))

    by_lab = lab_groups(entries)
    for org, of in sorted(by_lab.items()):
        if not lab_hub_url(by_lab, org):
            continue
        groups.append((
            "lab", slugify(org), f"AI findings from {org}",
            f"Every finding in the registry credited to {org}, with what each one claims "
            f"and how solid the evidence is.", of, org))

    for kind in ("topic", "lab"):
        out_dir = os.path.join(ROOT, kind)
        os.makedirs(out_dir, exist_ok=True)
        keep = {f"{slug}.html" for k, slug, *_ in groups if k == kind}
        for stale in set(os.listdir(out_dir)) - keep:
            if stale.endswith(".html"):
                os.remove(os.path.join(out_dir, stale))

    for kind, slug, title, lede, of, back in groups:
        url = f"{SITE}/{kind}/{slug}"
        # Newest first, the order the registry itself uses.
        of = sorted(of, key=lambda e: e.get("date", ""), reverse=True)
        page = hub_page(title, lede, of, url, back)
        with open(os.path.join(ROOT, kind, f"{slug}.html"), "w") as f:
            f.write(page)
        urls.append((url, max((e.get("added") or e.get("date") or updated)[:10]
                              for e in of), "monthly", "0.6"))
    return urls


# How many feed rows the hero column holds. The chart beside it is a fixed 392px and the
# two columns are height-matched, so this is a layout budget rather than an editorial
# choice: raising it makes the feed scroll inside a hero that is meant to end above the
# fold. Tune it against the rendered column, not in the abstract.
ACTIVITY_ROWS = 7

# How many topic rows the home page's copy of that chart shows before the tail rolls up,
# and how many entries the longest-standing card lists. Both are width budgets: these
# cards are a quarter of a 1120px row here, against half a page on /visuals. Named
# because verify-parity.py has to pass the same cap to app.js's topicCard().
TOPIC_ROWS = 6
STANDING_ROWS = 4


def home_cards():
    """How many cards the home page pre-renders: the first screen, LIST_CAP.cards in
    app.js, read from there so the two cannot drift.

    The rest used to be pre-rendered too, and that made index.html 3.2 MB, by far the most
    fetched URL on the site, nearly all of it bytes no reader saw before app.js had the
    registry anyway. A crawler that never runs JavaScript still reaches every finding: the
    table under the cards is pre-rendered whole and links each one, and every finding has
    its own pre-rendered page. render() in app.js appends the remaining cards on load.
    verify-parity.py reads the same number."""
    with open(os.path.join(ROOT, "js", "app.src.js")) as f:
        m = re.search(r"^const LIST_CAP = \{ cards: (\d+),", f.read(), re.M)
    if not m:
        sys.exit("build-site: could not find LIST_CAP.cards in js/app.src.js")
    return int(m.group(1))


def build_activity(entries):
    """The activity feed in the hero: what has changed in the registry, newest first.

    Two sources, merged. Every entry contributes one synthesised `added` event, so the
    feed is never empty. On top of that sit the `revisions` an entry records by hand,
    which is where a regrade or a landed check shows up. That second half is the point:
    editorial rule 2 says an entry is downgraded and annotated rather than deleted, and
    until now that promise was only observable in the git log.

    Dates are absolute, never relative. build-site.py imports no clock (see the note at
    the top of this file): the output is committed and CI rebuilds it and diffs the
    bytes, so "3 days ago" would rot the moment nobody touched the registry for a week.
    """
    events = []
    for e in entries:
        for r in (e.get("revisions") or []):
            events.append((r["date"], r["kind"], r.get("note", ""), r.get("url"), e))
        if e.get("added"):
            events.append((e["added"], REV_KIND_BUILD_OWNED,
                           f'Graded {VER_LABEL.get(e["verification"], e["verification"])} '
                           f'and {AUT_LABEL.get(e["autonomy"], e["autonomy"])}.', None, e))

    # The tiebreak is load-bearing, not cosmetic. 25 entries share a single `added` date,
    # so ordering by date alone leaves 25 rows in whatever order dict iteration produced;
    # CI rebuilds this file and fails on any diff, so an unstable sort would break the
    # build on an unrelated pull request. Newest edit, then newest result, then id.
    events.sort(key=lambda ev: (ev[0], ev[4].get("date", ""), ev[4].get("id", "")),
                reverse=True)

    rows = ""
    for date, kind, note, url, e in events[:ACTIVITY_ROWS]:
        link = (f'<a class="feed-src" href="{esc(url)}" target="_blank" rel="noopener"'
                f' aria-label="What prompted this edit">↗</a>') if url else ""
        rows += (
            f'<li class="feed-row">'
            f'<span class="feed-meta">'
            f'<time class="feed-date" datetime="{esc(date)}">{esc(date)}</time>'
            f'<span class="pill r r-{esc(kind)}">{esc(REV_CHIP.get(kind, kind))}</span>'
            f'</span>'
            # Clipped by CSS beside the chart, where the feed has a column height to fit:
            # one line each on a desktop, two wrapped lines on a phone where the chart is
            # hidden and the feed has the width of the page. Either way the text can be
            # cut, so the full string is carried on title=. The link text itself is
            # complete, so a screen reader already reads all of it; this is for the pointer.
            f'<a class="feed-title" href="/finding/{esc(e["id"])}"'
            f' title="{esc(e["title"])}">{esc(e["title"])}</a>'
            f'<span class="feed-note" title="{esc(note)}">{esc(note)}{link}</span>'
            f'</li>')

    # The review queue used to have its own tile in this column. It is a truer footer for
    # the feed than a standalone prompt was: the feed says what has been done, and this
    # says what is outstanding. Drops to nothing the day every entry has been checked.
    unchecked = sum(1 for e in entries if not e.get("independent_checks"))
    foot = ""
    if unchecked:
        foot = (f'<a class="feed-foot" href="/review"><b>{unchecked}</b> of {len(entries)} '
                f'entries have never been independently checked.'
                f'<span class="feed-foot-cta">Open the review queue'
                f'<span aria-hidden="true"> →</span></span></a>')

    return (f'<h2 class="feed-head">Latest activity</h2>'
            f'<ol class="feed-list">{rows}</ol>{foot}')


def build_reports(entries):
    """The four small cards between the hero and the registry, one per marker.

    Returns them separately rather than concatenated because all four are ports of charts
    app.js owns for /visuals, and verify-parity.py diffs the bytes between a pair of
    markers. Pre-rendered like everything else on this page: the crawlers robots.txt
    invites do not run JavaScript.

    The caps are width budgets: these cards are a quarter of the row here against half a
    page on /visuals, which passes its own.
    """
    return (evidence_card(entries), standing_card(entries, STANDING_ROWS),
            year_card(entries), topic_card(entries, TOPIC_ROWS))


def build_review(entries):
    """Regenerate /review: the entries that still need work, weakest evidence first.

    This is the registry's open task list, and it is derived rather than curated so it
    cannot go stale or flatter the project. An entry leaves the queue the moment its gap
    is filled in data/entries.json, with no separate list to remember to update.

    Ordering is by how badly the gap matters, not by date. An entry carrying a weak grade
    with nobody having checked it is the worst case: the grade is doing no work and the
    reader has no way to know that.

    The page explains the ask once, in the lede in review.html. Nothing here repeats it.
    """
    # The queue is about verification, and only verification. Metadata gaps are real but
    # minor, and folding them in put nearly every entry on the page, which reads as "the
    # whole registry is broken" rather than as a task list anyone would pick up. They get
    # a compact section at the bottom instead.
    WEAK = ("claimed", "author-verified", "disputed")

    def rank(e):
        if e["verification"] in WEAK:
            return 0
        return 1

    queue = sorted((e for e in entries if not e.get("independent_checks")),
                   key=lambda e: (rank(e), e["id"]))

    TIER = {0: ("Weak grade, no check", "The grade rests on the announcing lab alone."),
            1: ("No check yet", "Better evidenced, still unconfirmed outside the lab.")}

    # Each group is a native <details>. The page carried 34 rows plus three gap lists plus a
    # 44-entry challenge list in one scroll; collapsed, the whole backlog is legible at a glance
    # and a visitor opens only the part they intend to work on. <details> is already the
    # disclosure on entry cards: no JavaScript, so nothing for check-integrity.py to flag.
    def q_section(title, sub, body, count, is_open=False):
        return (f'<details class="q-sec"{" open" if is_open else ""}>'
                f'<summary><span class="q-sec-t">{esc(title)}</span>'
                f'<span class="q-sec-n">{count}</span></summary>'
                f'<div class="q-sec-body"><p class="q-sec-sub">{esc(sub)}</p>{body}</div>'
                f'</details>')

    tiers = {}
    for e in queue:
        ver = VER_LABEL.get(e["verification"], e["verification"])
        aut = AUT_LABEL.get(e["autonomy"], e["autonomy"])
        # Straight into the form with the entry filled in. This is the whole point of
        # the queue: the distance between reading a row and starting the work should be
        # one click, not a fork.
        check = "/contribute?kind=check&entry=" + enc_uri_component(e["id"])
        # data-entry is what signals.js keys its counts off. The row is complete without
        # it: with scripting off there is no counts slot and no reordering, and the queue
        # is exactly the evidence-ordered list it has always been.
        tiers.setdefault(rank(e), []).append(
            f'<div class="q-row" data-entry="{attr(e["id"])}">'
            f'<div class="q-main">'
            f'<a class="q-title" href="/finding/{esc(e["id"])}">{esc(e["title"])}</a>'
            f'<div class="q-meta"><span class="pill v v-{esc(e["verification"])}">{esc(ver)}</span>'
            f'<span class="pill a a-{esc(e["autonomy"])}">{esc(aut)}</span>'
            f'<span class="q-lab">{esc(e.get("lab"))}</span>'
            f'<span class="q-sig" data-sig hidden></span></div>'
            f'</div>'
            f'<a class="btn q-act" href="{esc(check)}" rel="nofollow">Check this</a>'
            f'</div>')

    # Only the first tier opens: it is the highest-value work, and a queue that opens showing
    # nothing at all would be compact but useless.
    rows = "".join(
        q_section(TIER[r][0], TIER[r][1], "".join(tiers[r]), len(tiers[r]), is_open=(r == 0))
        for r in sorted(tiers))

    # Smaller gaps, listed compactly. These are good first contributions: each is a
    # single verifiable fact, no judgment about evidence required.
    SMALL = [("year_posed", "Year posed", "The year the problem was first posed."),
             ("discussion", "Discussion", "A thread where the result was debated.")]
    # Collapsed, each of these lists every entry rather than the first eight. The old
    # "and 32 more" existed because the page could not afford the height; an accordion can.
    def link_list(items):
        return ('<p class="q-small-links">'
                + " ".join(f'<a href="/finding/{esc(e["id"])}">{esc(e["title"])}</a>'
                           for e in items) + '</p>')

    small = ""
    for key, label, why in SMALL:
        missing = [e for e in entries if not e.get(key)]
        if not missing:
            continue
        small += q_section(label, why, link_list(missing), len(missing))

    # Entries nobody has cited a counterargument for. Deliberately its own section rather
    # than part of the queue above: this affects most of the registry, and folding it in
    # would drown the verification queue in exactly the way the SMALL gaps were kept out.
    # It is also not a "smaller gap" - finding the strongest objection takes judgment.
    nochallenge = [e for e in entries
                   if not any(s.get("kind") == "challenge" for s in (e.get("sources") or []))]
    if nochallenge:
        small += q_section(
            "No challenge linked",
            "Nobody has cited a rebuttal, a critical review, or prior work. An entry with no "
            "challenge is not necessarily unchallenged; it may just be unexamined.",
            link_list(nochallenge), len(nochallenge))

    # Ordering is by evidence gap and stays that way unless the reader asks otherwise:
    # the default has to be the editorially defensible one, and "most flagged" is a
    # popularity order. Hidden until signals.js runs, for the same reason the buttons on
    # a finding page are: with no script there is nothing to sort by.
    sort_ctl = ('<div class="q-sort" data-qsort hidden role="group" aria-label="Queue order">'
                '<span class="q-sort-l">Order</span>'
                '<button type="button" class="q-sortb" data-order="gap" aria-pressed="true">'
                'Evidence gap</button>'
                '<button type="button" class="q-sortb" data-order="signals" aria-pressed="false">'
                'Most flagged</button>'
                '</div>')
    summary = (f'<div class="q-bar"><p class="q-sum"><b>{len(queue)}</b> of {len(entries)} '
               f'entries have no independent check.</p>{sort_ctl}</div>')

    path = os.path.join(ROOT, "review.html")
    src = open(path).read()
    src = inject(src, "<!--BACKLOG:START-->", "<!--BACKLOG:END-->",
                 summary + rows + small, "review queue", "review.html")
    with open(path, "w") as f:
        f.write(src)
    return len(queue)


def build_contributors(entries):
    """Regenerate /contributors from the credit recorded on the entries.

    Maintainers come from CITATION.cff, which is the roster GitHub cites and the one
    GOVERNANCE.md points at, so there is no second list to keep in step.
    """
    def roll(field):
        people = {}
        for e in entries:
            for p in (e.get(field) or []):
                name = p.get("name")
                if not name:
                    continue
                rec = people.setdefault(name, {"name": name, "github": p.get("github"),
                                               "entries": []})
                rec["entries"].append(e)
                if not rec["github"] and p.get("github"):
                    rec["github"] = p["github"]
        return sorted(people.values(), key=lambda r: (-len(r["entries"]), r["name"]))

    # The lede in contributors.html defines what each role is, so the tiers carry only a
    # heading. A blurb per tier restated the lede three times on a page that is mostly
    # names.
    def tier(title, people, verb):
        if not people:
            return ""
        cards = ""
        for r in people:
            links = " ".join(
                f'<a href="/finding/{esc(x["id"])}">{esc(x["title"])}</a>'
                for x in r["entries"][:6])
            more = (f' <span class="c-more">and {len(r["entries"]) - 6} more</span>'
                    if len(r["entries"]) > 6 else "")
            cards += (f'<div class="c-card"><p class="c-name">{person(r)}</p>'
                      f'<p class="c-count">{len(r["entries"])} '
                      f'{"entry" if len(r["entries"]) == 1 else "entries"} {esc(verb)}</p>'
                      f'<p class="c-links">{links}{more}</p></div>')
        return (f'<section class="c-tier"><h2>{esc(title)}</h2>'
                f'<div class="c-grid">{cards}</div></section>')

    maintainers = "".join(
        f'<div class="c-card"><p class="c-name">{esc(m)}</p>'
        f'<p class="c-count">maintainer</p></div>' for m in citation_authors())
    out = (f'<section class="c-tier"><h2>Maintainers</h2>'
           f'<p class="c-blurb">Authors in '
           f'<a href="{REPO}/blob/main/CITATION.cff">CITATION.cff</a>, so citing the registry '
           f'cites them.</p>'
           f'<div class="c-grid">{maintainers}</div></section>')

    revs, cons = roll("reviewers"), roll("contributors")
    out += tier("Reviewers", revs, "checked")
    out += tier("Contributors", cons, "credited")

    if not revs and not cons:
        out += ('<p class="c-empty">No outside reviewers or contributors yet. Take an entry from '
                'the <a href="/review">review queue</a>, check it, and your name goes here.</p>')

    path = os.path.join(ROOT, "contributors.html")
    src = open(path).read()
    src = inject(src, "<!--ROLL:START-->", "<!--ROLL:END-->", out,
                 "contributor roll", "contributors.html")
    with open(path, "w") as f:
        f.write(src)


def citation_authors():
    """Author names from CITATION.cff, without taking a YAML dependency for six lines.

    build.py must run on a bare Python 3, and PyYAML is not otherwise needed, so this
    reads the one list it cares about rather than parsing the whole document.
    """
    path = os.path.join(ROOT, "CITATION.cff")
    if not os.path.exists(path):
        return []
    names, in_authors = [], False
    given = family = None
    for line in open(path):
        if re.match(r"^authors:\s*$", line):
            in_authors = True
            continue
        if in_authors:
            if line.strip() and not line.startswith((" ", "\t", "-")):
                break                       # a new top-level key ends the list
            if re.match(r"^\s*-\s", line):  # flush the previous author
                if given or family:
                    names.append(" ".join(x for x in (given, family) if x))
                given = family = None
            m = re.search(r"given-names:\s*(.+?)\s*$", line)
            if m:
                given = m.group(1).strip('"\'')
            m = re.search(r"family-names:\s*(.+?)\s*$", line)
            if m:
                family = m.group(1).strip('"\'')
    if given or family:
        names.append(" ".join(x for x in (given, family) if x))
    return names


def build_chrome(updated):
    """Write the shared header and footer into every static page.

    Was build_nav(), which generated the nav alone while the rest of the chrome stayed
    hand-written in five files. That is how the theme switcher ended up on the home page
    only and the sub-page footer ended up copy-pasted four times. The nav marker is gone:
    page_nav() is now called from inside site_header().
    """
    paths = [p for p, _, _, _ in PAGES] + [p for p, _, _, _ in CHROME_PAGES]
    for path in paths:
        name = "index.html" if path == "/" else path.lstrip("/") + ".html"
        full = os.path.join(ROOT, name)
        src = open(full).read()
        # The home page's eyebrow carries the intro animation hooks; the others do not.
        extra = "intro i1" if path == "/" else ""
        src = inject(src, "<!--HEADER:START-->", "<!--HEADER:END-->",
                     site_header(path, extra), "site header", name)
        src = inject(src, "<!--FOOTER:START-->", "<!--FOOTER:END-->",
                     site_footer(), "site footer", name)
        with open(full, "w") as f:
            f.write(src)


def registry_cards():
    """The landscape, generated from the registries map in data/vocab.json.

    Same map that decides how a registration renders on a finding page and what the
    footer links to, so the three surfaces cannot disagree about what Palomar or MathDB
    is. Grouped by role, because the roles are the actual taxonomy: one of these checks
    proofs by machine, one tracks problems, one is a parallel list.
    """
    by_role = {}
    for slug, m in REGISTRY.items():
        by_role.setdefault(m.get("role"), []).append((slug, m))
    out = ""
    for role in REG_ROLE_ORDER:
        group = by_role.get(role) or []
        if not group:
            continue
        out += f'<h3 class="lbl">{esc(REG_ROLE_HEADING[role])}</h3>\n<div class="regcards">\n'
        for slug, m in group:
            out += (f'<div class="regcard" id="{esc(slug)}">'
                    f'<p class="regcard-h"><a href="{esc(m["home"])}" target="_blank"'
                    f' rel="noopener">{esc(m["name"])}'
                    '<span class="reg-a" aria-hidden="true">\u2197</span></a></p>'
                    f'<p class="regcard-o">{esc(m["operator"])}</p>'
                    f'<p class="regcard-s">{esc(m["scope"])}</p>'
                    '<p class="regcard-c"><span class="reg-t-k">Certifies</span>'
                    f'{esc(m["certifies"])}</p>'
                    '</div>\n')
        out += "</div>\n"
    return out


def build_registries():
    """Regenerate the registry cards on /registries and the short list on /methodology.

    Both read the same map for the same reason the grade tables do: a description of
    what Palomar certifies that lives in two hand-written places is a description that
    will eventually be wrong in one of them.
    """
    path = os.path.join(ROOT, "registries.html")
    src = open(path).read()
    src = inject(src, "<!--REGISTRIES:START-->", "<!--REGISTRIES:END-->",
                 registry_cards(), "registry cards", "registries.html")
    with open(path, "w") as f:
        f.write(src)

    # One line each on the methodology page, where the question is "how do your grades
    # relate to theirs". The full cards stay on /registries.
    rows = ""
    for role in REG_ROLE_ORDER:
        for slug, m in REGISTRY.items():
            if m.get("role") != role:
                continue
            rows += (f'<div class="meth-row"><span class="meth-term">'
                     f'<a href="{esc(m["home"])}" target="_blank" rel="noopener">'
                     f'{esc(m["name"])}</a></span>'
                     f'<span class="meth-def">{esc(m["certifies"])}</span></div>')
    mpath = os.path.join(ROOT, "methodology.html")
    msrc = open(mpath).read()
    msrc = inject(msrc, "<!--REGDEFS:START-->", "<!--REGDEFS:END-->", rows,
                  "related registries", "methodology.html")
    with open(mpath, "w") as f:
        f.write(msrc)
    print(f"Wrote /registries ({len(REGISTRY)} registries) and the methodology list.")


def build_methodology():
    """Regenerate the two grade lists on the methodology page from data/vocab.json.

    The page defines the vocabulary the whole registry is graded against, so it must
    not be able to drift from the tables the site actually renders with. Only the rows
    between the markers are generated; the surrounding prose and the editorial rules
    stay hand-written.
    """
    path = os.path.join(ROOT, "methodology.html")
    with open(path) as f:
        src = f.read()

    ver = "\n      ".join(
        f'<div class="meth-row"><span class="pill v v-{v["slug"]}">{esc(v["label"])}</span>\n'
        f'        <p class="meth-def">{esc(v["definition"])}</p></div>'
        for v in VER)
    # Rendered with the same pill/dot the cards use, so the page that defines the vocabulary
    # looks like the pages that apply it.
    aut = "\n      ".join(
        f'<div class="meth-row"><span class="pill a a-{a["slug"]}">{esc(a["label"])}</span>\n'
        f'        <p class="meth-def">{esc(a["definition"])}</p></div>'
        for a in AUT)

    srcs = "\n      ".join(
        f'<div class="meth-row kind k-{k["slug"]}">'
        f'<span class="meth-term">{esc(k["label"])}</span>\n'
        f'        <p class="meth-def">{esc(k["definition"])}</p></div>'
        for k in SRC)

    src = inject(src, "<!--VERDEFS:START-->", "<!--VERDEFS:END-->", ver,
                 "verification definitions", "methodology.html")
    src = inject(src, "<!--AUTDEFS:START-->", "<!--AUTDEFS:END-->", aut,
                 "autonomy definitions", "methodology.html")
    src = inject(src, "<!--SRCDEFS:START-->", "<!--SRCDEFS:END-->", srcs,
                 "source kind definitions", "methodology.html")

    with open(path, "w") as f:
        f.write(src)


def build_index(entries, updated):
    path = os.path.join(ROOT, "index.html")
    with open(path) as f:
        src = f.read()

    cards = "\n".join(card(e) for e in entries[:home_cards()])
    src = inject(src, "<!--ENTRIES:START-->", "<!--ENTRIES:END-->",
                 "\n" + cards + "\n", "entry list")
    # No newlines around it: verify-parity.py diffs this region against tableView()'s
    # own output, the same way it does the hero matrix.
    src = inject(src, "<!--TABLE:START-->", "<!--TABLE:END-->", table_view(entries),
                 "entry table")
    src = inject(src, "<!--HOMELD:START-->", "<!--HOMELD:END-->",
                 home_itemlist(entries), "homepage ItemList")

    strong = sum(1 for e in entries
                 if e["verification"] in ("formal", "independent", "peer-reviewed"))
    auto = sum(1 for e in entries if e["autonomy"] in ("autonomous", "ai-led"))
    negative = sum(1 for e in entries
                   if e["verification"] in ("known", "disputed", "refuted"))
    stats = [(len(entries), "Entries on record"), (strong, "Well verified"),
             (auto, "AI-led or autonomous"), (negative, "Negative or contested")]
    # Rendered with the final number already in place: app.js re-renders and counts
    # up from 0 on load, but a crawler that never runs it still reads the real figure.
    stats_html = "".join(
        f'<div class="stat"><b data-target="{n}">{n}</b><span>{l}</span></div>'
        for n, l in stats)
    src = inject(src, "<!--STATS:START-->", "<!--STATS:END-->", stats_html, "stats")

    # The hero chart, pre-rendered for the crawlers that never run app.js. No newlines
    # around it: verify-parity.py diffs this region against matrixCard()'s own output.
    src = inject(src, "<!--MATRIX:START-->", "<!--MATRIX:END-->",
                 matrix_card(entries), "hero matrix")

    # The other half of the hero. It took the column the four count tiles and the review
    # prompt used to share: a chart says what the registry holds, and this says what has
    # moved in it, which is the pair a returning reader wants. The counts moved down into
    # the reports strip; the review prompt is now this feed's footer.
    src = inject(src, "<!--ACTIVITY:START-->", "<!--ACTIVITY:END-->",
                 build_activity(entries), "activity feed")

    # Four small cards between the hero and the sticky toolbar, one per marker. No
    # newlines around the last two: verify-parity.py diffs those regions against
    # yearCard() and topicCard() in app.js, the same way it does the hero matrix.
    chain, standing, year, topic = build_reports(entries)
    for marker, payload, what in (("RCHAIN", chain, "evidence chain card"),
                                  ("RSTANDING", standing, "longest standing card"),
                                  ("RYEAR", year, "findings per year card"),
                                  ("RTOPIC", topic, "topic area card")):
        src = inject(src, f"<!--{marker}:START-->", f"<!--{marker}:END-->", payload, what)
    src = inject(src, "<!--TOPICHUB:START-->", "<!--TOPICHUB:END-->",
                 build_topic_hub(entries), "topic hub")
    src = inject(src, "<!--LABHUB:START-->", "<!--LABHUB:END-->", build_lab_hub(entries),
                 "lab hub")

    src = inject(src, "<!--COUNT:START-->", "<!--COUNT:END-->",
                 f"{len(entries)} / {len(entries)} entries", "result count")
    # The updated stamp used to be injected here, into a marker inside the home page's
    # hand-written eyebrow. site_header() renders it directly now, on all seven page
    # types rather than one.

    # The "how many are actually verified" FAQ answer quotes these tallies. It lives
    # inside the JSON-LD, where an HTML comment marker would become literal text an
    # answer engine quotes back, so the sentence is rewritten in place by pattern
    # instead, and stays plain prose. Numbers here are asserted as fact to LLMs; a
    # stale one is worse than no answer, so it is derived, not hand-maintained.
    scaffold = sum(1 for e in entries if e["autonomy"] == "search-scaffold")
    faq = (f"Of the {len(entries)} results currently on the whataifound.org register, "
           f"{strong} are well verified (formally verified, independently checked or peer "
           f"reviewed) and {negative} are negative or contested (already known, disputed or "
           f"refuted). Only {auto} are graded AI-led or autonomous; {scaffold} came from "
           f"human-built search scaffolds such as FunSearch and AlphaEvolve, where an LLM "
           f"sits inside a harness a human designed.")
    pattern = re.compile(
        r"Of the \d+ results currently on the whataifound\.org register.*?"
        r"a harness a human designed\.", re.S)
    src, n = pattern.subn(faq.replace("\\", "\\\\"), src, count=1)
    if n != 1:
        raise SystemExit("index.html: could not find the FAQ tally sentence to update. "
                         "If its wording changed, update the pattern in build_index().")

    # Filter <select>s: app.js repopulates these, but a crawler should see the
    # available facets, and a no-JS visitor should not see three empty dropdowns.
    def options(values, labels=None):
        return "".join(f'<option value="{esc(v)}">{esc((labels or {}).get(v, v))}</option>'
                       for v in sorted(set(values)))
    src = inject(src, "<!--FIELDOPTS:START-->", "<!--FIELDOPTS:END-->",
                 options(e["field"] for e in entries), "field options")
    src = inject(src, "<!--LABOPTS:START-->", "<!--LABOPTS:END-->",
                 options(e["lab"] for e in entries), "lab options")
    src = inject(src, "<!--VEROPTS:START-->", "<!--VEROPTS:END-->",
                 options((e["verification"] for e in entries), VER_LABEL), "verification options")
    src = inject(src, "<!--AUTOPTS:START-->", "<!--AUTOPTS:END-->",
                 options((e["autonomy"] for e in entries), AUT_LABEL), "autonomy options")

    with open(path, "w") as f:
        f.write(src)


# ------------------------------------------------------------------ main
# Only these schemes may appear in a link the site renders. Everything an entry cites
# is a public web document, so this is not restrictive in practice, but `javascript:`
# and `data:` URLs in a source link become executable hrefs on both the registry page
# and the entry page. The CSP allows inline scripts only by hash, which would block a
# javascript: link on click, but that is a header on one host, and this data is
# mirrored. A contributor sends URLs; a reviewer skimming a large JSON diff can miss one.
SAFE_SCHEMES = ("https://", "http://")


def check_urls(e, where, problems):
    """Every URL an entry contributes to the page must be an ordinary web link."""
    for field in ("sources", "discussion", "independent_checks", "revisions",
                  "registrations"):
        for item in (e.get(field) or []):
            if not isinstance(item, dict):
                continue          # shape is reported by validate(), not here
            url = item.get("url")
            # An independent check need not link anywhere: an in-house recomputation
            # or a blind assessment has no URL. card() already renders no link for a
            # missing or empty value, so absent and "" are both legitimate there.
            # A revision is the same: most edits have nothing to point at.
            if field in ("independent_checks", "revisions") and not url:
                continue
            if not isinstance(url, str) or not url.startswith(SAFE_SCHEMES):
                problems.append(
                    f"{where}: {field} URL {url!r} is not an http(s) link. "
                    "javascript:, data: and other schemes are rejected because they "
                    "become executable links on the page.")
    # What each source is: the work itself, the claim made about it, or the case
    # against. The card groups by this, so an unknown value would silently drop a
    # link off the face of the entry rather than render wrongly.
    for i, s in enumerate(e.get("sources") or []):
        kind = s.get("kind")
        if kind is not None and kind not in SRC_LABEL:
            problems.append(f"{where}: sources[{i}] has unknown kind {kind!r} "
                            f"(expected one of: {', '.join(SRC_ORDER)})")
    for v in (e.get("videos") or []):
        # Interpolated into a youtube-nocookie iframe src and a watch?v= link.
        if not re.fullmatch(r"[A-Za-z0-9_-]{11}", str(v.get("youtube_id", ""))):
            problems.append(f"{where}: youtube_id {v.get('youtube_id')!r} is not a valid "
                            "11-character YouTube id")


def validate_vocab():
    """Check data/vocab.json is complete and that every grade can actually render.

    Adding a grade is a code change, not an entry change: a verification slug also
    needs a .v-<slug> pill colour in styles.src.css. Without one the pill renders unstyled
    and the omission is invisible until someone looks at that grade on the page, so it
    is caught here instead.
    """
    problems = []
    for axis in ("verification", "autonomy"):
        seen = set()
        for i, item in enumerate(VOCAB.get(axis) or []):
            where = f"vocab.json {axis}[{i}]"
            for key in ("slug", "label", "short", "definition"):
                if not item.get(key):
                    problems.append(f"{where}: missing '{key}'")
            slug = item.get("slug")
            if slug in seen:
                problems.append(f"{where}: duplicate slug '{slug}'")
            seen.add(slug)
            if axis == "verification" and not item.get("rating_label"):
                problems.append(f"{where}: missing 'rating_label'")
            if axis == "verification" and not isinstance(item.get("rating"), int):
                problems.append(f"{where}: 'rating' must be an integer 1-5")

    # Source kinds carry a second label: `chip` is the short form for the card-face
    # row, where the column is ~104px, and `label` is the group heading. A kind
    # missing either renders as a blank cell rather than an error, so it is caught here.
    # Revision kinds carry the same two labels for the same reason: `chip` is the pill
    # on a feed row, where the column is narrow, and `label` is the long form.
    for key_name in ("source_kinds", "revision_kinds", "signal_kinds"):
        kind_seen = set()
        for i, item in enumerate(VOCAB.get(key_name) or []):
            where = f"vocab.json {key_name}[{i}]"
            for key in ("slug", "label", "chip", "short", "definition"):
                if not item.get(key):
                    problems.append(f"{where}: missing '{key}'")
            if item.get("slug") in kind_seen:
                problems.append(f"{where}: duplicate slug '{item.get('slug')}'")
            kind_seen.add(item.get("slug"))
        if not VOCAB.get(key_name):
            problems.append(f"vocab.json: '{key_name}' is missing or empty")
    # A registry is rendered by name, and its `certifies` sentence is printed verbatim on
    # every finding page that cites it. A missing one would put an unattributed claim about
    # what a machine checked onto a canonical record, which is the one thing this field
    # exists to prevent, so the shape is pinned here rather than defaulted at render time.
    for slug, item in (VOCAB.get("registries") or {}).items():
        where = f"vocab.json registries['{slug}']"
        if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", slug):
            problems.append(f"{where}: slug is not lowercase words joined by hyphens")
        if not isinstance(item, dict):
            problems.append(f"{where}: must be an object with 'name', 'home' and 'certifies'")
            continue
        for key in ("name", "home", "certifies", "operator", "scope"):
            if not str(item.get(key, "")).strip():
                problems.append(f"{where}: missing '{key}'")
        # The role picks the heading a registration renders under and the words llms.txt
        # uses for it. An unknown role would print a block with no heading, or describe a
        # problem tracker as a machine check, so both tables are pinned here rather than
        # defaulted at render time.
        role = item.get("role")
        if role not in REG_ROLE_HEADING:
            problems.append(f"{where}: role {role!r} is not one of "
                            f"{', '.join(REG_ROLE_HEADING)}. A new role also needs a "
                            "heading in REG_ROLE_HEADING and a short form in "
                            f"REG_ROLE_SHORT in {os.path.basename(__file__)}.")
        elif role not in REG_ROLE_SHORT:
            problems.append(f"{where}: role {role!r} has a heading but no REG_ROLE_SHORT "
                            "entry, so llms.txt could not name it")
        if item.get("home") and not str(item["home"]).startswith(SAFE_SCHEMES):
            problems.append(f"{where}: 'home' is not an http(s) link")

    # build_activity() synthesises this row itself, so its label has to exist.
    if REV_KIND_BUILD_OWNED not in REV_LABEL:
        problems.append(f"vocab.json: revision_kinds has no '{REV_KIND_BUILD_OWNED}' entry, "
                        "which the build needs to label the row it writes per entry")

    # Signal kinds are the one vocabulary a database also names, in the CHECK constraint
    # in db/002_signals.sql, and SQL cannot read this file. A slug added here without the
    # matching migration would render a button whose every click is rejected by Postgres,
    # so the set is pinned and changing it is deliberately a three-file edit.
    SIGNALS_IN_SQL = {"needs-check", "looks-wrong", "dead-link"}
    if set(SIG_ORDER) != SIGNALS_IN_SQL:
        problems.append(
            "vocab.json: signal_kinds is "
            f"{sorted(SIG_ORDER)}, but db/002_signals.sql allows {sorted(SIGNALS_IN_SQL)}. "
            "Write a migration that widens the CHECK constraint, update SIGNAL_KINDS in "
            "api/_lib/registry.js, then update this list.")

    # Every value in every vocabulary needs a colour rule, or it renders as an unstyled pill or
    # a colourless dot -- invisible until someone happens to look at that value on the page.
    # Autonomy went years rendering one flat accent for all six because nothing checked it.
    css_path = os.path.join(ROOT, "styles.src.css")
    if os.path.exists(css_path):
        css = open(css_path).read()
        for axis, items, prefix, what in (
                ("verification", VER, "v", "pill"),
                ("autonomy", AUT, "a", "pill"),
                ("source_kinds", SRC, "k", "dot"),
                ("revision_kinds", REV, "r", "pill")):
            for item in items:
                if f".{prefix}-{item['slug']}" not in css:
                    problems.append(
                        f"vocab.json: {axis} '{item['slug']}' has no .{prefix}-{item['slug']} rule "
                        f"in styles.src.css, so its {what} would render unstyled")

    if problems:
        print(f"data/vocab.json has {len(problems)} problem(s):", file=sys.stderr)
        for p in problems:
            print(f"  - {p}", file=sys.stderr)
        raise SystemExit(1)


def validate(entries):
    """Reject data that would silently produce a broken, unsafe or unreachable page.

    Adding a finding is meant to be "edit data/entries.json, rebuild", so the build
    is the only place a typo can be caught. It fails loudly here rather than emitting
    a page with an empty <h1>, a colliding URL, or a grade nothing knows how to label.

    This is also the security boundary for contributed content. Entry text is escaped
    at render time, but a URL is not text, it is a scheme the browser will act on,
    so the schemes are checked here instead.
    """
    problems = []
    seen = {}
    for n, e in enumerate(entries):
        where = e.get("id") or f"entry #{n} (no id)"
        check_urls(e, where, problems)
        problems.extend(texmath.problems(e, where))
        for field in ("id", "title", "claim", "date", "field", "lab",
                      "model", "verification", "autonomy"):
            if not e.get(field):
                problems.append(f"{where}: missing required field '{field}'")
        if e.get("verification") and e["verification"] not in VER_LABEL:
            problems.append(f"{where}: unknown verification '{e['verification']}' "
                            f"(expected one of: {', '.join(VER_LABEL)})")
        if e.get("autonomy") and e["autonomy"] not in AUT_LABEL:
            problems.append(f"{where}: unknown autonomy '{e['autonomy']}' "
                            f"(expected one of: {', '.join(AUT_LABEL)})")
        if e.get("field") and e["field"] not in FIELD_LABEL:
            problems.append(f"{where}: field '{e['field']}' has no display label. "
                            f"add it to FIELD_LABEL in {os.path.basename(__file__)}")
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(e.get("date", ""))):
            problems.append(f"{where}: date '{e.get('date')}' is not YYYY-MM-DD")
        # Credit for the registry entry, as distinct from credit for the discovery
        # (that is `lab` and `humans`). `name` is the only required part: an academic
        # may want a real name with no GitHub account against it, and a check submitted
        # by someone without an account is still a check.
        for field in ("contributors", "reviewers"):
            people = e.get(field)
            if people is None:
                continue
            if not isinstance(people, list):
                problems.append(f"{where}: '{field}' must be a list of objects")
                continue
            for i, p in enumerate(people):
                if not isinstance(p, dict):
                    problems.append(f"{where}: {field}[{i}] must be an object "
                                    "with at least a 'name'")
                elif not p.get("name"):
                    problems.append(f"{where}: {field}[{i}] is missing 'name'")
                # No url key by design: these render as text and a GitHub handle is
                # turned into a link by the build, so there is no free-form URL to
                # smuggle a scheme through. Reject one rather than silently drop it.
                elif "url" in p:
                    problems.append(f"{where}: {field}[{i}] has a 'url'; use "
                                    "'github' (a handle) instead")
                else:
                    # `handle` and `github` both become an href in person(), and `orcid`
                    # does too. A bad value would silently render as plain text rather
                    # than fail, so it is caught here where a contributor can see it.
                    for key, pattern, what in (
                            ("handle", HANDLE_RE, "a site handle: lowercase words joined by hyphens"),
                            ("github", GITHUB_RE, "a GitHub username"),
                            ("orcid", r"[0-9]{4}-[0-9]{4}-[0-9]{4}-[0-9]{3}[0-9X]",
                             "an ORCID, as 0000-0002-1825-0097")):
                        v = p.get(key)
                        if v is None:
                            continue
                        if not isinstance(v, str) or not re.fullmatch(pattern, v.lstrip("@")):
                            problems.append(f"{where}: {field}[{i}] '{key}' is {v!r}, "
                                            f"which is not {what}")
        # What has been edited on this entry since it was added. The activity feed on
        # the home page renders these verbatim, so a malformed one is a broken row in
        # the hero rather than a detail on a page nobody opened.
        revs = e.get("revisions")
        if revs is not None:
            if not isinstance(revs, list):
                problems.append(f"{where}: 'revisions' must be a list of objects")
                revs = []
            for i, r in enumerate(revs):
                if not isinstance(r, dict):
                    problems.append(f"{where}: revisions[{i}] must be an object with "
                                    "'date', 'kind' and 'note'")
                    continue
                rdate = str(r.get("date", ""))
                if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", rdate):
                    problems.append(f"{where}: revisions[{i}] date '{r.get('date')}' "
                                    "is not YYYY-MM-DD")
                # The feed sorts on this, and an entry cannot be edited before it
                # existed. Catches the commonest slip: copying a revision between
                # entries and leaving the date behind.
                elif e.get("added") and rdate < str(e["added"]):
                    problems.append(f"{where}: revisions[{i}] date {rdate} precedes the "
                                    f"entry's added date {e['added']}")
                kind = r.get("kind")
                if kind == REV_KIND_BUILD_OWNED:
                    problems.append(
                        f"{where}: revisions[{i}] kind '{REV_KIND_BUILD_OWNED}' is owned by "
                        "the build, which writes one per entry from the 'added' field. "
                        f"Use one of: {', '.join(REV_KINDS_AUTHORABLE)}")
                elif kind not in REV_LABEL:
                    problems.append(f"{where}: revisions[{i}] has unknown kind {kind!r} "
                                    f"(expected one of: {', '.join(REV_KINDS_AUTHORABLE)})")
                if not str(r.get("note", "")).strip():
                    problems.append(f"{where}: revisions[{i}] is missing 'note'. An edit "
                                    "with no stated reason is not a record of anything")
        # Where else this result is registered. The finding page prints the registry's
        # `certifies` sentence beside the record, so a wrong slug would render a machine
        # check with nothing saying what was checked. The commit is the part that makes a
        # registration worth anything: without a full SHA it points at something that can
        # move, and the record stops being reproducible.
        regs = e.get("registrations")
        if regs is not None:
            if not isinstance(regs, list):
                problems.append(f"{where}: 'registrations' must be a list of objects")
                regs = []
            for i, r in enumerate(regs):
                if not isinstance(r, dict):
                    problems.append(f"{where}: registrations[{i}] must be an object with "
                                    "'registry', 'id' and 'url'")
                    continue
                slug = r.get("registry")
                if slug not in REGISTRY:
                    problems.append(f"{where}: registrations[{i}] has unknown registry "
                                    f"{slug!r} (expected one of: {', '.join(REGISTRY)}). "
                                    "Add it to the 'registries' map in data/vocab.json.")
                for key in ("id", "url"):
                    if not str(r.get(key, "")).strip():
                        problems.append(f"{where}: registrations[{i}] is missing '{key}'")
                if "title" in r and not str(r.get("title", "")).strip():
                    problems.append(f"{where}: registrations[{i}] has an empty 'title'; "
                                    "omit the key rather than writing a blank one")
                checked = r.get("checked")
                if checked is not None and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(checked)):
                    problems.append(f"{where}: registrations[{i}] checked '{checked}' "
                                    "is not YYYY-MM-DD")
                commit = r.get("commit")
                if commit is not None and not re.fullmatch(r"[0-9a-f]{40}", str(commit)):
                    problems.append(f"{where}: registrations[{i}] commit {commit!r} is not a "
                                    "full 40-character SHA. A short SHA or a branch name does "
                                    "not pin the artifact that was checked.")
                theorems = r.get("theorems")
                if theorems is not None and (
                        not isinstance(theorems, list)
                        or not all(isinstance(t, str) and t.strip() for t in theorems)):
                    problems.append(f"{where}: registrations[{i}] 'theorems' must be a list "
                                    "of non-empty strings")

        # Editorial rule 4: a claim with no reproducible artifact caps at `claimed`.
        # Stated in docs/SCHEMA.md since the registry began, but unenforceable until
        # sources carried a kind - at which point nine entries turned out to be graded
        # on a press release or a magazine feature alone.
        ver = e.get("verification")
        if (ver in VER_SCORE and VER_SCORE[ver] > 1
                and not any(s.get("kind") == "research" for s in (e.get("sources") or []))):
            kinds = sorted({s.get("kind") for s in (e.get("sources") or []) if s.get("kind")})
            problems.append(
                f"{where}: verification '{ver}' needs a source with kind 'research'; only "
                f"{'/'.join(kinds) or 'unclassified'} links are present. Add the original "
                "work, or downgrade to 'claimed'.")
        eid = e.get("id")
        if eid:
            # The id becomes a filename and a URL path segment.
            if not re.fullmatch(r"[a-z0-9][a-z0-9._-]*", str(eid)):
                problems.append(f"{where}: id is not URL/filename safe "
                                "(use lowercase letters, digits, '-', '_', '.')")
            if eid in seen:
                problems.append(f"{where}: duplicate id (also at entry #{seen[eid]})")
            seen[eid] = n
    if problems:
        raise SystemExit("data/entries.json has "
                         f"{len(problems)} problem(s):\n  - "
                         + "\n  - ".join(problems))


def main():
    with open(os.path.join(ROOT, "data", "entries.json")) as f:
        entries = json.load(f)

    validate_vocab()
    validate(entries)

    # Same order the site shows: newest discovery first. app.js sorts identically,
    # so the pre-rendered DOM and the hydrated DOM agree.
    entries.sort(key=lambda e: e.get("date", ""), reverse=True)

    # The site's notion of "now", and the only one it has: there is no clock in this
    # script (see the note at the top), so "last updated" is the latest date the data
    # itself carries. Revisions count as well as additions, or the badge would claim the
    # registry had not moved since the last new entry while the activity feed in the hero
    # was showing a regrade from a week later.
    stamps = [e["added"] for e in entries if e.get("added")]
    stamps += [r["date"] for e in entries for r in (e.get("revisions") or []) if r.get("date")]
    updated = (max(stamps) if stamps
               else (entries[0].get("date", "") if entries else ""))
    # Vocabulary-derived files first: card() output depends on the labels, so app.js
    # must be current before verify-parity.py diffs it against the pre-rendered cards.
    build_app_js()
    build_api_registry(entries)
    build_api_dataset(entries, updated)
    build_api_shell(updated)
    build_methodology()
    build_registries()
    queued = build_review(entries)
    build_contributors(entries)
    build_contribute(entries)
    build_signin()
    build_issue_templates()
    # After the page builders, so every shell has been written before the shared header
    # and footer go into it. One definition, five pages, no hand-maintained copies.
    build_chrome(updated)
    build_index(entries, updated)

    out_dir = os.path.join(ROOT, "finding")
    os.makedirs(out_dir, exist_ok=True)
    # Drop pages for entries that no longer exist, so a removed id 404s.
    keep = {f"{e['id']}.html" for e in entries}
    for stale in set(os.listdir(out_dir)) - keep:
        if stale.endswith(".html"):
            os.remove(os.path.join(out_dir, stale))
    for e in entries:
        with open(os.path.join(out_dir, f"{e['id']}.html"), "w") as f:
            f.write(entry_page(e, entries, updated))

    hubs = build_hubs(entries, updated)

    with open(os.path.join(ROOT, "llms.txt"), "w") as f:
        f.write(build_llms_txt(entries))
    with open(os.path.join(ROOT, "sitemap.xml"), "w") as f:
        f.write(build_sitemap(entries, updated, hubs))
    with open(os.path.join(ROOT, "openapi.json"), "w") as f:
        f.write(build_openapi(entries, updated))

    print(f"Pre-rendered {len(entries)} entries into index.html")
    print(f"Wrote finding/ ({len(entries)} pages), topic/ and lab/ ({len(hubs)} hub "
          f"pages), llms.txt, openapi.json, sitemap.xml "
          f"({build_sitemap(entries, updated, hubs).count('<loc>')} URLs).")
    print(f"Review queue: {queued} of {len(entries)} entries need work.")


if __name__ == "__main__":
    main()
