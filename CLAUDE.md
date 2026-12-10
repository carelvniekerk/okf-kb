# CLAUDE.md — okf-kb

Instructions for working **on** okf-kb.

> **This repo is not a knowledge base.** It is the tooling that builds and
> maintains them. There is no `wiki/`, no `raw/`, and no `okf.toml` here — only
> `okf.toml.example`. If you are looking for a bundle to compile, you are in
> the wrong directory.

## What this is

Two halves of one product, shipped from one repo:

| Half | Lives in | Installed by |
| --- | --- | --- |
| The `kb-*` commands | `src/okf_kb/` | `uv tool install "okf-kb[…] @ git+…"` |
| The skills that drive them | `plugins/` | `claude plugin install kb@okf-kb` |

They are versioned together and released together because they are a matched
pair: a skill that calls a flag the package does not have is broken, and so is
a package whose new subcommand no skill ever invokes. **A change to one is
usually a change to both** — when you add a command or a flag, find the skill
that should use it before calling the work done.

The domain is the [Open Knowledge Format][okf] v0.3, as `SPEC.md` stood at commit `527e81a`. A knowledge base is two
zones: `raw/`, source material that a person curates or picks and whose bodies
are never rewritten,
and `wiki/`, an OKF bundle the agent owns entirely. Compilation integrates the
first into the second with provenance tracked per source.

[okf]: https://github.com/open-knowledge-format/open-knowledge-format

## Layout

```text
src/okf_kb/            # the Python package, grouped by what a module does to a bundle
├── core/              # what every other package builds on
│   ├── config.py      #   bundle discovery + okf.toml. Everything goes through here
│   ├── frontmatter.py #   the ONLY place YAML frontmatter is read or written
│   ├── article.py     #   the Article model, the bundle version and the index file names
│   ├── links.py       #   the ONLY markdown link scanner
│   └── extras.py      #   optional-dependency handling. See "Extras" below
├── query/             # answers questions without writing into a bundle
│   ├── graph.py       #   kb-graph: the link graph, backlinks, traversal
│   ├── search.py      #   kb-search
│   ├── read.py        #   kb-read: print one article from any bundle in scope
│   ├── stats.py       #   kb-stats
│   └── doctor.py      #   kb-doctor, and kb-doctor bundles
├── maintain/          # builds, checks and changes a bundle
│   ├── okf.py         #   OKF v0.3 schema construction, actor ids, frontmatter line edits
│   ├── logbook.py     #   kb-log add, and the conversion of the old log form
│   ├── gitmeta.py     #   git archaeology, for provenance backfill (used by okf.py)
│   ├── index_gen.py   #   kb-index
│   ├── provenance.py  #   kb-provenance
│   ├── export.py      #   kb-export
│   ├── conformance.py #   the OKF v0.3 rules, on text
│   ├── health.py      #   kb-health
│   └── upgrade.py     #   kb-upgrade: move a bundle from OKF 0.2 to 0.3, all or nothing
├── sources/           # brings outside material into the raw zone
│   ├── ingest.py      #   kb-ingest        [ingest] extra
│   └── video/         #   kb-video         [video] extra
│       ├── cli.py         #   argparse entry point
│       ├── pipeline.py    #   per-command handlers
│       ├── youtube.py     #   yt-dlp wrappers
│       └── transcribe.py  #   captions, and MLX Whisper fallback
└── server/            # kb-mcp
    ├── mcp_server.py  #   search, graph, read and note as MCP tools
    └── rawnote.py     #   adds one session note to a bundle's <raw>/notes/

plugins/               # the Claude Code marketplace — one directory per plugin
├── kb/                # init, adopt, compile, health, verify
│   ├── agents/        # source-reviewer: read-only article-against-sources check for verify
│   ├── hooks/         # guard-human-signoff: asks before any new human: sign-off
│   ├── references/    # house-style.md, tooling.md: read via ${CLAUDE_PLUGIN_ROOT}
│   └── skills/init/templates/   # what /kb:init scaffolds INTO a bundle
├── kb-query/          # wiki (reads), export-note (adds notes), via kb-mcp
│   └── evals/         # claude plugin eval suite: trigger and near-miss cases
├── kb-ingest/         # ingest, transcribe            needs [ingest]
├── kb-video/          # video                         needs [video] + ffmpeg
└── kb-capture/        # capture, meeting, update-brief

.claude-plugin/marketplace.json   # lists the five plugins
okf.toml.example                  # every key, documented, with its default
tests/                            # pytest, one file per module, plus
                                  # test_skills.py for the skills' contracts
```

