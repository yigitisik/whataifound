# Entry Schema

Every finding is one JSON object in `data/entries.json`. The schema is the product. Everything
else (site, search, company pages) is a rendering of it.

## Required fields

| Field | Type | Notes |
|---|---|---|
| `id` | string | Stable slug, never reused. `YYYY-MM-DD-short-name` |
| `title` | string | Plain, factual. No hype verbs ("stuns", "shatters") |
| `claim` | string | One sentence a smart non-expert can read |
| `field` | string | `mathematics` \| `computer-science` \| `biology` \| `chemistry` \| `physics` \| `materials` \| `medicine` \| `neuroscience` \| `astronomy` \| `archaeology` \| `engineering` \| `climate` \| `economics`. A new value needs a display name in the `fields` map in `data/vocab.json` |
| `date` | string | ISO date the result became public |
| `lab` | string | Organization credited. `Independent` if none |
| `model` | string | Model + version. `Unknown` if not disclosed |
| `verification` | enum | See below |
| `autonomy` | enum | See below |
| `sources` | array | `{label, url, kind}`. At least one `research` source for any grade above `claimed`. `url` must be `http(s)`. See [source kinds](#sources-what-each-link-is) |
| `added` | string | ISO date this entry was added to the registry |

## Optional fields

| Field | Type | Notes |
|---|---|---|
| `humans` | array | Named human collaborators |
| `year_posed` | number | Year the problem/conjecture was first posed. Lets the site show how long it stood before the result. Omit when there is no single origin year (open-ended empirical work) |
| `detail` | string | 2–5 sentences of context. What was actually new |
| `novelty_check` | string | What was searched, what turned up. **Write this even when clean** |
| `caveats` | string | Known objections, disputes, unreplicated parts |
| `independent_checks` | array | `{who, url, outcome}` |
| `registrations` | array | `{registry, id, url, title?, repository?, commit?, theorems?, checked?, note?}`. Where else this result is recorded, and what that record establishes. See [registrations](#registrations-what-a-machine-checked-elsewhere) |
| `discussion` | array | `{label, url}`. Threads where the result was debated (Hacker News, Stack Exchange, Reddit). Not a substitute for a primary source |
| `videos` | array | `{label, channel, youtube_id}`. Credible explainers only (official lab channels, established science press, recognized educators). Verify the ID resolves and the channel is who it claims before adding; never add hype-channel content |
| `tags` | array | Free-form: `combinatorics`, `protein-design`, `algorithms`. See [method tags](#method-tags) for four that are worth spelling the same way every time |
| `contributors` | array | `{name, github?, note?}`. Who added or corrected **this registry entry**. Not who made the discovery: that is `lab` and `humans` |
| `reviewers` | array | `{name, github?, note?}`. Who independently checked the entry and had it accepted. Pairs with `independent_checks`, which records *what* was checked; this records *who gets credit* |
| `revisions` | array | `{date, kind, note, url?}`. What has been edited on this entry since it was added, oldest first. See [recording a revision](#revisions-what-changed-since-the-entry-was-added) |

`name` is the only required key on either. `github` is a bare handle with no `@`, and the build
turns it into a link; a `url` key is rejected so there is no free-form scheme to smuggle. Both
render on the finding page and aggregate on
[whataifound.org/contributors](https://whataifound.org/contributors).

## `sources`: what each link is

Every source carries a `kind`. The registry's job is to keep the result apart from the claim made
about it, and an unlabelled list of links cannot do that: a paper, a press release and a rebuttal
look identical in it.

**The kind describes the role the link plays, never who published it.** A lone researcher announcing
their own result on X is an `announcement` exactly as a corporate press release is. Medium is
irrelevant: an X post can be an announcement, commentary or a challenge depending on who is speaking
and what they are doing. The reliable test for first-party is whether the author appears in the
entry's `humans`, or works for its `lab`.

- **`research`**: The work itself: paper, preprint, formal proof, dataset or code repository.
  Something a reader can open and check. **Any grade stronger than `claimed` requires one**; the
  build enforces this.
- **`announcement`**: The claim as first made public by the people behind it: press release,
  research blog post, or an individual's own post. The claim framed by those with the most at stake.
- **`coverage`**: News and press reporting, written by journalists rather than by the people who did
  the work.
- **`commentary`**: An independent write-up by someone who neither produced the result nor is
  reporting it as news. May support the claim, complicate it, or both.
- **`challenge`**: The case against: a critical review, rebuttal, failed replication, or prior work
  showing the result was already known.

Order within a kind is significance order, most authoritative first; the "strongest counterargument"
is simply the first `challenge`. The registry card shows the first three of each kind and then `+N`;
the finding page shows all of them. There is no cap in the data: never drop a link someone did the
work to find.

## `registrations`: what a machine checked elsewhere

Four other projects record neighbouring facts about the mathematics in this registry, two
public records do the same for medicine, and each one establishes something different. A registration cites one of their records and prints, beside
it, what that record does and does not establish.

A registration is **evidence about one record, not a verdict on the finding**. Nothing here
ranks an entry, an entry without one is not thereby weaker, and most of the registry is in
fields where no such project exists. The `certifies` sentence printed beside every record on
the finding page comes from the `registries` map in `data/vocab.json`, so the limit always
travels with the claim.

Each registry carries a `role`, which decides the heading its records render under. This is
the part that matters: these things are not the same, and one heading over all of them would
say a problem tracker had machine-checked something, or that a cleared device had been shown
to help patients.

| `role` | heading | who | what it establishes |
|---|---|---|---|
| `verification` | Machine-checked elsewhere | Palomar, ProofAtlas | a proof typechecks against a recorded statement |
| `trial` | Trial registration | ClinicalTrials.gov | what a study declared it would measure, and when |
| `regulatory` | Regulatory authorization | FDA AI-enabled devices | that a device may be marketed in the US for a stated use |
| `problem` | The open problem | MathDB | the problem's standing in the literature |
| `registry` | Also recorded at | vibemathed | that a parallel list holds the same result |

A new `role` is a code change, not a data change: it needs an entry in `REG_ROLE_HEADING` and
`REG_ROLE_SHORT` in `scripts/build-site.py`, and the build fails naming the missing one.

`scripts/check-registries.py` suggests candidates for entries that carry none. It never writes
a link, and the reason is in its docstring: an early version paired "Counterexamples to the
Gaussian moments conjecture" with the Jacobian conjecture at full confidence, because the
claim mentions the Jacobian conjecture as context.

```json
"registrations": [
  {
    "registry": "palomar",
    "id": "PALOMAR-2026-08-13-000001",
    "url": "https://palomar-registry.org/entry?id=PALOMAR-2026-08-13-000001&version=1",
    "repository": "teorth/sendov",
    "commit": "e356ef6d706cc8687369f3b21bb009587e88cbe9",
    "theorems": ["SendovConjecture.sendov", "SendovConjecture.phelps_rodriguez"],
    "checked": "2026-08-13",
    "note": "Permitted axioms are exactly propext, Quot.sound and Classical.choice."
  }
]
```

A trial registration needs only the identifier and its record. The `certifies` sentence beside
it says what a registration does not establish, so the entry does not have to:

```json
"registrations": [
  {
    "registry": "clinicaltrials-gov",
    "id": "NCT04838756",
    "url": "https://clinicaltrials.gov/study/NCT04838756",
    "title": "Mammography Screening with Artificial Intelligence (MASAI)"
  }
]
```

FDA records use the submission number as `id` (`K` for 510(k), `DEN` for De Novo, `P` for
premarket approval) and the FDA database page for that submission as `url`.

`registry` must be a slug in the `registries` map in `data/vocab.json`; adding a registry is a
one-object edit there (`name`, `home`, `role`, `operator`, `scope`, `certifies`), and it needs
no colour rule because a registration is not a grade. That one object also feeds
[/registries](https://whataifound.org/registries) and the methodology page, so a description
written once appears everywhere it is claimed.

`title` is the record's own name, for when the bare identifier is no use to a reader. A MathDB
id is a number; `MathDB 315904` tells nobody anything, and `MathDB: Sendov's conjecture` does.
Omit it where the identifier already reads well, as vibemathed's slugs do.

`repository`, `commit` and `theorems` only render under the `verification` role, because only a
mechanical check produces them. Setting them on a `problem` row is not rejected, but nothing
will show them.

`commit` must be a **full 40-character SHA**. A short SHA or a branch name points at something
that can move, and the whole value of a registration is that it pins what was checked. The
build rejects anything else.

`theorems` is the field worth the most care. It is where a claim broader than what was actually
proved becomes visible: `2026-05-erdos-unit-distance` carries a registration whose single
theorem is the *uniform-constant* form of the conjecture, which is narrower than the entry's
claim, and that is why the entry stays at `independent` rather than moving to `formal`. Record
the theorem names exactly as the registry states them, and use `note` for any scope limit the
names alone do not carry.

A registration landing is a `check` revision (see below), because it is someone outside the
lab checking the result. It does not by itself move a grade.

## `revisions`: what changed since the entry was added

Editorial rule 2 says an entry is never deleted: it is downgraded and annotated, and the
public git history is the credibility mechanism. That promise was only checkable by reading
commit messages. `revisions` puts it on the site.

```json
"revisions": [
  {"date": "2026-08-02", "kind": "regraded",
   "note": "Downgraded from author verified to claimed: classifying the sources showed no primary artifact, only a chat transcript."}
]
```

- **`date`**: ISO date of the edit. It cannot precede the entry's `added`, and the build
  rejects one that does.
- **`kind`**: `regraded` (a verification or autonomy grade moved), `check` (an independent
  check landed), `challenge` (a counterargument was cited), `correction` (a factual fix
  that left the grades alone). Defined in `data/vocab.json` like every other vocabulary.
- **`note`**: one sentence, shown verbatim in the activity feed on the home page. Say what
  changed and what moved it. Required: an edit with no stated reason records nothing.
- **`url`**: optional, `http(s)` only. What prompted the edit, when there is something to
  point at.

There is a fifth kind, `added`, which the build owns: it writes one per entry from the
`added` field, so the feed is never empty and the entry's own arrival is dated once.
Writing `"kind": "added"` into an entry is rejected.

Order oldest first. Nothing reads the order (the feed sorts by date across every entry),
but a revision list is a history and reads as one.

**Not every edit needs a row.** A typo fix, a reworded caveat or a new tag is not a
revision. The test is whether a reader who trusted this entry last month would want to
know: a grade moving, a check arriving, a counterargument appearing, a fact turning out to
be wrong.

## `verification`: how solid is it?

Ordered strongest to weakest. Be conservative; downgrade when unsure.

- **`formal`**: Machine-checked proof (Lean, Coq, Isabelle) or exact symbolic/computational
  verification that anyone can rerun. The gold standard.
- **`independent`**: Multiple qualified humans unaffiliated with the announcing lab have
  checked and confirmed it. For a clinical result, an external validation or replication by
  investigators unaffiliated with the developer counts.
- **`peer-reviewed`**: Published in a venue with real review. Note that this is *weaker* than
  `formal` for math but stronger for empirical claims.
- **`author-verified`**: The human collaborator checked it, no independent confirmation yet.
- **`claimed`**: Announced, not yet checked by anyone outside the lab. Default for press releases.
- **`disputed`**: Substantive technical objections raised and unresolved.
- **`known`**: The result turned out to already exist in the literature. Shown on the site as
  "Already known". **Keep these entries.** They are the most useful thing on the site and the main
  reason to trust it.
- **`refuted`**: Shown to be wrong.

## `autonomy`: how much did the AI actually do?

This column is the whole point. Most breathless claims collapse here.

- **`autonomous`**: AI produced the core idea and the proof/result with no human research
  input beyond posing the problem. In a clinical study, the AI made the call the study measured
  with no clinician reviewing it.
- **`ai-led`**: AI produced the key insight; humans formalized, checked, or cleaned up. In a
  clinical study, the AI's output drove the measured decision and a clinician or a confirmatory
  test checked it.
- **`collaborative`**: Genuine back-and-forth. Neither party would have gotten there alone.
- **`ai-assisted`**: Human drove the research; AI accelerated search, algebra, or literature review.
  In a clinical study, clinicians made the call and the AI flagged, triaged, or drafted.
- **`search-scaffold`**: AI is a component inside a human-designed search loop
  (FunSearch, AlphaEvolve, a generative chemistry pipeline). The system found it; the framing
  was human.
- **`retrieval`**: AI surfaced an existing result humans had overlooked. Valuable, but not a new
  result.

## Editorial rules

1. **A novelty check is mandatory before publishing.** Record what you searched even when it
   comes back clean. This field is what separates the registry from a press-release aggregator.
2. **Never delete an entry.** Downgrade its `verification` and add `caveats`, and record
   the change in [`revisions`](#revisions-what-changed-since-the-entry-was-added) so it is
   visible on the site rather than only in the git log. The public history is the
   credibility mechanism; quiet edits destroy it.
3. **A claim with no reproducible artifact caps at `claimed`.** No exceptions for famous labs. The
   build enforces this: an entry graded above `claimed` with no `research` source fails validation.
4. **Lab-announced results start at `claimed`** regardless of how confident the blog post sounds.
5. **`autonomy` is graded on the strictest defensible reading.** When a human posed the problem,
   suggested the approach, and checked the algebra, that is not `autonomous`.

## Medical entries

Medicine is graded on the same two scales as everything else. What changes is what counts as a
result, what counts as an independent check, and which facts a reader needs before trusting
either.

**What is in scope.** Two kinds of result:

- *A finding an AI produced*: a drug, a target, a variant classification, a signal clinicians
  could not see. Halicin, rentosertib and AlphaMissense are this kind.
- *Clinical validation of an AI system*: a peer-reviewed study measuring what the system did
  in care, or against clinicians on real or standardised patients. The result is the measured
  effect, negative ones included.

Benchmark and exam scores (MedQA, USMLE-style questions, published case challenges scored
without patients) are not clinical results and are out of scope. A product launch, a
deployment announcement or a regulatory clearance with no study behind it is not an entry
either. Products enter the registry through the studies that tested them, and their trial and
FDA records attach as [`registrations`](#registrations-what-a-machine-checked-elsewhere).

**`medicine` or `biology`.** `medicine` when the result has a clinical or therapeutic endpoint:
a drug, a diagnosis, a trial, a patient outcome, a model run on patient records. `biology` for
basic science that has not reached one, such as a protein structure or a phage genome.

**Evidence stage goes in `tags`.** The verification scale cannot tell a retrospective accuracy
study from a randomised trial, since both are `peer-reviewed`. The design is recorded with these
tags, as many as apply:

| tag | meaning |
|---|---|
| `preclinical`, `in-vivo` | laboratory or animal evidence only |
| `retrospective` | a model scored on data collected before the study |
| `prospective` | the system ran forward in time on new patients |
| `external-validation` | tested at sites or on data the developers did not train on |
| `rct` | randomised controlled trial |
| `phase-1`, `phase-2`, `phase-3` | drug trial phase |
| `real-world-data` | electronic health records, claims or registries at scale |
| `fda-cleared` | the system holds an FDA marketing authorization |

**Autonomy for a clinical study** grades the AI's role in the care decision the study
measured, not in writing the paper. An autonomous diagnostic that issues a result with no
clinician reading it is `autonomous`. A model whose output a clinician or a confirmatory test
then checks is `ai-led`. Triage, alerts, second reads and drafted notes that clinicians act on
are `ai-assisted`. When the study let clinicians override the system, the weaker grade wins.

**`independent` in medicine** means an external validation or replication by investigators
unaffiliated with the developer: another health system, another trial group, another country.
A developer's own held-out test set, or a second site the developer ran, is not independent.

**Novelty checks** name PubMed or Europe PMC and the query, and ClinicalTrials.gov when a
trial is involved. For a drug or a target, say whether it had been proposed before for the
same indication.

**Caveats every medical entry states**, because they decide how far a result travels:

- who funded and ran the study, and whether the vendor or developer was among the authors;
- the design (retrospective, prospective, randomised) and the comparator;
- how many sites and patients, and in which health system or country;
- whether the endpoint is a hard outcome (deaths, cancers found, disease progression) or a
  surrogate (an accuracy score, time saved, a lab value);
- for a model run on records, whether anyone outside the developer can access the data or the
  weights.

## Math notation

Formulas in `claim`, `detail`, `novelty_check`, `caveats` and `independent_checks[].outcome` are
written as TeX and typeset by the build. Do not use ASCII stand-ins (`d^k`, `sqrt 2`, `<=`) or
Unicode approximations (`d²`, `≤`): they render as plain text and cannot be laid out as math.

- **Inline** is `\(...\)`: `the record \(G(T) \gg \log T \log_2 T\)`. In the JSON every
  backslash is doubled, so that is `"\\(G(T) \\gg \\log T\\)"`.
- **Display** is `\[...\]`, in `detail` only, for a formula too long to sit in a line. On a phone
  it scrolls sideways rather than widening the page.
- **Not `$...$`.** The registry uses `$` as a currency sign, and a price must not turn into
  italics.
- **Inline fractions use a slash**, `\(1/L\)` or `\(\tfrac32\)`, never `\frac`, which forces the
  line apart.
- **A comma between digits needs a space**: `\((0, 0, -1/4)\)`. Written `(0,0,-1/4)`, it reads as
  one number with a decimal comma, and the build rejects it. A thousands separator is `1{,}076`.
- **Typeset variables in running text too**: `degree \(d\) and diameter \(k\)`, not `degree d`.
- **`title`, source labels and discussion labels stay plain text.** They become page titles,
  link names and chart labels, none of which can carry markup, so notation there is Unicode:
  `SOP₂ and SOP₃`, `below the 2ⁿ barrier`, `4×4`. The build rejects `\(` in any of them.
- Lean identifiers (`euler_breakdown_R3`) are names, not math: leave them as they are.

Common macros: `\mathbb{R}`, `\mathbb{Z}`, `\mathbb{E}`, `\log`, `\exp`, `\le`, `\ge`, `\gg`,
`\to`, `\infty`, `\varepsilon`, `\mathrm{SOP}_2` for a named class.

Where there is no markup, the formula is rewritten as readable Unicode rather than dropped: a
search snippet, a social card, JSON-LD and the feeds show `G(T) ≫ log T log₂ T`. `llms.txt`
and the API return the TeX source, which a language model or a script reads directly.

## Method tags

`tags` is free-form and stays that way, but four of them describe *how* the result was reached
rather than what it was about, and those are worth spelling identically every time so that
`/?tag=construction` is a real slice of the registry rather than a partial one:

| Tag | Use when the decisive step was |
|---|---|
| `construction` | An explicit object: a counterexample, a design, a witness, a better packing |
| `argument` | A proof or derivation, whether or not it was later formalised |
| `computation` | A search or numerical result that settles the question by exhaustion or scale |
| `formalization` | Restating an existing result in a proof assistant so a machine checks it |

Use at most one of the first three: they name the step that did the work, and an entry that seems
to want two usually wants the stronger one. `formalization` combines freely with the others,
because it describes verification rather than discovery, and often arrives in a later revision.

This is a convention, not a vocabulary. There is no enum in `data/vocab.json`, nothing validates
it, and an entry without one is not incomplete. Kept deliberately soft: a `resolution_method`
field would need a colour rule, a schema property, a render in two parity-checked templates and a
judgement call backfilled across every entry, to buy a partition that tags already approximate. If
these four turn out to carry real weight, promote them then, with the usage as evidence.

## The dataset endpoint

`data/entries.json` is the whole registry and the thing to take if you want all of it.
`/api/dataset` answers the narrower question: one field, one grade, everything since a date.

```
GET /api/dataset?field=mathematics&verification=formal
GET /api/dataset?since=2026-08-01&limit=10
```

| Parameter | Accepts |
|---|---|
| `field`, `verification`, `autonomy` | One value from the vocabulary. An unknown value is a `400` naming the accepted set, not an empty list |
| `lab`, `tag` | An exact value. These are open vocabularies, so no match is an empty `200` |
| `since` | `YYYY-MM-DD`, compared against `added` (when the entry reached this registry, not when the result was published). Inclusive |
| `limit`, `offset` | Integers, `limit` up to 500 |

The reply is `{version, generated, license, fields, total, count, offset, entries}`, newest first.
`total` is the size of the whole filtered set, so `total` against `count` is what tells a caller
whether to page. `generated` is the latest date in the data, not a build clock.

`fields` names the contract, which is the reason to prefer this over the raw file: entries carry
`id`, `title`, `claim`, `field`, `date`, `added`, `lab`, `model`, `verification`, `autonomy`,
`tags`, `humans`, `year_posed`, `sources` and a derived `url`. Optional fields are omitted when
absent rather than sent as `null`. `data/entries.json` may gain fields at any time without those
appearing here; removing one from this list is a `version` bump.

The endpoint reads no database and no environment, so it keeps working when Postgres is gone. It
is generated into `api/_lib/dataset.js` by `build_api_dataset()` at build time, for the same
reason `registry.js` is: a function that opens a data file at request time depends on that file
being traced into the bundle, which fails quietly and only in production.

## Adding an entry

```json
{
  "id": "2026-07-19-jacobian-conjecture",
  "title": "Counterexample to the Jacobian conjecture in dimension 3",
  "claim": "An explicit polynomial map with constant Jacobian determinant -2 that is not invertible, disproving an 87-year-old conjecture.",
  "field": "mathematics",
  "date": "2026-07-19",
  "lab": "Anthropic",
  "model": "Claude Fable 5",
  "humans": ["Levent Alpöge"],
  "year_posed": 1939,
  "verification": "formal",
  "autonomy": "collaborative",
  "sources": [{"label": "Explainer", "url": "https://jacobianfun.org/jacobian-explained",
               "kind": "research"}],
  "added": "2026-07-20"
}
```

Add the object to `data/entries.json`, then run `python3 scripts/build.py`. The site is
pre-rendered, so an entry that isn't built isn't on the site. See
[CONTRIBUTING.md](CONTRIBUTING.md).

## What the build enforces

`scripts/build-site.py` validates before writing anything and stops on the first pass with a
message naming the entry and the problem. It is the only place a typo gets caught, so it is
deliberately strict:

- `id`, `title`, `claim`, `date`, `field`, `lab`, `model`, `verification`, `autonomy` must all be
  present and non-empty.
- `verification` and `autonomy` must be one of the values above; `field` must appear in `data/vocab.json`'s `fields` map.
- `date` must be `YYYY-MM-DD`.
- `id` must be unique and URL-safe (lowercase letters, digits, `-`, `_`, `.`). It becomes both a
  filename and a URL path segment.
- Every `url` in `sources`, `discussion` and `independent_checks` must start with `http://` or
  `https://`. `javascript:` and `data:` are rejected: these become `href`s on the page. The CSP
  would block a `javascript:` link on click, but the build refuses one anyway rather than rest
  on a header being deployed correctly. An `independent_checks` entry
  may omit `url` entirely (an in-house recomputation or a blind assessment has none).
- `youtube_id` must be a valid 11-character YouTube id: it is interpolated into an iframe `src`.
- Every formula must parse, and its `\(` / `\[` must be matched and not nested. Display math is
  `detail`-only, a title or link label may not contain TeX, and a comma between two digits
  inside a formula is rejected (see [Math notation](#math-notation)).

Entry *text* (`title`, `claim`, `detail`, `novelty_check`, `caveats`) is escaped at render time, so
markup in it is displayed rather than executed. It is still flagged for review by
`check-integrity.py`, since it usually means a bad copy-paste.
