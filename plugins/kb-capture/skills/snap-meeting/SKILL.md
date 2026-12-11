---
name: snap-meeting
description: >
  Build a meeting note from photos of a meeting (whiteboards, slides, handwritten
  notebook pages), then interview the user for what the photos leave out and take
  a typed or dictated brain dump. Looks the meeting up on the Google and Microsoft
  365 calendars for its title and attendees, and hands back one zip holding a
  meeting-log markdown file and the images worth keeping, ready to ingest into a
  knowledge base later. Works without a knowledge base, a shell on the user's
  computer or any kb tool, so it runs from the Claude mobile app. Use when the user
  sends photos of a meeting, whiteboard or handwritten notes and wants a meeting
  note, or says "snap meeting", "photo meeting", "meeting from photos" or "I took pictures of the
  whiteboard".
allowed-tools: Read Write Bash(zip *) Bash(ls *) mcp__claude_ai_Google_Calendar__list_events mcp__claude_ai_Microsoft_365__outlook_calendar_search
---

# Snap meeting

Turn photos of a meeting into one meeting note that a knowledge base can ingest later.
You have no access to the knowledge base, so write nothing into one, commit nothing and run no `kb-*` command.
The deliverable is a single zip.
Free text after the skill name may give the client or topic and when the meeting was, such as `client X, just now`.

## Contents

- Ground rules
- 1. Sort the photos
- 2. Transcribe and read back
- 3. Find the calendar event
- 4. Interview
- 5. Write the note
- 6. Hand it over

## Ground rules

- Never fabricate.
  Add no fact, name, owner, deadline or decision that the photos, the calendar event or the user's answers do not contain.
  A section with no material is omitted or left empty, never padded.
- Transcribe verbatim.
  Mark a reading you are unsure of as `[?word]` and a word you cannot read as `[illegible]`.
  Never smooth a doubtful reading into a plausible one.
- Keep three voices apart: what a photo shows, what the calendar says and what the user said.
  Label each where it appears.
- Prose you compose (the description, the takeaways, the decisions, the narrative) follows the house style of the other kb-capture skills:
  - British English, plain sentences, active voice, and the passive only where the agent is irrelevant or unknown.
  - No em or en dashes as sentence punctuation. Use commas, full stops, colons or brackets, and hyphens for numeric ranges. In YAML frontmatter, reword rather than put a colon where a dash was, because an unquoted `: ` does not parse.
  - One sentence per line, sentence case for any heading you add, and the template's own headings exactly as written, emoji included.
  - No antithesis framing ("not just X, but Y"), no colon-then-reveal, no rule-of-three padding, no sentence fragments for emphasis and no filler hedges ("it's worth noting", "that said", "at its core").
  - None of: delve, leverage, harness, unlock, seamless, holistic, pivotal, crucial, underscore, foster, showcase, testament to, landscape, journey, empower, realm, tapestry, deep dive, game-changer, elevate, boasts.
  - One name per thing within the note, and no vague authority such as "studies show".
  - Quotations and everything under `## Raw Input` stay exactly as the source has them.
- Do not trust the sandbox clock for the meeting's date or time, because it is often UTC.
  Take them from the calendar event, otherwise ask.

## 1. Sort the photos

Collect every image in the conversation, in the order sent.
If there are none, ask the user to attach them and wait.
Read each photo, then give it a kind:

| Kind | Examples | Image goes in the zip |
| --- | --- | --- |
| `whiteboard` | whiteboard, flipchart, wall of sticky notes, diagram | yes |
| `slide` | projected slide, shared screen, printed handout, poster | yes |
| `handwritten` | notebook or paper pages written by the user or others | **no**, transcription only |
| `other` | anything else | ask |

A photo that mixes kinds is a whiteboard when most of it is a board, and handwritten when most of it is a page.
If a photo shows people's faces, name badges or a screen with private data, say so in one line and ask whether to keep the image.
The user's rule is that handwritten pages stay out, so do not include such an image even if asked in passing, unless the user states it for this photo.

Number the kept photos per kind in order: `whiteboard-01`, `slide-01`.
Keep each file's original bytes and extension.
If a kept photo is HEIC and a tool can convert it to JPEG, convert it, otherwise keep it and say that a markdown viewer will not show it.

## 2. Transcribe and read back

For each photo write out everything legible, in reading order.
For a diagram, give the boxes, labels and arrows as an indented list or a small mermaid block, and say it is your reading of the layout.
For handwriting, keep the writer's own abbreviations, and keep strikethroughs as `~~text~~`.

Then send one readback, not a full dump:

- one line per photo with its kind and what it covers;
- a numbered list of every uncertain reading, as `Photo 2, line 4: I read "Q3 pilot" as "Q3 pilot [?]", correct?`.

Ask the user to correct these in one message, then apply the corrections.

## 3. Find the calendar event

