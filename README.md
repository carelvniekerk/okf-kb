# okf-kb

Tooling and skills for agent-maintained [Open Knowledge Format][okf] knowledge
bases.

[okf]: https://github.com/open-knowledge-format/open-knowledge-format

The code follows OKF v0.3, as `SPEC.md` stood at commit `527e81a`.

## The idea

Notes rot because writing them and maintaining them are different jobs, and
only the first one is interesting. You collect a paper, a video, a meeting note,
a scribbled page — and then nobody goes back to reconcile the new thing against
the twenty things already there.

okf-kb splits those jobs between you and an agent, along a line that keeps both
honest:

```text
raw/                            wiki/
sources you collect      →      articles the agent maintains
never rewritten                 regenerated, cross-linked, indexed
```

**`raw/` is yours.** Papers, clippings, transcripts, voice notes. Whatever
lands here keeps its body verbatim — nothing rewrites what a source says.

**`wiki/` is the agent's.** An OKF v0.3 bundle of synthesised articles,
cross-linked, with generated indexes. You do not hand-edit it.

**Compilation moves the first into the second**, with provenance tracked per
source. Every claim traces back to the file it came from, which is what makes
the wiki safe to trust and safe to regenerate: delete a source and the agent
knows exactly which articles are now standing on nothing.

The knowledge base is a plain git repo of markdown. No database, no service,
no lock-in — if you stop using these tools tomorrow, you still have your notes.

## How you use it

Day to day the loop is short:

```bash
/kb-ingest:ingest 2402.12345         # a paper, a URL, a PDF or Word file → raw/
/kb-video:video <youtube-url>        # a talk → transcript + frames → raw/
/kb-capture:capture note             # something you said out loud → raw/
/kb-capture:capture meeting          # notes or a recap + its calendar event → raw/

/kb:compile                          # integrate everything new into wiki/
```

`/kb:compile` is the pipeline that does the real work. It transcribes
handwritten notes, converts PDFs, Office documents and e-books, detects which sources are new, modified or
deleted, classifies each one, finds the existing articles it relates to,
applies a type-appropriate update strategy, regenerates the indexes, runs the
health checks, and commits.

Then you *ask questions*, which is the point of having done any of it:

```bash
/kb-query:wiki what do we know about speculative decoding
```

Wiki first, web second — the skill exists to stop an agent googling something
you already wrote down. It searches, follows the wiki's cross-links and
backlinks when one article is not enough, and works from any project, not only
from inside the knowledge base.

Periodically:

```bash
/kb:health          # broken links, orphans, stale sources, missing Sources sections
/kb:verify <path>   # record that a human read an article against its sources
```

`/kb:verify` is the only path to a `human:` sign-off in an article's
provenance. Nothing automated can write one, because the whole meaning of that
entry is that a specific person checked a specific article and found it
faithful.

## Getting started

Install the tools:

```bash
uv tool install "okf-kb[ingest] @ git+https://github.com/carelvniekerk/okf-kb"
```

Install the skills:

```bash
claude plugin marketplace add carelvniekerk/okf-kb
claude plugin install kb@okf-kb
claude plugin install kb-query@okf-kb
```

Then, in the directory you want the knowledge base to live in:

```bash
/kb:init            # an empty directory
/kb:adopt           # a directory that already holds markdown
```

`/kb:init` interviews you briefly, scaffolds the structure, writes `okf.toml`
and a `CLAUDE.md` describing the bundle to future agents, and leaves you with a
green `kb-health`. `/kb:adopt` does the harder thing: it surveys what is
already there, decides which files are sources and which are already
wiki-shaped, writes an `okf.toml` describing **the layout it found** rather
than imposing one, and backfills OKF frontmatter with provenance recovered from
git history. Neither rewrites the body of an existing file.

### Picking extras

Extras are opt-in so a core install stays light. Match them to the plugins you
install — a missing extra does not fail at install time, only at the moment the
skill that needs it runs:

| Plugins you want | Install |
|---|---|
| `kb`, `kb-query`, `kb-capture` | `okf-kb` |
| …and `kb-ingest` | `okf-kb[ingest]` |
| …and `kb-video` | `okf-kb[video]` |
| …both | `okf-kb[all]` |

`kb-doctor` reports what is actually present and prints the command that adds
the rest:

```bash
kb-doctor                        # what is installed
kb-doctor --require kb-video     # exit non-zero if kb-video would fail
```

### Upgrading

The plugins update themselves, and the `uv` tool does not, so a skill can need a newer okf-kb than the one installed.
Each skill that writes runs `kb-doctor --min-version 0.2.0` first, and stops on any non-zero exit.
When that happens, reinstall the tool.
`kb-doctor` prints the command, which keeps the extras you already have.
An older bundle then needs `kb-upgrade --dry-run` and `kb-upgrade`: the tools read an OKF 0.2 bundle but refuse to write into it.

