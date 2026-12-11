#!/usr/bin/env python3
"""Check that the deployed files contain nothing a contributor could have smuggled in.

    python3 scripts/check-integrity.py

Why this is separate from build.py
----------------------------------
build.py regenerates the site and CI fails on any diff, which catches a stale build but
not a *malicious* one. Two gaps it does not close:

1. Roughly a quarter of index.html (the <head>, the JSON-LD block, the nav, the footer,
   the script tags) sits outside the <!--…:START/END--> markers and is never regenerated.
   A payload placed there survives every rebuild, so `git diff` is clean and CI is happy.

2. Generated output is committed, so a PR's diff is tens of thousands of lines of
   machine-written HTML. A reviewer skimming that is who a smuggled <script> is aimed at.

So this asserts properties of the *content*, independent of whether it was generated: no
inline script the CSP does not name by hash, no external script/frame origins outside the
CSP, no javascript:/data: links, no stray markup in the registry data, and the house rule
on em dashes and control characters.

Every .html file at the root is swept, not a list of them. A list is a page someone forgot
to add: signin.html and registries.html shipped unswept for exactly that reason, and both
are partly hand-written, so a payload there survived the rebuild with a clean diff.

Exits non-zero and names the file and line on any violation.
"""
import base64
import hashlib
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Origins the CSP in vercel.json already permits for scripts and frames.
ALLOWED_SRC_HOSTS = ("https://va.vercel-scripts.com",)
ALLOWED_FRAME_HOSTS = ("https://www.youtube-nocookie.com", "https://www.youtube.com")

# The one page assembled at request time rather than committed. Its HTML lives in a
# JavaScript template, so it is not swept as a page, but the inline scripts in it are
# served under the same CSP and have to be hashed there like everyone else's.
RUNTIME_PAGES = [os.path.join("api", "u", "[handle].js")]

# Directories the em dash sweep never descends into: version control, build caches, and
# anything a local tool dropped in. All are either untracked or not prose.
STYLE_SKIP_DIRS = {".git", "__pycache__", "node_modules", ".vercel", ".vscode", ".idea",
                   ".cache", "tmp", ".runtime"}
# Written as an escape, not as the character: this file is swept like every other, and a
# literal here would make the check fail on itself.
EM_DASH = "\u2014"


def html_files():
    for name in sorted(os.listdir(ROOT)):
        if name.endswith(".html"):
            yield os.path.join(ROOT, name)
    # Every generated directory, not just finding/. A page that ships unswept is a page
    # this check does not cover, which is the whole point of the check.
    for sub in ("finding", "topic", "lab"):
        d = os.path.join(ROOT, sub)
        if os.path.isdir(d):
            for name in sorted(os.listdir(d)):
                if name.endswith(".html"):
                    yield os.path.join(d, name)


def text_files():
    """Every UTF-8 text file in the repository, as (relative path, contents).

    Shared by the two whole-tree style sweeps below so the walk happens once. Binary
    files are skipped by failing to decode rather than by extension, so adding a new
    asset type never means editing a list here.
    """
    for dirpath, dirnames, filenames in os.walk(ROOT):
        dirnames[:] = sorted(d for d in dirnames if d not in STYLE_SKIP_DIRS)
        for name in sorted(filenames):
            path = os.path.join(dirpath, name)
            try:
                with open(path, encoding="utf-8") as f:
                    text = f.read()
            except (UnicodeDecodeError, OSError):
                continue
            yield os.path.relpath(path, ROOT), text


def line_of(text, index):
    return text.count("\n", 0, index) + 1


def csp_script_hashes(problems):
    """The sha256 sources in the site-wide CSP's script-src, from vercel.json.

    The CSP is the allowlist: an inline script runs in a browser only if its hash is
    listed there, so the check asserts the same thing the browser will enforce, and a new
    inline script is a visible one-line change to vercel.json rather than a substring
    match in here. 'unsafe-inline' is refused outright, because it would make every hash
    moot and let any injected inline script run.
    """
    with open(os.path.join(ROOT, "vercel.json")) as f:
        config = json.load(f)
    csp = next((h["value"] for block in config.get("headers", [])
                if block.get("source") == "/(.*)"
                for h in block.get("headers", [])
                if h.get("key", "").lower() == "content-security-policy"), None)
    if csp is None:
        problems.append("vercel.json: no site-wide Content-Security-Policy header on /(.*)")
        return set()
    directives = {}
    for part in csp.split(";"):
        words = part.split()
        if words:
            directives[words[0].lower()] = words[1:]
    script_src = directives.get("script-src", [])
    if "'unsafe-inline'" in script_src:
        problems.append("vercel.json: script-src allows 'unsafe-inline'. Inline scripts are "
                        "allowed by sha256 hash instead; list the hash this check names")
    return {w[len("'sha256-"):-1] for w in script_src
            if w.startswith("'sha256-") and w.endswith("'")}


