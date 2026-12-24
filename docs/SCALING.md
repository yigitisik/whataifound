# Scaling the registry

What to do when one JSON file stops being enough, and how to tell. For maintainers.

`data/entries.json` holds the entries and `data/vocab.json` holds the grades.
The API and the contribution form read `data/entries.json` directly, so neither holds a copy.

**A database is the last step here, not the first.** The number growing fastest is the size of
the home page's data download, and splitting that file fixes it without one.

## Stages

`build.py` runs `scripts/check-size.py`, which prints the first three numbers and warns when one
reaches its trigger. A warning never fails the build. Stages are independent: take whichever
one triggers.

| Stage | Trigger | What to do |
|---|---|---|
| 0 | None reached | Keep the JSON file. |
| 1 | `entries.json` reaches 800 KB compressed | Split the browser download |
| 2 | The full `/api/dataset` response reaches 3 MB | Page the endpoint by default |
| 3 | `entries.json` reaches 10 MB, or entry pull requests regularly conflict | One source file per entry |
| 4 | A need files cannot meet (see below) | Move editing to Postgres |

### Stage 1: split the browser download

Generate a small index (ids, titles, claims, grades, dates, labs, tags, source kinds, check
counts) and load that on the home page and `/visuals`. Fetch the full text only for search,
export, and cards beyond the pre-rendered ones. On the December 2026 data the index was about
85 KB compressed, against 532 KB for the full file.

Keep `data/entries.json` public and unchanged. Search reads the long fields too, so it has to
wait for the full text rather than quietly search less.

### Stage 2: page the endpoint

Vercel refuses a function response over 4.5 MB. Give `/api/dataset` a default `limit`. A caller
that sends no `limit` gets every entry today, so this changes the contract: bump `VERSION` in
`api/dataset.js` and update `docs/SCHEMA.md`.

### Stage 3: one source file per entry

Make the per-entry files the source and generate `data/entries.json` from them, so its URL and
shape do not change. Two things assume a single source file and must change in the same pull
request: `api/_lib/github.js`, which writes it, and the guard in
`.github/workflows/rebuild-bot.yml`, which refuses a submission that touches anything else.

### Stage 4: move editing to Postgres

Size alone is not a reason. These are:

- several maintainers editing at the same time;
- maintainers who need to edit without git;
- queries that join entries to accounts or proposals.

**Recommended design: edit in the database, publish through git.** Confirm it when the time comes.
Entry tables live in the existing Postgres. An export writes `data/entries.json` and opens a
pull request, and everything after that works as it does now. This keeps the public history of
every grade change, review before publication, the integrity check on committed files, and a site
that stays up when the database is down. Serving pages straight from Postgres would lose all four.

`data/vocab.json` stays in git: a new grade also needs a colour rule and a rebuild.

To switch:

1. Add the entry tables as the next numbered file in `db/`.
2. Write the import from `data/entries.json`.
3. Write the export, in the byte format of `serialiseEntries()` in `api/_lib/github.js`.
4. Prove that import followed by export reproduces the committed file byte for byte. Preserve
   entry order and key order, or the first export rewrites the whole file.
5. Run both for a while: keep editing the file, re-import after each merge, and compare.
6. Switch editing to the database, and point approved submissions at it.

To roll back, stop exporting and edit `data/entries.json` by hand again. Merge or discard any open
export first; edits never exported exist only in the database.

## Measurements, 24 December 2026

396 entries, 1.9 MB. Processing times are from an M1 laptop, so expect a phone to be slower. The
larger sizes repeat the real entries.

| Entries | File size | Parse | Search, per keystroke |
|---|---|---|---|
| 396 | 1.9 MB | 3 ms | 0.1 ms |
| 1,980 | 9.5 MB | 17 ms | 0.4 ms |
| 9,900 | 47 MB | 109 ms | 6 ms |

- **Download:** 532 KB compressed, up from 39 KB on 1 August and growing by about 140 KB a
  month. That reaches the stage 1 trigger around late February 2027. An unchanged file costs a
  returning visitor no download.
- **Minifying** the file saves about 2% compressed. The size is the prose.
- **API:** `/api/dataset` answered in 0.2 to 0.3 seconds, and 0.8 on the first request.
- **Git:** 61 versions of the file took 7.4 MB on disk.
- **CI:** the rebuild step took 4 seconds.
- **Submissions:** the bot reads the file through GitHub's raw mode, which stops at 100 MB.