### Two files named CLAUDE.md

`plugins/kb/skills/init/templates/CLAUDE.md` is **not** this file. It is a
template with `{{PLACEHOLDER}}` slots that `/kb:init` copies into a *user's*
knowledge base to tell an agent how to work in **that** bundle. This file
governs work on the tooling.

Editing the wrong one is the easiest mistake to make in this repo. Check which
path you are in before you write.

## Commands

```bash
uv sync                      # core + dev, which carries [ingest] and [video]
uv run tests                 # pytest, via the `tests` script in pyproject
uvx ruff check . --fix
uvx ruff format .
uvx ty check
uv run lint-imports        # the module boundaries in [tool.importlinter]
pre-commit run --all-files
```

`uv.lock` is gitignored on purpose. Both install paths — `uv tool install` from
git, and a consumer's `uv sync` — resolve fresh, so a committed lock would only
ever describe one machine. The `uv-lock` pre-commit hook still runs; it fails
the commit when `pyproject.toml` stops resolving, which for a package other
repos install from git is the failure worth catching early.

### Skill evals

`plugins/kb-query/evals/` holds the `wiki` skill's `claude plugin eval` suite:
cases tagged `trigger`, `near-miss` and `ambiguous`. Every run is a billed
model call, about cases × runs × 2 arms plus the judge, so agree a ceiling
first. Run it on Opus and again on Haiku, because Haiku shows whether the
description and body are sufficient:

```bash
claude plugin eval plugins/kb-query --no-publish --max-cost-usd 5 --runs 1 --tag trigger --tag near-miss
claude plugin eval plugins/kb-query --no-publish --max-cost-usd 10 --model haiku
```

The eval workspace starts no `kb-mcp` server, so these cases measure
triggering and whether Claude admits it cannot reach the notes, not retrieval.
The `kb` plugin has no suite: the eval sandbox cannot read `~/.local/bin`, so
no `kb-*` tool runs inside it. Test those skills against a bundle in
`scratch/` instead.

## Extras

Heavy, platform-sensitive dependencies are opt-in:

| Extra | Brings | Needed by |
| --- | --- | --- |
| — | core only | `kb`, `kb-capture` |
| `[ingest]` | `pymupdf`, `requests`, `beautifulsoup4`, `markdownify`, `markitdown` (with its `docx`, `pptx`, `xlsx`, `xls` and `outlook` sub-extras) | `kb-ingest` |
| `[video]` | `yt-dlp`, `mlx-whisper`, `python-slugify` — **and `ffmpeg`** | `kb-video` |
| `[all]` | both | |

The `dev` group pulls both, so a source checkout runs every `kb-*` command
without a second install step. `[ingest]` has to be there because its tests do
real fetching and rewriting and would silently skip otherwise; `[video]` is
there despite the torch download, because the alternative is `kb-video` failing
the first time a contributor reaches for it. Note that `[video]` still needs
`ffmpeg` from Homebrew, which no `uv sync` will install for you.

### The rules

**1. Import optional dependencies lazily, inside the function that uses them,
wrapped in the guard.** Never at module scope — a core-only install must import
and run every module, and fail only at the subcommand whose extra is missing.

```python
def _pdf_to_markdown(...) -> tuple[str, int]:
    with extras.required("ingest"):
        import fitz  # noqa: PLC0415
```

The guard turns `ModuleNotFoundError: No module named 'fitz'` — which names
neither the extra nor the environment it is missing from — into a message
naming both, plus the command that fixes it. A bare lazy import is a bug even
though it "works".

