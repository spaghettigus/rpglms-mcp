# The agent

A teacher asks for a unit. The agent signs in, gets the format, writes a draft, runs RPGLMS's import check on it, fixes
what the check found, checks the math in the answer key, and stops for a person to say yes. A yes writes one file.

**It only works with the stand-in.** The agent signs in as the demo's own assistant, and the stand-in is the only thing
that lists it. RPGLMS's sign-in isn't live, and its [real list](../spec/signin/clients.json) doesn't have the agent on it.
So the courses are made up, and the check knows a handful of the rules.

- [Watch a recorded run](#watch-a-recorded-run)
- [Run it for real](#run-it-for-real)
- [What you're asked](#what-youre-asked)
- [Every setting](#every-setting)
- [Every way it stops](#every-way-it-stops)
- [What the model can do](#what-the-model-can-do)
- [What code decides](#what-code-decides)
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
A run stops before it can spend more than $1.00, unless you change that.

```sh
ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart
mise exec -- just agent "A unit on linear inequalities for Algebra 1, with a quiz at the end"
```

To build the unit from your own notes, add `--notes notes.txt`. Leave students' names out of them.

It uses Claude Opus 5.6, which your account can only use if it keeps data for 30 days. If yours keeps none, add
`--model claude-opus-5-5`.

## What you're asked

When the draft has passed, you see all of it, and then:

- **What the agent says about it,** in a sentence or two.
- **Warnings from the check.** None of them stops the import.
- **Which answers the math check couldn't check.** It reads numbers, fractions and equations. It skips words, units,
  square roots, inequalities and questions like "the value of 3x + 5 when x = 4", so a history unit will mostly say
  "not checked". That doesn't mean an answer is wrong. It means
  nobody has checked it.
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
| `declined` | 10 | You said no. Nothing was written |
| `waiting` | 11 | The draft passed, and nobody was at the keyboard to say yes. Nothing was written |
| `unfinished` | 12 | The model said it was done twice, with a draft that hadn't passed. You weren't asked |
| `step_limit` | 13 | It used all its calls to Claude |
| `cost_limit` | 14 | The next call could have gone past the cap |
| `refused` | 15 | Claude declined to go on |
| `cut_off` | 16 | A reply hit its output limit before it finished |
| `server_down` | 17 | Three tool calls in a row got no answer from the server |
| `model_error` | 18 | A call to Claude failed, or it stopped for a reason the agent doesn't know |

Exit code 2 means it never started: a file was already at `--out`, the model has no price, or there was no sign-in for
Claude. Every run that did start keeps its draft and a `run.json` in its own folder under `runs`, however it stopped.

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
  is two to three times too many. So a run can stop with money left, and can't go over.
- **Tools run only when Claude stopped to use one.** A reply that was cut off or refused runs nothing.
- **Who says yes.** Only a person at the keyboard, and only about text that passed.

The loop is plain Python on Anthropic's Messages API, with no framework and without the SDK's tool runner. I wrote it
out because the loop is the part worth reading. `just break-agent` takes each rule out in turn and shows the test that
fails.

## What goes where

- **To Anthropic:** your request, your notes, the format, the names of your courses, the draft, and what the checks
  said.
- **To the MCP server and the stand-in, on your computer:** the draft, each time it's checked.
- **On your disk:** `runs/<time>/draft.md` and `runs/<time>/run.json` for every run, and `--out` after a yes. `run.json`
  has your request in it. `runs` is ignored by git.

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
