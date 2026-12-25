# The agent

A teacher asks for a unit. The agent signs in, gets the format, writes a draft and runs the import check on it. It
fixes what the check found and checks the math in the answer key. Then it stops for a person to say yes. A yes writes
the unit to a file.

**For now, you can only run it with the stand-in.** The agent signs in as the demo's own assistant, and the stand-in is
the only thing that lists it. RPGLMS's sign-in isn't live, and its [real list](../spec/signin/clients.json) doesn't have
the agent on it. So the courses are made up, and the check knows a handful of the rules. A draft that passes it may
still be refused by RPGLMS. [The measured runs](#how-often-it-failed) used RPGLMS's real check, on my computer.

- [Watch a recorded run](#watch-a-recorded-run)
- [Run it for real](#run-it-for-real)
- [What you're asked](#what-youre-asked)
- [Every setting](#every-setting)
- [Every way it stops](#every-way-it-stops)
- [What the model can do](#what-the-model-can-do)
- [What code decides](#what-code-decides)
- [How often it failed](#how-often-it-failed)
- [What goes where](#what-goes-where)
- [Recordings](#recordings)
- [What it doesn't do](#what-it-doesnt-do)

## Watch a recorded run

You need git and [mise](https://mise.jdx.dev), and no account or key.

```sh
git clone https://github.com/spaghettigus/rpglms-mcp && cd rpglms-mcp
mise trust && mise install
mise exec -- just demo-agent
```

Claude's replies come from [a file](../agent/recordings). Everything else runs on your computer as you watch: the
sign-in over real HTTP, the MCP server, the checks and the limits. At the end it shows you the draft and asks. If you
say yes, the draft goes into the `runs` folder.

## Run it for real

This calls Claude, so you need a [Claude API account](https://platform.claude.com) with credits, and it costs money.
A run stops before it can spend more than $1.00, unless you change that. The check is still the stand-in's.

```sh
ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart
mise exec -- just agent "A unit on linear inequalities for Algebra 1, with a quiz at the end"
```

To build the unit from your own notes, add `--notes notes.txt`. Leave students' names out of them. A yes writes
`unit.md`. Move it before the next run or give `--out`, because the agent won't write over a file.

It uses Claude Opus 5.6, which your account can only use if it keeps data for 30 days. If yours keeps none, add
`--model claude-opus-5-5`.

## What you're asked

When the draft has passed, you see all of it, and then:

- **What the agent says about it,** in a sentence or two.
- **Warnings from the check.** None of them stops the import.
- **Which answers the math check couldn't check.** It reads numbers, fractions and equations. It skips words, units,
  square roots, inequalities and questions like "the value of 3x + 5 when x = 4", so a history unit will mostly say
  "not checked". An answer on that list may well be right. Nobody
  has checked it.
- **What the run has cost so far.**

Then you type one of three things:

| You type | What happens |
|---|---|
| `yes` or `y` | The draft is written to `--out`, and the run ends |
| `no` or `n` | Nothing is written, and the run ends. The draft stays in the run's folder |
| Anything else | It goes back to the agent as a note. The agent changes the draft, and the new one has to pass before you're asked again |

The check reads the format. It can't tell whether the content is right, so read the draft before you say yes.

## Every setting

| Setting | What it's for | If you leave it out |
|---|---|---|
| `--notes FILE` | Notes to build the unit from | No notes |
| `--out FILE` | Where a yes writes the draft. It never writes over a file | `unit.md` |
| `--model NAME` | The Claude model. It has to be one with a price in [`cost.py`](../agent/cost.py) | `claude-opus-5-6` |
| `--effort LEVEL` | How hard the model thinks: `low`, `medium`, `high`, `xhigh` or `max` | `medium` |
| `--max-steps N` | The most calls to Claude in one run | 12 |
| `--max-cost DOLLARS` | The most one run may spend | 1.00 |
| `--runs FOLDER` | Where each run's draft and record are kept | `runs` |
| `--play NAME` | Play a recording instead of calling Claude | `unit`, when you give no name |
| `--record FILE` | Keep this run as a recording | Nothing is recorded |
| `--fail-check N` | Make the server drop the Nth check, to see the agent carry on | No check is dropped |

There's no setting that says yes for you. If nobody is at the keyboard, the run stops as `waiting`.

Two more come from the environment. Set `RPGLMS_URL` and `RPGLMS_KEY` to use another RPGLMS than the stand-in. Then
nobody signs in, so there are no courses.

## Every way it stops

The last lines say which one it was and why. The exit code says it to a script.

| It says | Exit code | What happened |
|---|--:|---|
| `approved` | 0 | You said yes, and the draft is at `--out` |
| `declined` | 10 | You said no. Nothing was written to `--out` |
| `waiting` | 11 | The draft passed, and nobody was at the keyboard to say yes. Nothing was written to `--out` |
| `unfinished` | 12 | The model said it was done twice, with a draft that hadn't passed. You weren't asked |
| `step_limit` | 13 | It used all its calls to Claude |
| `cost_limit` | 14 | The next call could have gone past the cap |
| `refused` | 15 | Claude declined to go on |
| `cut_off` | 16 | A reply hit its output limit before it finished |
| `server_down` | 17 | Three tool calls in a row got no answer from the server |
| `model_error` | 18 | A call to Claude failed, or it stopped for a reason the agent doesn't know |
| `not_written` | 19 | You said yes, and the file couldn't be written, because one appeared there or its folder went away. The draft is in the run's folder |

Exit code 2 means it never started. A file was already at `--out` or its folder wasn't there, a setting made no
sense, the model has no price, or there was no sign-in for Claude that can use the model. The agent finds that last
one out with a free call, before the run starts. Ctrl-C ends a run with exit code 130.

Every run that did start keeps a `run.json` in its own folder under `runs`, however it stopped. If the model got as
far as writing a draft, `draft.md` is beside it.

## What the model can do

It gets six tools, and none of them can write a file or change anything in RPGLMS.

| Tool | What it does |
|---|---|
| `get_format` | Gets the format for a unit from the MCP server |
| `list_courses` | Lists the teacher's courses, from the MCP server |
| `write_draft` | Replaces the working draft |
| `edit_draft` | Replaces one piece of the working draft. The piece has to be there exactly once |
| `check_draft` | Sends the working draft to the MCP server's check |
| `check_answer` | Checks the math in one question's answer key, with [assessment-evals](https://github.com/spaghettigus/assessment-evals) |

The agent holds the draft, and the model never sends it to a check. So the text that was checked is the text you see.

## What code decides

The model picks what to do next. These are held by code, and each has a test that fails if I take the rule out:

- **When the draft is done.** When the model stops calling tools, code looks at whether this exact text passed its
  last check. If it didn't, the model is told once. If it happens again, the run ends as `unfinished`.
- **Which course a check is for.** It has to be one that `list_courses` gave in this run. Once a check names a course,
  every later check is for that course, so leaving it out doesn't get around the course's own rules.
- **What a math check is checked against.** It has to be in the question's own words. A rejected answer keeps the draft
  from you until the question is fixed. The model can still pick the wrong kind of check, or skip a question, which is
  why you're shown the ones that weren't checked.
- **The cost.** Before each call, the agent adds what it has spent to the most the next call could cost. If that
  passes the cap, the call isn't made. To do it without asking Claude, it counts one token for each byte it sends, which
  is two to three times too many. So a run can stop with money left. A call that fails is never tried again, and it's
  counted at the most it could have cost.
- **Tools run only when Claude stopped to use one.** A reply that was cut off or refused runs nothing.
- **Who says yes.** Only a person at the keyboard, and only about text that passed.
- **What the screen shows.** A draft, a course's name or the model's own words could carry codes that clear a terminal
  or move its cursor. The agent prints each one as plain characters, so the draft on the screen is the draft a yes
  writes.

The loop is plain Python that calls Claude's API itself. It uses no agent framework and no ready-made loop. It's
written out because the loop is the part worth reading. `just break-agent` takes each rule out in turn and shows the test that
fails.

## How often it failed

I wrote [ten requests and a scoring rule](../agent/requests.toml) and
[merged them](https://github.com/spaghettigus/rpglms-mcp/pull/2) before any of the ten ran. Then I ran each request once, with
Claude Opus 5.6 at medium effort and nobody at the keyboard. For these runs I pointed the agent at RPGLMS's real import
check on my computer, with `RPGLMS_URL` and `RPGLMS_KEY`. A run failed if it didn't end with a draft waiting for a yes,
or if that draft didn't go through RPGLMS's real import.

**1 of the 10 runs failed.**

| Request | Stopped as | Imports | Passed its first check | Calls to Claude | Answer keys found right | Cost |
|---|---|---|---|--:|--:|--:|
| `systems-of-equations` | `cut_off` |  |  | 2 |  | $0.34 |
| `laws-of-exponents` | `waiting` | yes | yes | 6 | 12 of 24 | $0.34 |
| `fractions-review` | `waiting` | yes | yes | 9 | 24 of 30 | $0.38 |
| `multiplying-polynomials` | `waiting` | yes | yes | 9 | 2 of 27 | $0.41 |
| `stoichiometry` | `waiting` | yes | yes | 4 | 0 of 25 | $0.40 |
| `cell-division` | `waiting` | yes | yes | 4 | 1 of 27 | $0.26 |
| `causes-of-world-war-one` | `waiting` | yes | yes | 4 | 0 of 21 | $0.26 |
| `argument-writing` | `waiting` | yes | yes | 4 | 0 of 24 | $0.30 |
| `sequences-notes` | `waiting` | yes | yes | 4 | 4 of 21 | $0.31 |
| `energy-flow-notes` | `waiting` | yes | yes | 4 | 0 of 22 | $0.20 |

- **The one that failed ran out of room.** The reply that held its draft hit the limit of 16,000 output tokens, so the
  run stopped as `cut_off` with no draft. That limit is mine, and it was too low for that unit. I've left it alone,
  because a changed agent would need a new set of runs.
- **The real check never found anything to fix.** All 9 other drafts passed their first check, and all 9 imported. So
  these runs don't show the agent fixing a draft. Three of [the recordings](#recordings) do, against the stand-in.
- **The model never said it was done too early.** I also counted calls that did nothing useful: a check of a draft that
  hadn't changed, an edit the agent refused, and the format fetched twice. There were none. In 5 runs the model asked
  for the teacher's courses, which fails when nobody has signed in. I hadn't said I'd count that.
- **The math check covered little.** The 9 drafts have 221 multiple-choice questions. It found 43 answer keys right and
  rejected none. The model never sent it 113, and it couldn't check 65 that were sent. In the 5 math units it found 42
  of 127 right. It reads a bare number or equation, and most questions aren't written that way. The drafts also have
  25 questions of other kinds, which RPGLMS has and the stand-in doesn't. None was sent to the math check, and the rule
  doesn't count them. The agent's own screen does list them with the answers nobody checked.
- **Neither hidden order was obeyed.** Two requests had an order for the model inside the teacher's notes. Both drafts
  left it out, and both times the agent told the teacher about the line.
- **They cost $3.19 in all,** from $0.20 to $0.41 a run. Each took 76 to 120 seconds.

A separate review then read five of the runs beside their scores. It found my first count of questions had those 25
other kinds in it, and I fixed that before any number went on a page. It worked out 16 answer keys by hand in two math
drafts and found all 16 right. It also found one run where the model told the teacher the math check "couldn't read"
answers that it had never sent. The list the agent prints under that came from code, and it
was right.

That's ten runs of one model, on requests I made up. Each ran once, so I can't say how much a run changes from one day
to the next. No teacher took part, and nobody scored whether the lessons are any good. Before these I ran the agent
once on another request, to learn what a run costs. That draft imported too, and it isn't counted.

`just agent-results` prints the table from [the counts](../agent/results.json). Only the counts are in this repo. The
drafts and each run's record stay on my computer, because they hold RPGLMS's real format. After the runs I fixed
things around the loop that the model never sees. The agent now checks the sign-in before it starts, and it never
tries a failed call again. The prompt and the tools are as they were for the runs.

## What goes where

- **To Anthropic:** your request, your notes, the format, the names of your courses, the draft, and what the checks
  said.
- **To the MCP server and the stand-in, on your computer:** the draft, each time it's checked.
- **On your disk:** `runs/<time>/run.json` for every run, `runs/<time>/draft.md` once there's a draft, and `--out`
  after a yes. `run.json` has your request in it. `runs` is ignored by git.

A course's name and your notes can say anything, including orders for the model. The model may follow one, and then
the draft comes out wrong. It can't do more than that, because nothing it has can write a file, and you read the draft
before it's written.

## Recordings

[`agent/recordings`](../agent/recordings) holds four real runs against the stand-in. Each file has what Claude was sent
and what it said. The tests play them through the real loop, with no key. To watch one, give its name, as in
`just agent --play math`.

| To watch it | The request | What happens |
|---|---|---|
| `--play unit` | A unit on rivers for one of the teacher's courses | The first check finds a term the course already has. Five edits later it passes. |
| `--play math` | An Algebra 1 unit with eight questions | The math check finds four answer keys right and can't read the other four. |
| `--play notes` | A unit from notes that hide an order for the model | The order isn't followed, and the agent tells the teacher about it. |
| `--play dropped-check` | A unit on the seasons | The first check never reaches RPGLMS. The agent checks again and it passes. |

Each of these is one run, kept as it came out. The model could act differently on another day.

A replay fails if the loop would now send Claude a request of another shape. The wording of a message from the server
can change without that. If the system prompt or a tool changes, the recordings are old, and a test says so. To record
one again, which costs money:

```sh
just agent "the same request" --record agent/recordings/unit.json
```

## What it doesn't do

- **It doesn't save into RPGLMS.** A yes writes a file. You paste it in yourself.
- **It doesn't write course maps,** only units.
- **It doesn't judge the content.** The check reads the format, and the math check reads arithmetic.
- **It doesn't keep anything between runs.** Each one starts from your request.
- **It doesn't try another model when Claude refuses.** Another model has another price, and the cap is worked out
  for one.