Adding an extra later means reinstalling, and `uv tool install --force`
*replaces* the environment — so the command has to name every extra you want to
keep, not just the new one. `kb-doctor`, and the errors the tools raise, always
compose it that way. Paste what they give you rather than writing your own.

## Claude desktop app

Desktop chat runs skills in a cloud sandbox that has neither the `kb-*` tools
nor your bundles, so the `wiki` skill reaches them through `kb-mcp`, the same
MCP server the `kb-query` plugin starts in Claude Code.

1. Install the tools as in [Getting started](#getting-started), and give the
   user config a `default` bundle (see
   [Using a knowledge base from another project](#using-a-knowledge-base-from-another-project)).
   The desktop app starts the server outside any project, so that default is
   the only scope it sees. Check it with `cd ~ && kb-doctor bundles`.
2. Add the server to
   `~/Library/Application Support/Claude/claude_desktop_config.json`. The app
   does not see your shell's `PATH`, so use the absolute path that
   `which kb-mcp` prints:

   ```json
   {
       "mcpServers": {
           "okf-kb": {
               "command": "/Users/you/.local/bin/kb-mcp"
           }
       }
   }
   ```

3. Restart the app. The `okf-kb` tools appear under the connectors menu.
4. From a clone of this repository, zip the skill and upload `wiki.zip` under
   Settings > Capabilities > Skills:

   ```bash
   cd plugins/kb-query/skills && zip -r wiki.zip wiki
   ```

The server's own instructions already tell the model to check the wiki first,
so step 4 is optional; the skill makes the procedure stricter. An uploaded
skill is a copy, so re-upload it when `SKILL.md` changes.

## Meeting notes from photos on your phone

`/kb-capture:photo-meeting` needs no bundle, no `kb-*` tool and no Mac.
You send photos of a whiteboard, slides or handwritten pages, it reads them, looks the meeting up on your Google and Microsoft 365 calendars, interviews you about the gaps and takes a typed or dictated brain dump.
It returns one zip with a meeting-log note and the images worth keeping.
Photos of handwritten pages stay out of the zip and appear only as a transcription.

To use it from the Claude app, zip the skill from a clone of this repository and upload it under Settings > Capabilities > Skills, then connect the Google Calendar and Microsoft 365 connectors:

```bash
cd plugins/kb-capture/skills && zip -r photo-meeting.zip photo-meeting
```

On the Mac, unzip into the bundle's source folders, add `author: human:<id>`, then run `/kb-ingest:ingest` or `/kb:compile`.
An uploaded skill is a copy, so re-upload it when `SKILL.md` changes.

## Plugins

| Plugin | Skills | Needs |
|---|---|---|
| `kb` | `init`, `adopt`, `compile`, `health`, `verify` | core install |
| `kb-query` | `wiki`, `export-note` | core install; adds notes only to a raw zone that accepts them; ships the `okf-kb` MCP server |
| `kb-ingest` | `ingest`, `transcribe` | `[ingest]` extra |
| `kb-video` | `video` | `[video]` extra + `ffmpeg` |
| `kb-capture` | `capture`, `meeting`, `update-brief`, `photo-meeting` | core install + calendar/mail connectors; `photo-meeting` needs neither the install nor a bundle |

`kb` is the only one you need. The rest are separate because their extras are
heavy — `[video]` pulls torch — and because not every knowledge base wants a
daily brief wired to a calendar.

Skills are addressed by the plugin that ships them: `/kb:compile`,
`/kb-video:video`, `/kb-capture:capture`.

## Commands

The skills drive these; you can also run them directly.

| Command | Purpose |
|---|---|
| `kb-index` | Regenerate every index file from article frontmatter; `--require-okf 0.3` fails on an outdated install |
| `kb-log` | `kb-log add` writes one entry to `wiki/log.md` in the OKF dated form |
| `kb-upgrade` | Move a bundle from OKF 0.2 to 0.3; `--dry-run` shows the changes first |
| `kb-health` | Automated health checks; timestamped report to `output/` |
| `kb-search` | BM25 full-text search with tag and type filters, across one or several bundles |
| `kb-stats` | Article counts, word counts, link density, orphans |
| `kb-graph` | Walk the wiki's cross-links: section roots, one article's backlinks, neighbours, shortest path |
| `kb-read` | Print one article, or one section of it, from any knowledge base in scope; refuses paths outside the wikis |
| `kb-provenance` | Map, retract, classify and migrate source provenance; `relink` repairs source paths after a page moves |
| `kb-ingest` | Fetch arXiv papers, convert PDFs (with their figures), Word, PowerPoint, Excel, EPUB and Outlook files to markdown, clip web pages verbatim, convert HTML, localise images |
| `kb-export` | Marp slide decks, or the whole wiki flattened to one file |
| `kb-video` | Stage a YouTube video's captions, audio and frames |
| `kb-mcp` | The wiki tools as a stdio MCP server, for the `kb-query` skills and the Claude desktop app: six that read, and `note`, which adds a note to a knowledge base |
| `kb-doctor` | Report which extras are installed, and what to run to add the rest; `--min-version` fails when okf-kb is older than a plugin needs; `kb-doctor bundles` lists the knowledge bases in scope; `kb-doctor paths` prints what the enclosing bundle calls its zones |

Every command finds its bundle by walking up from the working directory looking
for `okf.toml`, the way `git` finds `.git`. They run from anywhere inside a
knowledge base, not only from its root. The read-only commands can also reach a
knowledge base from outside it; see the next section.

## Using a knowledge base from another project

When you work in a code project, the agent there cannot see your wiki unless
something tells it where the wiki is. Two files do that. The user config holds
the paths on this machine:

```toml
# ~/.config/okf-kb/config.toml   (honours XDG_CONFIG_HOME)
default = "work"

[bundles]
research    = "~/kb"
work        = "~/multiplai/kb"
bergfreunde = "~/clients/bergfreunde/kb"
```

A project names the knowledge bases it consumes in a committed
`.okf-kb.toml`, so the choice travels with the repository while the paths stay
per machine:

```toml
# .okf-kb.toml, at the project root
bundles = ["work", "bergfreunde"]
default = "bergfreunde"            # optional; without it, every listed bundle is in scope

[paths]                            # optional, for a checkout with no user config
bergfreunde = "../bergfreunde-kb"  # relative to this file; ~ expands
```

An entry in the project's `[paths]` shadows the user config entry of the same
name. The file is deliberately not called `okf.toml`, because that name tells
every writing tool the directory *is* a knowledge base.

The read-only commands resolve their scope in this order, stopping at the first
that yields anything:

1. `--kb`, repeatable, taking a bundle name, a path, or `all`;
2. an enclosing `okf.toml`, when you are standing inside a bundle;
3. the `OKF_KB_ROOT` environment variable;
4. an enclosing `.okf-kb.toml`: its `default`, or every bundle it lists;
5. the user config's `default`.

Check what is in scope with `kb-doctor bundles`. A name that points at a
directory holding no `okf.toml` is an error naming the file that declared it,
never a silently empty result.

Only reading goes through this. `kb-mcp`'s `note` takes names from the user
config alone and adds one file, as described below. `kb-index`, `kb-health`, `kb-provenance` and
the ingest tools still find their bundle by walking up, so nothing can compile
or reindex a knowledge base you are not standing in.

The `kb-query` plugin's `wiki` skill drives all of this. It calls the tools of
the `okf-kb` MCP server (`kb-mcp`), which the plugin starts for you, and those
tools run under the skill's own permissions, so the only grant a consuming
project needs is the skill itself. Without it, Claude Code asks once per session, and a
headless `claude -p` run is refused outright:

In the consuming project's `.claude/settings.json`:

```json
{
    "permissions": {
        "allow": ["Skill(kb-query:wiki)"]
    }
}
```

## Exporting notes

`/kb-query:export-note` saves findings and decisions from a session in any
project, one file per fact, after you pick them from a list. Claude may start it
itself. It calls the server's `note` tool, which adds the file to `<raw>/notes/`
of the bundle you pick and leaves it uncommitted. The next `/kb:compile` lists
it, asks and commits it.

A knowledge base takes notes only if its `okf.toml` says so and your user config
lists it under `[bundles]`. A project's `.okf-kb.toml` cannot redirect a note.
The model chooses among those bundles by their `purpose`:

```toml
[bundle]
accepts_notes = true
purpose = "Employer and client work: decisions, incidents and project notes."
```

A project can fix the choice with a line `Wiki export: <bundle name>` in its
`CLAUDE.md` or `CLAUDE.local.md`.

## okf.toml

One file at the bundle root marks a directory as a knowledge base and describes
it: the title, the spec versions, the directory names, and the section taxonomy
the generated indexes use. Every key has a default matching the canonical
layout, so a conventional bundle needs almost nothing in it — but a folder that
calls its zones `notes/` and `articles/` keeps calling them that.

Adding a wiki section is an edit to this file, not a code change. See
[`okf.toml.example`](okf.toml.example), which documents every key.

## What's in this repo

Two halves of one product, versioned and released together:

- **`src/okf_kb/`** — the Python package behind the `kb-*` commands.
- **`plugins/`** — a Claude Code marketplace of five plugins, whose skills
  drive those commands.

This repo is *not itself* a knowledge base — there is no `wiki/` or `raw/`
here, only the tooling that creates them.

## Development

```bash
uv sync                  # core + [ingest] + dev
uv run tests
uvx ruff check . --fix && uvx ruff format .
uvx ty check
pre-commit run --all-files
```

`uv.lock` is not committed: both install paths resolve fresh, so a committed
lock would only ever describe one machine.

[`CLAUDE.md`](CLAUDE.md) documents the conventions that are not visible from
the code — how optional dependencies must be imported and reported, why
`core/config.py` and `core/frontmatter.py` are the only places that touch paths and
frontmatter, and which of the two files named `CLAUDE.md` you are editing.

## Licence

MIT, as declared by each plugin manifest.