def script_hash(body):
    """What a browser hashes: the exact text between the tags, as UTF-8."""
    return base64.b64encode(hashlib.sha256(body.encode("utf-8")).digest()).decode("ascii")


def check_inline_script(rel, line, body, allowed, used, problems):
    digest = script_hash(body)
    if digest in allowed:
        used.add(digest)
        return
    snippet = " ".join(body.split())[:90]
    problems.append(f"{rel}:{line}: inline <script> is not allowed by the CSP: {snippet!r}. "
                    f"If it is meant to be there, add 'sha256-{digest}' to script-src in "
                    "vercel.json")


def check_runtime_pages(allowed, used, problems):
    for rel in RUNTIME_PAGES:
        path = os.path.join(ROOT, rel)
        if not os.path.exists(path):
            continue
        src = open(path, encoding="utf-8").read()
        for m in re.finditer(r"<script>(.*?)</script>", src, re.S):
            body = m.group(1)
            # The body is hashed as written in the source, which is only what the browser
            # receives if nothing in it is a template substitution or an escape.
            if "${" in body or "\\" in body or "`" in body:
                problems.append(f"{rel}:{line_of(src, m.start())}: inline <script> in a "
                                "template contains ${, a backslash or a backtick, so its "
                                "served hash cannot be checked from the source")
                continue
            check_inline_script(rel, line_of(src, m.start()), body, allowed, used, problems)


def check_html(path, problems, allowed, used):
    rel = os.path.relpath(path, ROOT)
    src = open(path).read()

    for m in re.finditer(r"<script\b([^>]*)>(.*?)</script>", src, re.S | re.I):
        attrs, body = m.group(1), m.group(2)
        line = line_of(src, m.start())
        # A ld+json block is data, not code: the browser never executes it. Confirm it
        # really is JSON (so nothing is hiding in a mislabelled block) and move on.
        if re.search(r'type\s*=\s*["\']application/ld\+json["\']', attrs, re.I):
            try:
                json.loads(body)
            except ValueError as exc:
                problems.append(f"{rel}:{line}: ld+json block is not valid JSON ({exc})")
            if re.search(r"</\s*script", body, re.I):
                problems.append(f"{rel}:{line}: ld+json block contains '</script'. "
                                "it would terminate the block and inject markup")
            continue
        ext = re.search(r'\bsrc\s*=\s*["\']([^"\']+)["\']', attrs, re.I)
        if ext:
            url = ext.group(1)
            # Same-origin ("/js/app.js", "x.js") is fine; anything else must be allowlisted.
            if re.match(r"^(?:[a-z]+:)?//", url, re.I) and not url.startswith(ALLOWED_SRC_HOSTS):
                problems.append(f"{rel}:{line}: external script src {url!r} is not in the CSP allowlist")
        elif body.strip():
            check_inline_script(rel, line, body, allowed, used, problems)

    for m in re.finditer(r'\b(?:href|src|action|formaction)\s*=\s*["\']\s*'
                         r'(javascript:|data:(?!image/)|vbscript:)', src, re.I):
        problems.append(f"{rel}:{line_of(src, m.start())}: "
                        f"executable URL scheme {m.group(1)!r} in an attribute")

    # Inline event handlers (onclick=, onerror=, onload=…). The site attaches all of
    # its listeners from app.js, so any of these in shipped markup is smuggled in.
    for m in re.finditer(r"<[^>]*?\son([a-z]+)\s*=", src, re.I):
        problems.append(f"{rel}:{line_of(src, m.start())}: inline event handler "
                        f"'on{m.group(1)}' in markup")

    for m in re.finditer(r"<iframe\b[^>]*\bsrc\s*=\s*[\"']([^\"']+)", src, re.I):
        url = m.group(1)
        if re.match(r"^(?:[a-z]+:)?//", url, re.I) and not url.startswith(ALLOWED_FRAME_HOSTS):
            problems.append(f"{rel}:{line_of(src, m.start())}: iframe src {url!r} "
                            "is not an allowed frame origin")

    for tag in ("<object", "<embed", "<base"):
        for m in re.finditer(re.escape(tag) + r"\b", src, re.I):
            problems.append(f"{rel}:{line_of(src, m.start())}: unexpected {tag}> element")

    # <form> was rejected outright until the account page needed one. A real form is
    # meaningfully better than a div for keyboard and screen reader users, so the rule
    # is narrowed rather than dropped: a form may exist, but not carry an `action`.
    # Without one it can only submit to the current URL, and the CSP's `form-action
    # 'self'` is the second lock. An action= would be a way to post a reader's input to
    # another origin from a page that looks like ours.
    for m in re.finditer(r"<form\b([^>]*)>", src, re.I):
        if re.search(r"\baction\s*=", m.group(1), re.I):
            problems.append(f"{rel}:{line_of(src, m.start())}: <form> carries an action "
                            "attribute. Forms here submit through fetch to /api/ on the "
                            "same origin; an action= can post a reader's input off-site")


