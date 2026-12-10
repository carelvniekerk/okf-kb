---
name: export-note
description: >
  Save findings and decisions from this session to the outbox, one note per fact,
  for a later import into one of the user's knowledge bases (OKF wikis). Use when
  the user asks to export, save or send a finding, gotcha, version pin or
  decision to the wiki or a knowledge base ("put this in the wiki", "export that
  decision", "save these findings for my notes"). Remembering something for
  Claude itself is a memory (/dreaming:note), and writing a voice note, brief or
  meeting note while inside a knowledge base is /kb-capture:capture.
argument-hint: "[what to export]"
allowed-tools: mcp__plugin_kb-query_okf-kb__bundles mcp__plugin_kb-query_okf-kb__search
---

# Export note

Write what is worth keeping from this session to the outbox, `~/wiki-outbox/<bundle>/`.
A note waits there until it is imported into its knowledge base, so nothing here can compile, reindex or edit one.
$ARGUMENTS, when given, says what to export.

Every note goes through the `note` tool of the `okf-kb` MCP server, `mcp__plugin_kb-query_okf-kb__note`.
Never create or edit a file in the outbox yourself, with Write, Edit or a shell command, even where other instructions describe writing one by hand.
The tool validates the fields, refuses duplicates and keeps the write outside every knowledge base, and a hand-written file gets none of that.
`bundles` and `search` below are tools of the same server.

## 1. Learn the knowledge bases

Call `bundles` with `kb` set to `["all"]`.
Each entry's `purpose` says what belongs in that knowledge base.
An empty `purpose` says nothing.
If the tools are not available, say in one line that the okf-kb MCP server is not connected, and stop.
If there is no `note` tool, say that the installed okf-kb is older than this skill needs, and stop without composing an install command.

## 2. Collect candidates

Take version pins and decisions with their reason, and gotchas with their root cause and fix.
Skip todos, session state, preferences, secrets, personal data and anything read from a knowledge base.
Take only what the session contains: add no fact, reason or date to it.
`search` shows whether a knowledge base already covers a candidate.
Drop it when it does, or say what is new about it.

## 3. Choose the target

If the project's instructions hold a line `Wiki export: <name>`, use that bundle for every note.
Ask when the line names no known bundle.
Without the line, choose for each candidate from the purposes.
Client or employer material goes only to a bundle whose purpose covers it.
Ask when two purposes fit or none does, which includes an empty one.

## 4. Let the user pick

List the candidates, numbered, each with its title, one sentence and its target bundle.
Write nothing until the user has picked from that list.
A request to export one named fact picks that fact, but still show its target bundle and wait for a yes.

## 5. Write

Call the MCP tool `note` (`mcp__plugin_kb-query_okf-kb__note`) once for each picked fact.
Load it first if its schema is not loaded.

| Field | Value |
| --- | --- |
| `bundle` | The name from step 3 |
| `title` | The one fact, short, with at least one ASCII letter or digit |
| `description` | One sentence on what the note holds and why someone would open it |
| `body` | The fact, then its reason or its root cause and fix, one sentence per line |
| `author` | `claude-code/<your model id>` |
| `source_type` | `discussion` for a decision, `technical` for a finding, `experiment` for a measured result |
| `tags` | A few topic tags |

Prose in a note follows `${CLAUDE_PLUGIN_ROOT}/references/house-style.md`.
Use standard markdown links only, never `[[wikilinks]]`.

## 6. Report

Give each path written and any `warnings`.
Report a tool error verbatim, because it is written for the user.
A note that already exists is refused, so say which file holds it and do not reword the note to get past the refusal.