markitdown needs one more step. When a sub-extra's library is missing it raises
its own `MissingDependencyException` at convert time, which is not an
`ImportError`, so the guard would not translate it. `ingest.MARKITDOWN_MODULES`
maps each suffix to the modules that back it, and `_markitdown_to_markdown`
imports them inside the guard before it calls markitdown. A new suffix goes into
that dict and into `extras.EXTRA_MODULES`, and a test asserts the two agree.

**2. Never hand-write an install command.** Always route through
`extras.install_command()`, or relay what an error already printed.

Two things make a hand-written command wrong. First, `uv tool install --force`
**replaces** the tool environment, so telling someone with `[ingest]` to
reinstall with `[video]` silently uninstalls their PDF tooling —
`install_command()` unions the request with `extras.installed_extras()` so the
fix is always additive. Second, the right command depends on how the package
was installed: a uv tool, a source checkout (`uv sync --group all`), or a plain
venv. `install_command()` detects which.

The same rule binds the skills: **relay the error's command verbatim, never
compose one.** Never suggest `uv add mlx-whisper` or `pip install yt-dlp` —
those install into the current project, not into the environment `kb-video`
runs from.

**3. `--help` is not a probe.** Because the imports are lazy,
`kb-ingest extract-pdf --help` succeeds whether or not `[ingest]` exists. Use
`kb-doctor`, which probes for real:

```bash
kb-doctor                                    # what is installed
kb-doctor --require kb-video                 # exit non-zero if kb-video would fail
kb-doctor --json-output                      # machine-readable
```

`--require` accepts plugin names as well as extra names, because skills know
plugin names.

**4. Adding an extra means touching four places**: `pyproject.toml`,
`extras.EXTRA_MODULES` (import names, not distribution names — an import error
reports the former), `extras.EXTRA_BINARIES` if it needs one, and
`doctor.PLUGIN_EXTRAS` if a plugin depends on it. A test asserts the first two
agree; nothing enforces the rest.

## Divergences from the specification

The code follows OKF v0.3 and departs from it in one place.

| Divergence | Why |
| --- | --- |
| okf-kb reads `raw/` from `wiki/`, although §6 and §11.2 forbid a consumer to read outside the bundle root | `raw/` is a sibling of `wiki/` and holds the sources that an article is checked against. `kb-provenance`, `kb-health` and `kb-ingest` need to see them. |

## Package conventions

**The module layers are checked, not just stated.** `[tool.importlinter]` in
`pyproject.toml` fixes which modules may import which. The packages depend
downwards, `server` > `sources` > `maintain` > `query` > `core`, and each has its
own layers inside, where modules separated by `|` are independent siblings. A new
module goes into one of the five packages and into a layer there, or the lint
fails. A module that writes into a bundle goes into `maintain` or `sources`,
which `server` may not import, so `kb-mcp` writes through `server/rawnote.py`
only. Nothing outside `okf_kb.sources.video` imports it. Provenance
written by `kb-provenance migrate --write` comes from git history only, so a
source without a model trailer gets no `author` rather than a guessed one.

**`core/config.py` owns every path.** Tools find their bundle by walking up from the
working directory for `okf.toml`, the way `git` finds `.git` — that is what
lets a command run from anywhere inside a bundle rather than only from its
root. Paths from `config.load()` are absolute. **Never do relative-path
arithmetic downstream, and never hardcode `wiki/` or `raw/`**: a bundle that
calls its zones `notes/` and `articles/` keeps calling them that.

**`core/frontmatter.py` owns every read and write of YAML frontmatter.** Do not
hand-roll a regex. The regex parsers it replaced could not represent nested
structures, which OKF v0.3 requires.

**Only read-only commands accept `--kb`.** `kb-search`, `kb-graph`, `kb-read`
and `kb-doctor bundles` resolve their scope through `config.resolve_roots`,
which can reach a bundle the user is not standing in. Every command that writes
(`kb-index`, `kb-health`, `kb-provenance`, `kb-ingest`, `kb-video`,
`kb-export`) keeps walk-up discovery through `config.load()`, so nothing can
compile, reindex or report into a bundle from outside it. Do not add `--kb` to
a writing command. `kb-mcp` has one writing tool, `note`, and it is the one
exception: it adds one new file to the `<raw>/notes/` of a bundle that the user
config names and that sets `accepts_notes`. It takes a name, no path and no
`kb`. Do not add another writing tool, and do not let `note` change an existing
file, write into `<wiki>` or run git.

