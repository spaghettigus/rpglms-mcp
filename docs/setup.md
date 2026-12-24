# Setting it up

It isn't hosted yet, so there's no address to paste into your assistant. Today you can run it on your own computer, with
a stand-in for RPGLMS. Its two teachers and their courses are made up.

- [Run it on your computer](#run-it-on-your-computer)
- [Connect a real assistant](#connect-a-real-assistant)
- [Ask for a draft](#ask-for-a-draft)
- [Run the server by itself](#run-the-server-by-itself)
- [Use it with something other than RPGLMS](#use-it-with-something-other-than-rpglms)
- [When something goes wrong](#when-something-goes-wrong)

## Run it on your computer

You need git and [mise](https://mise.jdx.dev). mise fetches the right Python, uv and just, and leaves the ones you have
alone.

```sh
git clone https://github.com/spaghettigus/rpglms-mcp && cd rpglms-mcp
mise trust && mise install
mise exec -- just demo
```

If mise is activated in your shell, plain `just demo` works. The rest of this page writes it that way.

| Command | What it does |
|---|---|
| `just demo` | Plays an assistant that gets the format, fails a check, fixes the draft and passes |
| `just demo-signin` | Signs a made-up teacher in first, over real HTTP, then checks a unit for one of their courses |
| `just demo-serve` | Waits for a real assistant, until you press Ctrl-C |
| `just attack` | Attacks the sign-in |
| `just verify` | Runs every check that doesn't need Docker |

None of them needs an account or a key, or calls an AI model.

## Connect a real assistant

Leave `just demo-serve` running. It uses ports 8000 and 8001. In another terminal, for Claude Code:

```sh
claude mcp add --transport http rpglms http://127.0.0.1:8000/mcp
claude mcp login rpglms
```

Your browser opens the stand-in's sign-in page. Pick a teacher and say yes. The page warns you that the answer goes to a
program on this computer. That's expected here, because Claude Code is that program.

To undo it:

```sh
claude mcp logout rpglms
claude mcp remove rpglms
```

Claude's web app and ChatGPT call a server from their own computers, so they can't reach one on yours.

## Ask for a draft

Ask the way you normally would, and name RPGLMS:

> Draft a unit on how rivers shape the land, for my Rivers and Deltas course in RPGLMS.

The assistant should get the format, find the course, write the draft and check it. You don't have to ask for the check,
but an assistant can skip it, so look for it before you trust the draft.

- **Read the draft yourself.** The check can't tell whether the content is right.
- **Copy it from a code block or a file.** Copying from a chat message can drop its `#` and `-` marks.
- **Leave students' names out.** This server doesn't keep the draft, but your assistant keeps its own history.
- **Don't import one you checked with the stand-in.** It knows a handful of rules, and RPGLMS has many more.

In RPGLMS, a course map goes in from Map: tap + beside Campaigns and choose Import Map. For a unit, open the Campaign's ⋮
menu and choose Import Unit Guide.

## Run the server by itself

`just demo-serve` starts the server and the stand-in together. By itself, the server needs an RPGLMS to talk to, and
RPGLMS's half isn't live yet.

| Setting | Example | What it is |
|---|---|---|
| `RPGLMS_URL` | `https://api.example.com` | Where RPGLMS answers |
| `RPGLMS_KEY` | | This server's own key to RPGLMS. It opens nobody's courses |
| `ISSUER` | `https://app.example.com` | Where people sign in, exactly as the tokens name it |
| `ADDRESS` | `https://mcp.example.com/mcp` | This server's own address, exactly as an assistant connects to it |
| `HOST` | `127.0.0.1` | What to listen on. You can leave it out. The container uses `0.0.0.0` |
| `PORT` | `8000` | You can leave it out |

The three addresses are compared letter for letter, so write them in lowercase with no slash at the end. They have to
start with `https://`, unless they're on your own computer. `ADDRESS` needs a path, like `/mcp`.

Put the settings in a file outside the repo, one `NAME=value` on each line, so the key can't be committed. Then:

```sh
docker build --tag rpglms-mcp .
docker run --rm --publish 8000:8000 --env-file ../rpglms-mcp.env rpglms-mcp
```

Or without Docker:

```sh
uv run --env-file ../rpglms-mcp.env python -m rpglms_mcp
```

`curl http://127.0.0.1:8000/health` answers `ok` when it's up.

**Put a proxy in front.** It has to:

- take care of `https://`
- pass on the `Host` it was called by, or every request gets a 421
- wait for a whole request before it passes it on, so somebody who sends one slowly can't use up the connections

**Don't restart it on one failed health check.** `/health` counts as one of the 50 connections, so a busy server answers
503 there too.

| Limit | How much | Counted for |
|---|---|---|
| Requests a minute | 30 | One person's yes to one assistant |
| Requests at once | 5 | The same |
| Calls to RPGLMS a minute | 60 | Everybody on this copy |
| Calls to RPGLMS at once | 2 | Everybody on this copy. The rest wait their turn |
| Connections | 50 | Everybody on this copy |
| Length of a draft | 200,000 characters | One check |

**The log** has one line for each check, and never the draft, a token or a name:

```
INFO:rpglms_mcp:check kind=unit_guide course=True chars=228 ready=False problems=1
```

## Use it with something other than RPGLMS

The rules live behind five routes. Answer these on your own platform, and the server doesn't need to change:

| Route | What it answers |
|---|---|
| `POST /v1/import/format` | The text format for a course map or a unit |
| `POST /v1/import/check` | Whether a draft is ready, with each problem, its line and a fix |
| `GET /v1/import/courses` | The courses this person can edit |
| `GET /oauth/jwks` | The public keys that sign the tokens |
| `POST /oauth/token` | A one-minute token for the courses, traded for the person's own |

[`demo/standin.py`](../demo/standin.py) and [`demo/signin.py`](../demo/signin.py) are a small working version of all five.
[`spec/contract`](../spec/contract) has an example of each answer from the import routes. The tool descriptions name
RPGLMS, so change those in [`server.py`](../src/rpglms_mcp/server.py).

## When something goes wrong

**Starting it**

| You see | Why | What to do |
|---|---|---|
| `command not found: just` | mise isn't activated in this shell | Put `mise exec --` in front |
| `Address already in use` | Something else has port 8000 or 8001, maybe another `just demo-serve` | Stop it, then try again |
| `ISSUER isn't set` | That setting is missing or empty | Set it. See the table above |
| `ISSUER has to be written as ...` | It has a capital letter or a slash at the end | Copy the address from the message |
| `RPGLMS_URL has to start with https://` | Over plain `http://`, anyone on the way could read a token | Use `https://`, or an address on your own computer |
| `ADDRESS has to be a whole address` | The path is missing | Add it, like `/mcp` |

**Connecting to it**

| You see | Why | What to do |
|---|---|---|
| 401, and the assistant asks you to sign in | You haven't signed in, or the sign-in ended | Sign in again |
| 401 again right after you signed in | `ADDRESS` or `ISSUER` doesn't match the tokens | Compare them letter for letter with what the assistant uses |
| 421 `Invalid Host header` | The server was called by a name that isn't in `ADDRESS` | Fix `ADDRESS`, or have the proxy pass on the `Host` |
| 403 `Invalid Origin header` | A web page called it | Only assistants can. There's no setting for this |
| 429 `That's a lot of requests` | This connection used up its share | Wait a minute |
| 503 `RPGLMS can't be reached to check who's asking` | The server couldn't read RPGLMS's public keys | Check `RPGLMS_URL`, and that RPGLMS is up. Your sign-in is fine |

**What the assistant tells you**

| It says | Why | What to do |
|---|---|---|
| `This connection to RPGLMS has ended` | It was disconnected, or its time ran out | Connect it again |
| `This connection isn't allowed to see courses` | You allowed checks and not your courses | Connect it again and allow both, or check without a course |
| `This teacher has no course with that id` | The assistant made the id up, or you can't edit that course | Ask it to list your courses first |
| `RPGLMS is busy` | Too many calls at once | Ask it to try again in a few seconds |
| `Too many drafts are being checked right now` | Everybody together used up the minute | Wait a minute |
| `RPGLMS couldn't be reached` | RPGLMS didn't answer | The draft wasn't checked. Try again later |
| The draft passed, and the import still refuses it | The unit it's going into may be full, or the draft changed on the way | Read what the import says, and copy the draft from a code block |

Still stuck? [Open an issue](https://github.com/spaghettigus/rpglms-mcp/issues), and leave out your key, your tokens and
any student's name.