Do this without being asked, in the same turn as the readback.
Query the Google Calendar and Microsoft 365 connectors in parallel for the window, using each one's default calendar.
The window is the last three hours and anything still running for "just now" or no time given, and the whole day for "yesterday", a weekday or a date.
Keep the events whose title, organiser or attendees contain the client or topic words, and with no words keep them all.
One match is adopted without asking.
Several are listed as `HH:MM: <title> (<n> attendees)` for the user to pick from.
None, or a connector that fails or is not signed in, gets one line and a fallback: ask for the title, the attendees (or `skip`) and the day and time.
Take from the event the subject, start time, invitee names, organiser and location.
An invitation lists who was asked, not who came, so confirm the attendees with the user in the interview.

## 4. Interview

Ask up to five questions, one per message, and wait for each answer.
Choose them from the gaps you found, in this order of value, and skip any the photos or the event already answer:

1. who attended, if the calendar gave no list or the photos name people it does not;
2. for each action item on the photos with no owner or date, who owns it and by when;
3. which items on the photos were decisions and which were only ideas;
4. what was said in the meeting that never reached a board or page;
5. what is still open, and what the user needs to follow up.

Take each answer as given.
Do not argue with it, and do not turn a guess into a fact.

Then close with exactly this:

> Anything else from your head about this meeting? Type it or dictate it, in any order. Say **"done"** when finished.

Treat the next substantive message as the brain dump.
Record how it arrived as `typed` or `dictated` if the user says so, and `typed` otherwise.
If the user answers `done` or `skip` straight away, move on.

## 5. Write the note

Pick a slug of at most five kebab-case words from the title.
The stem is `YYYY-MM-DD-<slug>` with the meeting's date.
Write `meetings/<stem>.md`, with images beside it as `images/<stem>/<name>.<ext>`.
Image links in the note are relative to that file, so `../images/<stem>/whiteboard-01.jpg`.
That layout unzips straight into a knowledge base's source folders.

```markdown
---
type: meeting-log
title: <Title> (YYYY-MM-DD)
description: <one sentence on what was decided or discussed>
date_added: YYYY-MM-DD
date_updated: YYYY-MM-DD
source_type: meeting
tags: [meeting, <one to three topic tags>]
meeting_date: YYYY-MM-DD HH:MM
attendees: [<confirmed names>]
---

# <Title> (YYYY-MM-DD)

<One paragraph on what the meeting was about and why it happened.>

![Type](https://img.shields.io/badge/type-meeting--log-blue) ![Added](https://img.shields.io/badge/added-YYYY--MM--DD-lightgrey)

## 👥 Attendees

- <Name>: <role, if given>

## 🎯 Key Takeaways

<up to five bullets>

## 📌 Decisions

- <decision>: <rationale, if given>

## ✅ Action Items

- [ ] <action> · **<owner>** · <deadline, if given>

## 💬 Discussion

<cleaned narrative, H3 headings per topic, with the kept images embedded where they belong>

## 🔮 Open Questions

## Related Articles

<!-- filled in at compile time -->

## Raw Input

### Photo 1, whiteboard (`../images/<stem>/whiteboard-01.jpg`)

![Whiteboard 1](../images/<stem>/whiteboard-01.jpg)

<verbatim transcription, with [?word] and [illegible] marks>

### Photo 2, handwritten (image not kept)

<verbatim transcription>

### Interview answers

<each question and the user's answer, as given>

### Brain dump (typed | dictated)

<the user's text, lightly cleaned of dictation artefacts>

## Sources

- <n> photos taken on YYYY-MM-DD: <k> kept as images, <h> handwritten pages kept as transcription only.
- Calendar event from <calendar name>, YYYY-MM-DD HH:MM.
- Interview and brain dump captured on YYYY-MM-DD.
```

Rules for the template:

- Leave out `author`, because the human id belongs to the knowledge base, and say so in the final message.
- Do not add `<!-- source: ... -->` markers, because compile adds them.
- Omit the calendar line in `## Sources` when no event matched, and omit a decision, action or takeaway section's bullets rather than invent them.
- Everything under `## Raw Input` stays verbatim apart from the dictation clean-up.
- Takeaways, decisions, actions and the narrative come only from the photos, the event and the user's answers, and a photo's idea is not a decision until the user says so.

## 6. Hand it over

Zip the note and the kept images with their folders, as `<stem>-intake.zip`, using `zip -r` from the folder that holds `meetings/` and `images/`.
Save it in the outputs location this environment provides, and offer it as the download.
If you cannot make a zip, give the note and each kept image as separate files.
If you cannot make files at all, print the note in one code block and list the images to forward by hand.

Finish with a short message of at most six lines:

- the file names;
- how many photos were kept and how many were handwritten and left out;
- the readings that stayed uncertain;
- what to do on the Mac: unzip into the knowledge base's source folders, add `author: human:<id>`, then ingest and compile.

Do not offer to commit or compile, because you cannot reach a knowledge base.
