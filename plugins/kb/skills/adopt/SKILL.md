---
name: adopt
description: >
  Take over an existing folder of markdown as an Open Knowledge Format knowledge
  base. Surveys what is there, separates sources from articles, writes okf.toml
  describing the layout it found, backfills OKF frontmatter with provenance
  recovered from git history, and gets kb-health green without rewriting any
  file's body. Use for "adopt this folder", "turn my notes into a KB" or "make
  this an OKF bundle". An empty directory belongs to /kb:init.
disable-model-invocation: true
allowed-tools: Read Write Edit Bash(kb-*) Bash(kb-log add *) Bash(claude plugin list *) Bash(git log *) Bash(git status *) Bash(git diff *) Bash(git show *) Bash(git add *) Bash(git commit *) Bash(mkdir *) Bash(ls *) Bash(find *) Bash(rg *) Bash(date *)
---

# Adopt an existing folder

Turn a directory that already holds markdown into an OKF v0.3 bundle without destroying what is there.
Adopt describes the layout it finds and does not impose one: `[paths]` in `okf.toml` exists so that a folder calling its zones `notes/` and `articles/` keeps those names.

Never rewrite the body of an existing file, in any step.
You may add or normalise frontmatter, and you may move a file once the user has agreed to that move, but you may not change what a file says.
Moves are deliberately not pre-approved, so each one reaches the user as a permission prompt.

## Contents

- 0. Guard rails
- 0a. Upgrade a bundle that declares OKF 0.2
- 1. Check the tooling
- 2. Survey
- 3. Propose the mapping
- 4. Write okf.toml and the log
- 5. Backfill frontmatter
- 6. Generate and verify
- 7. Write CLAUDE.md and settings
- 8. Commit and hand over

## 0. Guard rails

Run `kb-doctor --min-version 0.2.0` before anything else.
Any non-zero exit means the installed okf-kb is older than this plugin needs, so stop, tell the user to reinstall it as the README describes, and do not write an install command yourself.

If `okf.toml` already exists, this is a bundle.
Run `kb-doctor paths` and read its `okf_version`.
When it is `0.2` or older, go to step 0a.
Otherwise stop and offer `/kb:health`.
If the directory holds no markdown at all, stop and offer `/kb:init`.

## 0a. Upgrade a bundle that declares OKF 0.2

A bundle whose root index declares `okf_version: "0.2"`, or declares none, is read as OKF 0.2.
The writing commands (`kb-index`, `kb-log add` and the write mode of `kb-provenance migrate`) refuse to write into it until it is upgraded.
Check the tooling in step 1 first, then show what the upgrade would do:

```bash
kb-upgrade --dry-run
```

Read the diff with the user.
It lists each file whose frontmatter lines change, each index file it renames from uppercase to lowercase, the `okf.toml` keys it moves into the root index, and a `note` line for every value it leaves alone, such as an author that is not an actor id or a source that does not resolve.
Ask whether to go ahead.
The upgrade needs a clean git tree, so ask the user to commit or stash first if `git status` shows changes.
Then run it:

```bash
kb-upgrade
```

The upgrade rewrites `log.md` into the dated form and rewrites no other body, so say that the `log.md` rewrite is the one body change adopt allows.
It restores every file if a write fails, and tells you so.
Afterwards run `kb-health`, tell the user what the `note` lines left for them, and stop.

## 1. Check the tooling

Step 0 already ran `kb-doctor --min-version 0.2.0`.
Follow `${CLAUDE_PLUGIN_ROOT}/references/tooling.md` exactly.
Keep the list of enabled optional plugins for step 7.

## 2. Survey

Build a picture before proposing anything:

```bash
find . -name "*.md" -not -path "./.git/*" | head -100
find . -name "*.md" -not -path "./.git/*" | wc -l
find . -maxdepth 2 -type d -not -path "./.git*"
rg -l "^---" --glob "*.md" | wc -l
git log --oneline | wc -l
```