def check_data(problems):
    """The registry itself: URLs are re-checked here so the data is safe on its own.

    build-site.py validates on the way in; this validates what is committed, which is
    the artifact a reviewer is actually approving.
    """
    path = os.path.join(ROOT, "data", "entries.json")
    entries = json.load(open(path))
    for e in entries:
        eid = e.get("id", "?")
        for field in ("sources", "discussion", "independent_checks", "revisions"):
            for item in (e.get(field) or []):
                if not isinstance(item, dict):
                    continue
                url = item.get("url")
                if field in ("independent_checks", "revisions") and not url:
                    continue
                if not isinstance(url, str) or not url.startswith(("https://", "http://")):
                    problems.append(f"data/entries.json: {eid}: {field} URL {url!r} "
                                    "is not an http(s) link")
        # Entry text is escaped at render time, so markup here is not an injection,
        # but it is a sign of a copy-paste that should be read before it is merged.
        # <math> included: a formula is written as TeX and typeset by the build, so raw
        # MathML in an entry is pasted output rather than source.
        for field in ("title", "claim", "detail", "novelty_check", "caveats"):
            v = e.get(field)
            if isinstance(v, str) and re.search(r"<\s*(script|iframe|img|svg|math|object|embed)\b", v, re.I):
                problems.append(f"data/entries.json: {eid}: {field} contains raw markup "
                                f"({v[:60]!r}). Review before merging")


def check_em_dashes(problems):
    """No em dash (U+2014) anywhere in the repository.

    House style for the site's written voice, and the kind of rule that only holds if
    something checks it: prose lives in the docs, in `index.html`'s hand-written
    sections, in code comments, and in the strings build-site.py writes into the
    generated pages. One sweep covers all four.

    En dashes (U+2013) are deliberately *not* covered. The registry is full of
    legitimate ones and a blanket sweep would corrupt its content: proper nouns
    (Navier-Stokes, Dinitz-Garg-Goemans), numeric ranges (2000-2022) and compound
    modifiers (protein-ligand) all use them correctly.

    Binary files are skipped by failing to decode as UTF-8 rather than by extension, so
    adding a new asset type never means editing this list.
    """
    for rel, text in text_files():
        if EM_DASH not in text:
            continue
        for n, line in enumerate(text.split("\n"), 1):
            col = line.find(EM_DASH)
            if col < 0:
                continue
            context = line[max(0, col - 32):col + 33].strip()
            problems.append(
                f"{rel}:{n}: em dash (U+2014) in {context!r}. Use a colon, comma, "
                "semicolon or parentheses, whichever the sentence wants.")


def check_control_chars(problems):
    """No literal control character in a text file.

    These are legal in a JavaScript string or regex and run correctly, which is exactly
    the problem: `api/_lib/names.js` carried a real NUL byte inside its UNSAFE character
    class for two phases and every test passed. What it broke was everything that reads
    the file as text. grep classifies a file containing NUL as binary and silently prints
    nothing, so a search for a symbol in that file returns no hits and reads as "unused";
    diffs and code review hide the byte entirely.

    Written as an escape (\\u0000) the behaviour is identical and the intent is legible.
    Tab, newline and carriage return are excluded because they are ordinary text.
    """
    # DEL plus the C0 range, minus the three whitespace characters that belong in a file.
    offenders = {chr(c) for c in range(32)} - {"\t", "\n", "\r"} | {"\x7f"}
    for rel, text in text_files():
        if not offenders.intersection(text):
            continue
        for n, line in enumerate(text.split("\n"), 1):
            for col, ch in enumerate(line):
                if ch not in offenders:
                    continue
                context = line[max(0, col - 32):col + 33].strip()
                problems.append(
                    f"{rel}:{n}: literal control character U+{ord(ch):04X} in {context!r}. "
                    f"Write it as an escape (\\u{ord(ch):04x}) instead: a NUL byte makes "
                    "grep treat the whole file as binary.")
                break   # one report per line is enough to find it


def main():
    problems = []
    allowed = csp_script_hashes(problems)
    used = set()
    for path in html_files():
        check_html(path, problems, allowed, used)
    check_runtime_pages(allowed, used, problems)
    # A hash nothing uses is a standing permission for a script that no longer exists,
    # and the one thing it can still do is let that exact script back in unnoticed.
    for digest in sorted(allowed - used):
        problems.append(f"vercel.json: script-src allows 'sha256-{digest}', which no page "
                        "uses. Remove it")
    check_data(problems)
    check_em_dashes(problems)
    check_control_chars(problems)

    if problems:
        print(f"Integrity check failed with {len(problems)} problem(s):", file=sys.stderr)
        for p in problems:
            print(f"  - {p}", file=sys.stderr)
        sys.exit(1)
    print("Integrity check passed: every inline script is hashed in the CSP; no unexpected "
          "origins, handlers, URL schemes, em dashes or control characters.")


if __name__ == "__main__":
    main()
