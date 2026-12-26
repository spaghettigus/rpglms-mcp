# rpglms-mcp

[![ci](https://github.com/spaghettigus/rpglms-mcp/actions/workflows/ci.yml/badge.svg)](https://github.com/spaghettigus/rpglms-mcp/actions/workflows/ci.yml)

Teachers can plan a course with their own AI assistant, then import it into [RPGLMS](https://rpglms.com), my learning
platform. The import is strict, and one bad line stops it. This is an MCP server, which gives an AI assistant tools it can
use. One of them runs RPGLMS's import check on a draft, so the assistant can fix it before the teacher gets it.

**It isn't hosted yet, and no teacher has used it.** You can run it on your own computer, with a stand-in for RPGLMS that
knows a handful of the rules.

I tested it with ten made-up requests on four AI models. With only the prompt teachers can already paste, 33 of 40
drafts would import. With this server, all 40 would. It also cut down on quizzes a student can guess: the right answer was
usually the longest choice in 15 of the 20 units written from the prompt, and 3 of the 20 that came through the server.

There's also [a small agent](#an-agent-that-uses-it) that does the whole job with the server. It drafts a unit, checks
it, fixes it, and stops for a person's yes. I ran it on ten new requests against the real import check. 9 runs ended
with a draft that would import, and 1 failed.

Dillon Augustus Simmons, Ed.D.

<picture>
  <source media="(max-width: 700px)" srcset="docs/diagrams/draft-narrow.svg">
  <img src="docs/diagrams/draft-wide.svg" width="100%" alt="How a draft gets into RPGLMS. 1. Ask: A teacher asks their own AI assistant for a course map or a unit. 2. Write: The assistant gets the format and its limits from RPGLMS, then writes the draft. 3. Check: RPGLMS runs its own import check and sends back each problem, its line, and a fix. 4. Import: The teacher reads the draft, pastes it into RPGLMS, and imports it. If the check finds a problem: The assistant can fix it and check again, before the teacher gets the draft.">
</picture>

## Try it

If you teach, there's nothing to connect to yet. If you're at home in a terminal, you need git and
[mise](https://mise.jdx.dev). There's no account and no key, because the demo talks to a small stand-in for RPGLMS.

```sh
git clone https://github.com/spaghettigus/rpglms-mcp && cd rpglms-mcp
mise trust && mise install
mise exec -- just demo    # with mise activated in your shell, plain `just demo` works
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
unit for one of their courses, and then the teacher signs it out. `just demo-agent` plays a recorded run of
[the agent](#an-agent-that-uses-it), and asks you yes or no at the end.

[**Setting it up**](docs/setup.md) covers the rest: connecting a real assistant, every setting, running it in a container,
and what to do when something goes wrong.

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

## Did it need a server?

For most drafts, no. RPGLMS already gives teachers a prompt to paste into any assistant. Its own example was wrong at
first. I fixed that and reworded it, and more drafts passed. That was a small trial, and its results aren't in this repo.

Then I sent the same ten requests to four models, with only the prompt and with this server:

| Drafts that would import | Claude Sonnet 5.5 | Claude Opus 5.5 | Gemini Helium | Gemini Neon | All |
|---|--:|--:|--:|--:|--:|
| Only the prompt | 8 | 9 | 7 | 9 | 33 of 40 |
| With the server, first draft | 6 | 10 | 10 | 8 | 34 of 40 |
| With the server, draft handed over | 10 | 10 | 10 | 10 | 40 of 40 |

The server sends the same rules as the prompt, so the first drafts came out about the same. Then the check found what
was wrong, and the assistant fixed it. In 5 of the 40 sessions the assistant handed over a draft it hadn't checked.
Those would import too, but nothing made sure of it.

Most of what goes wrong is one rule. An objective has to start with a verb from a list, and assistants pick one that
isn't on it, like "Express" or "Predict", with the list right in front of them. That was the only problem in 18 of the
27 drafts that failed, with or without the server.

The check also helped with something the import allows. If the right answer is usually the longest choice, a student can
guess it. The opening has those numbers.

So a bad draft can be caught in three places:

| | Strengths | Weaknesses |
|---|---|---|
| Better wording in the prompt | Works in any assistant, with nothing to set up | Some drafts still fail |
| This server | The assistant fixes the draft before the teacher gets it | The assistant can skip it, and many teachers can't add a server |
| RPGLMS's own import | Can't be skipped, and it offers a one-tap fix for the verb | The teacher does the fixing |

I'd fix the wording first again. The server is for the drafts that still fail.

## Do assistants use it?

An assistant decides for itself when to use a tool, and a check it never runs is no help. So I didn't ask for it, and I
counted. Over seven rounds of testing, the assistants ran it in 139 of 140 sessions.

It's a small test, and I ran it before the sign-in was built. Every request named RPGLMS, this was the only server
connected, and all four models ran in the same command-line program, where they're used to having tools. A chat app may
reach for them less. No teacher took part, and it says nothing about whether the lessons were any good.

[How I ran it, each round, and what I changed along the way](study/README.md)

## An agent that uses it

An assistant can skip the check. [The agent](docs/agent.md) is a small program that can't. A teacher asks for a unit.
The agent gets the format, writes a draft and runs the import check. It fixes what came back and checks the math in
the answer key. Then it stops for a person to say yes. Only a yes writes the unit to the file the teacher asked for.

**Code decides when a draft is done.** When the model says it's finished, code looks at whether this exact text passed
its last check. A person is only asked about text that passed. Code also holds the cost. Before each call it adds up
the most that call could cost, and the call isn't made if that would pass the cap.

`just demo-agent` plays a real run that I recorded, with no key. Claude's replies come from a file. The sign-in, the
server, the check and the limits all run as you watch. The check in it is the stand-in's.

I ran it once on each of [ten new requests](agent/requests.toml), against RPGLMS's real import check on my computer.
The requests and the scoring rule were merged before any of the ten ran.

| Ten runs, with Claude Opus 5.6 | |
|---|--:|
| Ended with a draft waiting for a yes | 9 |
| Of those, would import | 9 |
| Of those, passed on the first check | 9 |
| Failed | 1 |

The one that failed wrote a draft longer than one reply can hold, and stopped with nothing to hand over. The other
nine passed on their first check, so these runs never show the agent fixing a draft. The recorded runs do. The math
check found 43 of 221 answer keys right and none wrong. It never checked the other 178, so the teacher still reads
the keys.

It's ten runs of one model, on requests I made up. [The table, and what each run
cost](docs/agent.md#how-often-it-failed).

## How it's built

**It's a validation loop.** The assistant writes a draft, RPGLMS checks it, and the assistant fixes what came back.

**The rules stay in RPGLMS.** This server doesn't know what a valid draft looks like. It calls three private routes, and
the check runs the import's own code. [`spec/contract`](spec/contract) holds real answers from RPGLMS's code for made-up
drafts and courses, and both projects test against the same files. One gap is left. A unit guide goes into one unit of
the course, and the check doesn't know which. If that unit is full, the import refuses a draft that passed.

**RPGLMS signs people in, and this server only checks.** Teachers will sign in on RPGLMS's own page, so their passwords
never come here. That page isn't live yet. The assistant gets a token that lasts ten minutes, and this server checks it
with RPGLMS's public key. To see a course, it trades that token for one that lasts a minute and opens only the import
routes. That's OAuth 2.1, set up the way [MCP asks for
it](https://modelcontextprotocol.io/specification/latest/basic/authorization), with a [token
exchange](https://www.rfc-editor.org/rfc/rfc8693) at the end.

**A draft with problems is a normal answer.** An error means the check didn't happen. If RPGLMS didn't answer, the
assistant is told to say so.

**This server keeps drafts out of its logs.** The log gets the kind, the length, whether it passed, and the number of
problems. The tests send a student's name through each kind of failure and look for it afterward. The assistant keeps
its own history, though, so leave students' names out of a draft.

**It's stateless.** Any copy can answer any request, and none of them keeps a draft. [The
limits](docs/setup.md#run-the-server-by-itself) are counted in memory, so each copy counts its own.

The server is Python, on the official [MCP SDK](https://github.com/modelcontextprotocol/python-sdk). The tests use its
in-memory client, so they go through the real protocol.

## Security

`just attack` runs [the attacks on the sign-in](spec/signin) against the stand-in. On my computer, most of them have also
run against RPGLMS's own sign-in code. None has run against a live server, because there isn't one yet. [What each one
tries, and what happens](docs/security.md).

Some things are still open:

- **A stolen refresh token used within 30 seconds of the real one keeps working,** until the assistant signs out or 90
  days pass. I kept those seconds because a reply that gets lost would otherwise sign the teacher out. RPGLMS's half
  will list what's connected, so a teacher can end it there too.
- **A program already on your computer can say it's Claude Code.** An assistant that runs there gets its code at a local
  address, and any program can listen on one. The page warns you when that's where your answer is going.
- **Signing out shuts the courses at once, but not the rest.** The last token can still get the format and check a draft
  until its ten minutes are up.
- **The limits count connections, not people.** Somebody who connects two assistants gets two shares, and could keep the
  others waiting. One with slow drafts could too, because only two calls go to RPGLMS at a time.
- **A course's name can carry instructions.** Anybody who can edit a course can name it, and the name goes to the other
  editors' assistants as it is. These tools can't change anything, but the assistant may have others that can.
- **Nothing here tests who may connect.** RPGLMS's half will ask for an invite and turn away guests and children. The
  stand-in lets anybody be one of two made-up teachers.
- **Anyone can knock.** One copy takes 50 connections, and one that says nothing still counts. It needs a proxy in front
  that only passes on whole requests. Even then, a big enough crowd could keep teachers out while it lasts.

## What I left out

- **Letting any assistant connect.** MCP has ways for a new assistant to introduce itself. I keep a list of four
  instead, so a code can't go anywhere I haven't looked at.
- **Saving straight into RPGLMS.** It would save one paste, and it would skip the moment when the teacher reads the
  draft.
- **Checking whether the content is right.** It can't, and every passing result says so.
  [assessment-evals](https://github.com/spaghettigus/assessment-evals) checks the math in answer keys. The agent uses
  it, and the server doesn't.

Many teachers can't add a custom server at all. As of December 2026, Gemini doesn't allow one on a work or school
account, and OpenAI lists them only for its Business, Enterprise, and Edu plans. Gemini isn't on my list of four either, so
nobody can connect it yet. I tested its two models from the command line.

## Part of a set from building [RPGLMS](https://rpglms.com)

- [quiz-checkup](https://github.com/spaghettigus/quiz-checkup) — try the checks in your browser
- [assessment-evals](https://github.com/spaghettigus/assessment-evals) — how the checks work, and how often they're wrong
- [llm-job-runtime](https://github.com/spaghettigus/llm-job-runtime) — running long AI jobs without losing work or money
- **rpglms-mcp** — letting AI assistants draft courses, with a validation loop

## Work on it

`just verify` runs everything CI does, except that CI also builds the image. `just study` prints the study's tables from
[the recorded rounds](study/results.json), and `just agent-results` prints the agent's.

MIT licensed.