**`kb-mcp` wraps the CLI's functions, never its processes.** `note` is the
exception, with no command: it calls `rawnote.write_note`. Each reading tool calls
the payload function its command calls (`graph.neighbours_payload`,
`read.read_article`, `doctor.scope_report`), so the JSON an agent gets is the
same on both paths. A new read-only command that the `wiki` skill should use
needs a tool here, a line in the skill's `allowed-tools` under the
`mcp__plugin_kb-query_okf-kb__` prefix Claude Code derives, and a mention in
the skill body; `tests/test_mcp_server.py` fails until all three agree.

**Only `config` reads the pointer files**, in `resolve_roots` for scope and in
`user_bundle` and `takes_notes` for the note writer. The user config
(`$XDG_CONFIG_HOME/okf-kb/config.toml`) and a project's `.okf-kb.toml` are read
there, through the helpers it calls, and nowhere else. `load()` and
`find_root()` must never consult them. The
project file is not called `okf.toml` for the same reason: that name marks a
directory as a knowledge base to every writing tool.

**`core/links.py` owns every markdown link parse.** `targets()` keeps any internal
target, which the broken-link check needs; `internal_targets()` keeps only
`.md` targets, which link counts and the graph need. The image and
`## Sources` checks in `maintain/health.py` keep their own narrower patterns; anything
new that follows links between articles goes through `links.py`.

**Configuration is a config change, not a code change.** Adding a wiki section
is an edit to `okf.toml`. If you find yourself adding a section name to a
Python file, you are solving it in the wrong layer.

**`kb-ingest convert` owns the conversion record.** A converted `.md` carries
`converted_from`, `converted_sha256`, `converter` and `converted`, and
`list-unconverted` and `convert` compare the hash to decide what is stale.
Both go through `frontmatter`, and `convert` builds the rest of the raw
identity keys with `okf.migrate_raw` instead of writing them itself. It keeps
every key already on the file, so `compile: false` survives a reconversion.
Frontmatter that cannot be read is the one exception: `--force` discards it with
a warning, because `list-unconverted` files that markdown under `legacy` and
points at `--force`. Images from the markitdown formats are saved as
`image-<namespace>-NNN.<ext>` in `<raw>/images/<stem>/`, where the namespace is
a short hash of the original's bundle-relative path, so two originals with one
stem keep their own images and a reconversion removes only its own. PDF figures
keep the `page-NNN-N` names of `extract-pdf` and can still collide.
Markitdown runs with plugins off and no `llm_client` or Document Intelligence
endpoint, so nothing leaves the machine. Do not add one.

**CLI style:** typer for everything except `kb-video`, which predates the rest
and uses argparse. Boolean flags carry `# noqa: FBT002` — see `query/search.py`. A
typer app that can raise `MissingExtraError` needs a `main()` wrapper that
catches it, or typer prints a traceback over the useful message; that is why
`kb-ingest`'s entry point is `okf_kb.sources.ingest:main`, not `:app`.

## Skill conventions

**Never hardcode `raw/` or `wiki/` in a skill.** A skill that writes into a
bundle runs `kb-doctor paths` first and writes `<raw>`, `<wiki>` and `<log>`
thereafter, because `/kb:adopt` keeps a folder's own zone names. The same
reasoning as the package rule above; `tests/test_skills.py` enforces it. The
rule covers `description` and `argument-hint` too, which that test does not
scan, so write "the raw zone" there.

**Bundled files go through the path variables.** `${CLAUDE_SKILL_DIR}` for a
skill's own `references/` and `templates/`, `${CLAUDE_PLUGIN_ROOT}` for a
plugin's shared `references/`. A bare relative path resolves against the
user's working directory, and `../` out of the plugin is not copied into the
install cache. Each plugin that writes prose ships its own identical
`references/house-style.md`; a test keeps the copies in step.

