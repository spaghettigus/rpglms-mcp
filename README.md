# rpglms-mcp

[![ci](https://github.com/spaghettigus/rpglms-mcp/actions/workflows/ci.yml/badge.svg)](https://github.com/spaghettigus/rpglms-mcp/actions/workflows/ci.yml)

Teachers can plan a course with their own AI assistant, then import it into [RPGLMS](https://rpglms.com), my learning
platform. The import is strict, and one bad line stops it. This MCP server lets the assistant check its draft with
RPGLMS and fix it before the teacher gets it.

I tested it with ten made-up requests on four AI models. With only the prompt teachers can already paste, 33 of 40
drafts would import. With this server, all 40 would.

Dillon Augustus Simmons, Ed.D.

<picture>
  <source media="(max-width: 700px)" srcset="docs/diagrams/draft-narrow.svg">
  <img src="docs/diagrams/draft-wide.svg" width="100%" alt="How a draft gets into RPGLMS. 1. Ask: A teacher asks their own AI assistant for a course map or a unit. 2. Write: The assistant gets the format and its limits from RPGLMS, then writes the draft. 3. Check: RPGLMS runs its own import check and sends back each problem, its line, and a fix. 4. Import: The teacher reads the draft, pastes it into RPGLMS, and imports it. If the check finds a problem: The assistant fixes it and checks again, before the teacher gets the draft.">
</picture>

## Did it need a server?

For most drafts, no. RPGLMS already gives teachers a prompt to paste into any assistant. At first, only 4 of 12 drafts
written with it passed the import check, and the prompt's own example was wrong. With better wording, 22 of 24 passed,
and 9 of 12 on requests I hadn't tuned the wording for. That was a small trial, and its drafts aren't in this repo.

Then I sent the same ten requests to four models, with only the prompt and with this server:

| Drafts that would import | Claude Sonnet 5.5 | Claude Opus 5.5 | Gemini Helium | Gemini Neon | All |
|---|--:|--:|--:|--:|--:|
| Only the prompt | 8 | 9 | 7 | 9 | 33 of 40 |
| With the server, first draft | 6 | 10 | 10 | 8 | 34 of 40 |
| With the server, draft handed over | 10 | 10 | 10 | 10 | 40 of 40 |

The server sends the same rules as the prompt, so the first drafts came out about the same. The check did the rest.

Most of what goes wrong is one rule. An objective has to start with a verb from a list, and assistants pick one that
isn't on it, like "Express" or "Predict", with the list right in front of them. That was the only problem in 18 of the
27 drafts that failed, with or without the server.

The check also helped with something the import allows. If the right answer is usually the longest choice, a student can
guess it. That was true in 15 of the 20 units written from the prompt, and 3 of the 20 that came through the server.

So a bad draft can be caught in three places:

| | Strengths | Weaknesses |
|---|---|---|
| Better wording in the prompt | Works in any assistant, with nothing to set up | Some drafts still fail |
| This server | The assistant fixes the draft before the teacher gets it | The assistant can skip it, and many teachers can't add a server |
| RPGLMS's own import | Can't be skipped, and it offers a one-tap fix for the verb | The teacher does the fixing |

The wording did more than the server does, and I'd start there again. The server is for the drafts that still fail.

## Do assistants use it?

An assistant decides for itself when to use a tool, and a check it never runs is no help. So I didn't ask for it, and I
counted. Over seven rounds of testing, the assistants ran it in 139 of 140 sessions.

It's a small test, and I ran it before teachers could sign in. Every request named RPGLMS, this was the only server
connected, and all four models ran in the same command-line program, where they're used to having tools. A chat app may
reach for them less. No teacher took part, and it says nothing about whether the lessons were any good.

[How I ran it, each round, and what I changed along the way](study/README.md)

## Try it

You need [mise](https://mise.jdx.dev). There's no account and no key, because the demo talks to a small stand-in for
RPGLMS.

```sh
mise install
just demo
```

That plays one scripted conversation. The assistant gets the format, then checks a draft with a mistake on line 3:

```
Obj: Simplify expressions with like terms.

> check_draft course_map
line 3: The objective on line 3 needs a listed verb first. Use a listed verb that fits, such as "Solve".
ready: False
next: Fix every error, then check the whole draft again.
```

It fixes the line and checks again, and the draft passes.

`just demo-signin` shows the part with an account. A made-up teacher signs in over real HTTP, the assistant checks a
unit for one of their courses, and then the teacher signs it out:

```
> check_draft unit_guide c-rivers
line 5: The course already has the term "Watershed". Remove it, or give it another name.

6. The teacher signs the assistant out, and the courses are shut at once.

> list_courses
Error executing tool list_courses: This connection to RPGLMS has ended. The teacher can connect it again.
```

To try it with a real assistant, leave `just demo-serve` running and connect to `http://127.0.0.1:8000/mcp`. In Claude
Code, that's:

```sh
claude mcp add --transport http rpglms http://127.0.0.1:8000/mcp
claude mcp login rpglms
```

Your browser opens the stand-in's sign-in page, where you can be either of two made-up teachers.

It isn't hosted yet, and RPGLMS's own half of the sign-in isn't live. When they are, it'll be by invitation.

## What's in it

| | | |
|---|---|---|
| Tool | `get_format` | The text format RPGLMS imports, for a whole course or for one unit |
| Tool | `list_courses` | The courses this teacher can edit, and how many units and terms each one has |
| Tool | `check_draft` | Whether a draft will import, on its own or into one of those courses. Each problem comes with its line and, when RPGLMS knows one, a fix |
| Prompts | `draft_course_map`, `draft_unit` | A ready-made request for each, for assistants that show them in a menu |

All three only read. Nothing is saved, and the server can't change a teacher's courses.

`check_draft` also looks for two things:

- **What the course already has.** RPGLMS keeps one definition for each term, so a draft that defines one again won't
  import. Give the check a course, and it names each repeat. It also says when a course map has more units than the
  course has room for.
- **Right answers that are the longest choice.** RPGLMS shuffles the choices, but that doesn't hide a long one. This is
  advice, and it never stops an import.

## How it's built

**It's a validation loop.** The assistant writes a draft, RPGLMS checks it, and the assistant fixes what came back.

**The rules stay in RPGLMS.** This server doesn't know what a valid draft looks like. It calls three private routes, and
the check runs the import's own code. [`spec/contract`](spec/contract) holds real answers from RPGLMS's code for made-up
drafts and courses, and both projects test against the same files. One gap is left. A unit guide goes into one unit of
the course, and the check doesn't know which. If that unit is full, the import refuses a draft that passed.

**RPGLMS signs people in, and this server only checks.** Teachers sign in on RPGLMS's own page, so their passwords never
come here. The assistant gets a token that lasts ten minutes, and this server checks it with RPGLMS's public key. To see
a course, it trades that token for one that lasts a minute and opens only the import routes. That's OAuth 2.1, set up
the way [MCP asks for it](https://modelcontextprotocol.io/specification/latest/basic/authorization), with a [token
exchange](https://www.rfc-editor.org/rfc/rfc8693) at the end.

**A draft with problems is a normal answer.** An error means the check didn't happen. If RPGLMS didn't answer, the
assistant is told to say so.

**This server keeps drafts out of its logs.** The log gets the kind, the length, whether it passed, and the number of
problems. The tests send a student's name through each kind of failure and look for it afterward. The assistant keeps
its own history, though, so leave students' names out of a draft.

**It's stateless.** Any copy can answer any request, and none of them keeps a draft. The limits below are counted in
memory, so each copy counts its own.

The server is Python, on the official [MCP SDK](https://github.com/modelcontextprotocol/python-sdk). The tests use its
in-memory client, so they go through the real protocol.

## Security

`just attack` runs [the attacks on the sign-in](spec/signin) against the stand-in. Most can aim at a live server too.
The rest need a key or a click that only the stand-in gives them, or a clock that jumps ahead by weeks.

| If someone tries to | What happens |
|---|---|
| Use it without signing in | They're turned away before the server reads what they sent. It checks tokens by itself, so a pile of fake ones barely reaches RPGLMS |
| Have a sign-in sent to themselves | It only goes to addresses on [a fixed list](spec/signin/clients.json), for Claude, Claude Code, ChatGPT and Visual Studio Code |
| Steal the code on its way back | It lasts a minute, works once, and needs a secret that only the assistant has. Using it twice ends the connection |
| Use a stolen token | It lasts ten minutes, works only here, and has no name or email in it |
| Stay in with a stolen refresh token | Each one is replaced when it's used. If an old one comes back after 30 seconds, the connection ends for everybody on it |
| Read somebody else's course | They see only the ones they can edit. Asking for any other gets the same answer as one that doesn't exist. This server's own key opens none |
| Change a course | They can't. Nothing it calls can write |
| Get a yes from somebody who can't see what they're clicking | The sign-in page won't load inside another page, and another site can't send the yes |
| Flood it | Each connection gets 5 requests at a time, and 30 of the 60 a minute that everybody shares |
| Send something huge | It's refused before RPGLMS sees it |
| Call it from a web page | It's refused, so another site can't use a visitor's browser to reach it |
| Find a draft in the logs | They hold counts and kinds of errors, and never what was sent or who sent it |
| Hide instructions in a draft or a course's name | The answer can quote them, but only to people who sent that draft or can edit that course |

Some things are still open:

- **A stolen refresh token used within 30 seconds of the real one keeps working,** until the assistant signs out or 90
  days pass. I kept those seconds because a reply that gets lost would otherwise sign the teacher out. RPGLMS's half
  will list what's connected, so a teacher can end it there too.
- **A program already on your computer can say it's Claude Code.** An assistant that runs there gets its code at a local
  address, and any program can listen on one. The page warns you when that's where your answer is going.
- **Signing out shuts the courses at once, but not the rest.** The last token can still get the format and check a draft
  until its ten minutes are up.
- **The limits count connections, not people.** Somebody who connects two assistants gets two shares, and could keep the
  others waiting.
- **Anyone can knock.** One copy takes 50 connections, and one that says nothing still counts. It needs a proxy in front
  that only passes on whole requests. Even then, a big enough crowd could keep teachers out while it lasts.

## What I left out

- **Letting any assistant connect.** MCP has ways for a new assistant to introduce itself. I keep a list of four
  instead, so a code can't go anywhere I haven't looked at.
- **Saving straight into RPGLMS.** It would save one paste, and it would skip the moment when the teacher reads the
  draft.
- **Checking whether the content is right.** It can't, and every passing result says so.

Many teachers can't add a custom server at all. As of December 2026, Gemini doesn't allow one on a work or school
account, and OpenAI lists them only for its Business, Enterprise, and Edu plans.

## Work on it

`just verify` runs everything CI does, except that CI also builds the image. `just study` prints the study's tables from
[the recorded rounds](study/results.json).

MIT licensed.
