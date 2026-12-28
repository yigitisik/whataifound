# Governance

This project aims to be run by four or five maintainers rather than one. This document says what
that role is, how someone reaches it, and which decisions a single maintainer may not make alone.

The registry's only asset is that its grades can be trusted. Every rule below exists to protect
that, and nothing else.

## Roles

| Role | What it means | How you get there |
|---|---|---|
| **Contributor** | Opened a merged PR, submitted an entry that was accepted, or filed a grade challenge or independent check that was accepted. | Do it once. No invitation needed. |
| **Reviewer** | Trusted to review other people's entry PRs. Reviews carry weight; a maintainer merging against a reviewer's objection has to say why. | Three accepted independent checks, or five merged entries, and a track record of citing sources rather than asserting. Invited by a maintainer. |
| **Maintainer** | Merge rights. Listed as an author in [CITATION.cff](CITATION.cff) and shown on the contributors page. Shares the operational load below. | Sustained work as a reviewer, plus agreement of the existing maintainers. Not a reward for volume: the bar is judgment about evidence. |

Credit is not symbolic. A maintainer is an author of a citable dataset, and `CITATION.cff` is
edited in the same PR that adds them.

## What one maintainer may merge alone

Alone:

- A new entry that goes in at `claimed` or another grade the evidence plainly supports.
- Any change that lowers a `verification` grade, or adds a caveat.
- Typos, styling, tooling, docs.

**Needs a second maintainer:**

- **Any PR that raises a `verification` or `autonomy` grade.** An upgrade is the shape a
  promotional edit takes, and it is the one direction that costs the registry credibility if it is
  wrong. Requires new evidence, cited in the PR.
- **Any PR touching a maintainer's own work, or their employer's.** Contributing your own result is
  welcome and expected; grading it yourself is not. Declare the conflict in the PR and let someone
  else merge.
- Changes to the grading vocabulary (`data/vocab.json`), the editorial rules, or this file.
- Anything touching `scripts/`, `.github/`, `app.js` or `vercel.json` in a PR that also changes
  `data/entries.json`. CI already warns on this; treat it as a code change, never as an entry.

## Settling disagreement about a grade

The weaker grade stands until the disagreement is resolved. This is the same rule contributors
already follow ("both grades set to the weaker reading when arguable"), applied to maintainers.

If maintainers cannot agree, the entry keeps the lower grade and the objection goes in `caveats`
with its citation. A disputed record that says so is worth more than a confident one that is wrong.
Entries are never deleted to end an argument.

## Operational access

Co-ownership is not real while one person holds every key. Current state and intent:

| Asset | Today | For co-ownership |
|---|---|---|
| Repository | Single owner | Maintainers get write; admin stays with the owner initially |
| Vercel project | Single account | Maintainers added to the project so a deploy is not blocked on one person |
| Domain and DNS | Single owner | Documented, transferable; not shared by default |
| Merge protection | None | Require a passing build and one approving review on `main` |
| **Google OAuth client** | Single account | At least two people able to rotate the client secret |
| **Supabase project** | Single account | At least two people with access; the account table is the only personal data the project holds |
| **`SESSION_SECRET`** | Single holder | Two holders. Rotating it signs every reader out, which is the intended emergency lever |
| **GitHub App key** | Single holder | Two holders. This is the credential that can push a branch to this repository |

The last four arrived with accounts, and they change what this section is for. Until then
every asset above was a convenience: losing access delayed a deploy. A database of reader
identities is different. **One person must not be the only one who can rotate a leaked
secret or answer a deletion request**, and a maintainer who cannot do either is a
maintainer in name only. Treat granting these as part of the maintainer role, not as an
afterthought once someone has been in it a while.

The GitHub App deserves naming separately, because it is the one credential that can
write to this repository without a human. What limits it is not trust but scope, in two
places that are both worth keeping:

- The App holds **Contents** and **Pull requests** and nothing else. It has no Actions or
  Workflows permission, so it cannot edit the check that constrains it.
- `.github/workflows/rebuild-bot.yml` refuses any `submission/**` branch whose diff
  touches a file other than `data/entries.json`.

Neither is sufficient alone; the second is the one a reviewer can read. If the App's key
leaks, the worst an attacker can do is open pull requests that a maintainer still has to
merge, and they cannot reach `scripts/`, `app.js` or `.github/` at all.

## Who can decide what

Approving a submission in `/admin` opens a pull request. It does not merge one, and it is
not an editorial decision: the decision is still made on the diff, under the same rules as
a pull request that arrived from a fork. Nothing about the in-UI contribution path changes
who may merge, and nothing in it can move a grade without a citation.

`accounts.role` is written by a direct SQL statement and by nothing else. There is no API
that grants a role, deliberately, so the ladder in this document cannot be climbed by
anything a browser can send.

Personal data carries obligations the rest of the project does not have: what is stored,
why, and how to erase it are set out on [/privacy](https://whataifound.org/privacy), and
that page changes in the same pull request as any change to what is stored.

Anyone accepting a maintainer role should be told exactly which of these they get and which they do
not, before they accept.

## Leaving

Say so in an issue or privately. Maintainers who step down move to reviewer, keep their authorship
in `CITATION.cff` for the versions they helped build, and lose merge rights. Inactivity is not
misconduct; a maintainer inactive for six months may be moved to reviewer by the others, and can
come back by asking.

## Changing this document

A PR, and agreement of the maintainers. If there is only one maintainer, changes here should still
go through a PR so the reasoning is on the record for whoever joins next.