Then read a representative sample, enough to answer four questions.
How much already has frontmatter?
Which files are sources (a fetched paper, a clipping, a transcript) and which are synthesis drawing on several of them?
Is there a hand-maintained `README.md` or `INDEX.md`? If so, read it, because it is the best draft of `[directories]` and `[[groups]]`.
How deep is the git history? History is what lets step 5 recover real provenance instead of stamping today.

Also list the originals that no markdown stands for: `.docx`, `.pptx`, `.xlsx`, `.xls`, `.epub`, `.msg` and PDFs with no `.md` beside them.
A `.doc` or `.ppt` cannot be converted, so list it too and do not skip it silently.

## 3. Propose the mapping

Present a concrete plan and get agreement before moving a single file:

- which directory becomes the raw zone and which the wiki zone, keeping the existing names;
- any file you propose to move, and why, keeping that list as short as honestly possible (if sources and articles are already apart, move nothing);
- the starting taxonomy, drawn from the existing index or directory names;
- every original you propose to move into `<raw>/documents/`, created only if the user agrees to at least one, because a Word or PowerPoint file beside the articles is a source and not noise;
- every file you could not classify, listed rather than swept into one side.

Where sources and articles are intermixed in one directory, propose a split and let the user confirm each ambiguous file.

Do not convert the originals here.
`/kb:compile` runs `kb-ingest convert` on each one in its step 2 and then integrates the markdown as a new source, whereas converting during adoption would put it before the baseline commit, which compile skips.
If `kb-ingest` reports the `[ingest]` extra missing, relay the install command from its error or from `kb-doctor --require kb-ingest`, and never compose one.
A misclassification either freezes an article as an immutable source or lets a source be rewritten as an article.

## 4. Write okf.toml and the log

Describe the agreed layout:

```toml
[bundle]
title = "…"          # a seed for the root index, which holds the version

[paths]                 # only for names that differ from wiki, raw and output
wiki = "articles"
raw = "notes"

[directories]
"…" = "…"

[[groups]]
title = "…"
directories = ["…"]
```

Omit `[paths]` entirely when the folder already uses `wiki/` and `raw/`.
Then run `kb-doctor paths` and use the `wiki`, `raw`, `output` and `log` values it prints for every path from here on.
This skill calls them `<wiki>`, `<raw>`, `<output>` and `<log>`.

If `<wiki>` holds an unversioned `INDEX.md` (a hand-maintained index with no `okf_version`), the tools read the bundle as OKF 0.2 and refuse to write into it, so handle that file before any command that writes.
Step 3 already used it as the draft of `[directories]` and `[[groups]]`.
Ask the user to agree to renaming it with `git mv <wiki>/INDEX.md <wiki>/index.md` and adding `okf_version: "0.3"` as its only frontmatter.
`kb-index` then regenerates its listing, and the original text stays in git history.

Create `<output>` and add it to `.gitignore` if it is missing.
Create `<log>` now with one entry, because the root index links to the log and a missing log fails the broken-link check:

```bash
kb-log add --type init --title "Existing notes adopted as an OKF bundle" --line "Adopted <N> files: <M> sources, <K> articles."
```

`kb-log add` writes today's date and the dated heading itself.
Step 8 edits the entry's body to the real counts.

## 5. Backfill frontmatter

Every non-reserved `.md` under `<wiki>` needs parseable frontmatter with a non-empty `type` to meet OKF §11.
Find out how much is missing first:

```bash
kb-provenance migrate
```

It lists articles that declare no provenance, with any `## Sources` links in their bodies, and modifies nothing.
Then let the tool write the provenance it can derive from git history:

```bash
kb-provenance migrate --write
```

For each article not yet in the OKF shape it converts a legacy `source_files` list into `sources`, and stamps `generated` from the creation commit (its date, its model trailer and its commit).
It leaves out whatever history cannot support, so an article with no history gets no `generated` block and a source whose creation commit names no model gets no `author`, and it names every article it could not stamp.
It never writes `verified` and never changes a body.
Read `git diff` before going on, and report the articles without `generated` in the handover.
An absent field is honest, and a fabricated one poisons the trust signal.