**Keep a skill under the compaction budget.** After auto-compaction only the
first 5,000 tokens of a skill come back, so a `SKILL.md` holds the workflow and
the rules most often broken, and per-variant detail moves to `references/`
(see `capture`). Files over 100 lines open with a `## Contents` list.

**Grant narrowly and stage narrowly.** `allowed-tools` names the git
subcommands a skill uses, never `Bash(git *)`, which pre-approves `push` and
`reset --hard`. Commits stage the files the skill wrote, never `git add -A`,
because a live meeting note stays uncommitted by design. Every skill except
`/kb-query:wiki` and `/kb-query:export-note` sets
`disable-model-invocation: true`, since each writes files or commits.
`export-note` writes only through `note`, after the user's pick, and leaves
`note` ungranted.

**A rule that must hold every time goes in a hook or in code, not only in a
skill.** The `kb` plugin's `hooks/guard-human-signoff.py` returns `ask` on any
Edit or Write that adds a `human:` actor under `verified`, so a sign-off reaches
the permission prompt even in auto mode. It is stdlib-only, runs through
`uv run --script`, and asks on input it cannot read. A missing `uv` or the
timeout is a non-blocking error in Claude Code, so the edit goes through then.
It guards Edit and Write only, so a sign-off written through Bash is not seen.
`tests/test_hooks.py` feeds it real events.

**Agents live in the plugin that delegates to them**, under `agents/`, and a
skill names one by its scoped name (`kb:source-reviewer`). A plugin agent
ignores `hooks`, `mcpServers` and `permissionMode`, so its `tools` list is the
only enforcement of read-only. Nothing in `tests/test_skills.py` covers agents
yet, so test one by running its skill against a bundle in `scratch/`.

**A plugin's MCP tools carry the plugin's prefix**:
`mcp__plugin_<plugin>_<server>__<tool>`, as `kb-query`'s do. The test fails on
a grant that names a server the plugin does not ship.

**Address every skill by the plugin that ships it** — `/kb-capture:capture`,
not `/kb:capture`; `/kb-video:video`, not `/video`. This applies in skill
bodies, in the scaffolded templates, and in Python docstrings and help text.

**A skill must degrade, not crash, when an optional plugin is absent.** The
`init` templates use `{{PLACEHOLDER}}` blocks that expand to *nothing* for a
plugin the user does not have — never to a row pointing at a skill they cannot
run. Placeholders inside a JSON array or object (`{{CAPTURE_TASKS}}`,
`{{FOAM_TASK}}`, `{{EXTRA_PLUGINS}}`) expand to a **leading comma then the
entries**, so the empty case leaves valid JSON. Check the result parses.

**Keep the enabled plugins and the installed extras describing one set.**
`/kb:init` picks its install command from which plugins are enabled, and writes
those same plugins into the bundle's `.claude/settings.json`. A plugin enabled
without its extra is a skill that fails the first time it is reached for; an
extra installed for a plugin nobody enabled is dead weight.

**Never claim a health check that did not run.** `kb-index` emits an `unknown`
badge by default and only writes `✓ passing` when passed `--health-passing`,
which requires an actual exit-0 `kb-health` run in the same session.
`--stamp-compiled` belongs to `/kb:compile` alone.

## Testing

`tests/` holds one file per module. Tests carry a module docstring saying what
the file is really pinning down, and a `# ruff: noqa:` line for the test-only
rules — copy the header from `tests/test_config.py`.

Test the contract, not the implementation. `test_extras.py` asserts on message
*content* because the message is the feature: the sharpest test in the file is
that a fix suggested to a user who has `[ingest]` still contains `[ingest]`.

## Lint configuration

Ruff runs `select = ["ALL"]` from `~/.config/ruff/ruff.toml`, so expect to
justify a `noqa` rather than sprinkle them.

## Manual testing

`scratch/` is gitignored for exactly this: scaffold a throwaway bundle there
and run the skills against it end to end. Several real bugs in `/kb:adopt`
(commit `fa775c6`) were only found that way — the skills are prose, so nothing
type-checks them, and reading one is not the same as running it.