Then write the remaining frontmatter the bundle template's `CLAUDE.md` describes, such as `type`, `title` and `description`.

`sources`: for an article the tool did not convert, because it has no `source_files` list, turn the links in its `## Sources` section into the provenance array.
Where there is no such section and the origin is not recoverable, leave `sources` out and report it in the handover.
`kb-health` still requires a `## Sources` section in every article, so add one that states the absence instead of faking a citation:

```markdown
## Sources

_No source recorded. Adopted from existing notes._
```

This is the only body addition adopt makes, and it is an addition, not a rewrite.

Never write `verified`.
Every adopted article is unverified until a human reads it against its sources.
Where the user already wrote a title or summary, use it verbatim in `title` and `description`.
Anything you compose follows `${CLAUDE_PLUGIN_ROOT}/references/house-style.md`.

## 6. Generate and verify

```bash
kb-index
kb-health
```

Work the report until it is clean.
Expect broken links: adopted folders often have relative links that assumed another root, and `[[wikilinks]]` that the conventions do not use.
Fix links, and never delete content to make a check pass.
Clean means no findings of level `error`: once `kb-health` exits 0, run `kb-index --health-passing`. Warnings and info findings do not block it.
Never claim passing health without that run in this session, and never pass `--stamp-compiled`.

## 7. Write CLAUDE.md and settings

Write the bundle's `CLAUDE.md` and `.claude/settings.json` from `${CLAUDE_SKILL_DIR}/../init/templates/`, with the placeholders `/kb:init` fills, and with the layout you adopted in place of `wiki/` and `raw/`.

If a `CLAUDE.md` exists, do not overwrite it.
Show the user what the template would add and merge only what they accept, because their instructions may encode conventions you have not seen.

If a `.claude/settings.json` exists, merge the template's permissions and `enabledPlugins` into it.
Replace `Skill(kb:wiki-search)` with `Skill(kb-query:wiki)`, since the old skill no longer exists, and make sure `Bash(kb-graph:*)`, `Bash(kb-read:*)` and `"kb-query@okf-kb": true` are present.
Parse the merged file before moving on.

Offer the two `.vscode/` files from the same templates, and merge rather than replace where one exists, keeping every setting and task the user already had.
While in a tasks file, fix two kinds of stale task, rewriting them rather than only reporting them, because a broken task fails silently until someone runs it:

- a tool run through a project environment the bundle no longer has, such as `uv run kb-health` where `kb-health` is now a uv tool;
- an unprefixed skill name from an old `.claude/skills/` copy.
  Compile, health, verify, init and adopt ship in `kb`, wiki in `kb-query`, capture, meeting and update-brief in `kb-capture`, ingest and transcribe in `kb-ingest`, and video in `kb-video`.
  So `/capture` becomes `/kb-capture:capture`, and the retired `/kb:wiki-search` and `/wiki-search` become `/kb-query:wiki`.

Also replace emoji written as `\uXXXX` escapes with the literal characters, so the labels stay readable in the source.

## 8. Commit and hand over

Edit the body of the `<log>` entry from step 4 to state the counts: files adopted, frontmatter backfilled for <K>, provenance recovered from git for <J> and absent for <K-J>, and anything unresolved.
Stage the files this skill created or changed, by name or by directory (`okf.toml`, `<wiki>`, `.gitignore`, `CLAUDE.md`, `.claude/`, `.vscode/`, and any file the user agreed to move).
Then commit as `init: adopt existing notes as an OKF bundle`.
Do not use `git add -A`, because the folder may hold unrelated work in progress.

Tell the user, briefly:

- what was classified as source and as article, and anything you were unsure of;
- which articles have no recoverable provenance;
- that every article is unverified, and `/kb:verify` is the only way that changes;
- that `/kb:compile` integrates sources not yet reflected in the wiki, and treats the adoption commit as its starting point.
