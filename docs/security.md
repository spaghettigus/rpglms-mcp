# What an attacker can try

It isn't hosted yet, so nobody has tried these on a live server.

The sign-in's rows are what the attacks in [`spec/signin`](../spec/signin) try. The others are tested in
[`tests`](../tests). `just attack` runs the attacks against the demo's stand-in for RPGLMS. [The main
page](../README.md#security) lists what's still open.

| If someone tries to | What happens |
|---|---|
| Use it without signing in | They're turned away before the server reads what they sent. It checks tokens by itself, so a pile of fake ones barely reaches RPGLMS |
| Have a sign-in sent to themselves | It only goes to addresses on [a fixed list](../spec/signin/clients.json), for Claude, Claude Code, ChatGPT and Visual Studio Code |
| Steal the code on its way back | It lasts a minute, works once, and needs a secret that only the assistant has. Using it twice ends the connection |
| Use a stolen token | It lasts ten minutes, works only here, and has no name or email in it |
| Stay in with a stolen refresh token | Each one is replaced when it's used. If an old one comes back after 30 seconds, the connection ends for everybody on it |
| Read somebody else's course | They see only the ones they can edit. Asking for any other gets the same answer as one that doesn't exist. This server's own key opens none |
| Change a course | They can't. Nothing it calls can write |
| Get a yes from somebody who can't see what they're clicking | The sign-in page won't load inside another page, and another site can't send the yes |
| Flood it | Each connection gets 5 requests at a time, and 30 of the 60 a minute that everybody shares. One person sending slow drafts can still make the others wait |
| Send something huge | It's refused before RPGLMS sees it |
| Call it from a web page | It's refused, so another site can't use a visitor's browser to reach it |
| Find a draft in the logs | They hold counts and kinds of errors, and never what was sent or who sent it |

## The agent

[The agent](agent.md) is a program you run yourself, with your own Claude account. It reads things other people can
write, like a course's name or notes you pasted from somewhere. Each row has a test in [`tests`](../tests).

| If something tries to | What happens |
|---|---|
| Give the model an order, hidden in your notes or a course's name | The model may follow it, and then the draft comes out wrong. It can't do more, because none of its tools writes a file or changes RPGLMS, and you read the draft before it's written |
| Say yes for you | Nothing can. No setting says yes, and with nobody at the keyboard the run stops and writes nothing |
| Hand you text that didn't pass the check | Code holds the draft and sends it to the check, so the model can't check one text and show you another. Any change after a check means it hasn't passed |
| Run up a bill | Before each call, the agent adds up the most that call could cost. If that would pass the cap, the call isn't made. It also has a limit on calls |
| Write over a file | It stops before it starts if a file is already there |
| Read what you asked for | Your request, your notes, your courses' names and the draft go to Anthropic, because Claude writes the draft. Each run also keeps the request and the draft in a folder on your disk, which git ignores. Leave students' names out of both |
| Find a key in a recording | A recording has what Claude was sent and what it said. It holds no key, and the signatures and message ids are replaced |

## Aim the attacks at a server of your own

They can also run against a copy you host, at an `https://` address. First write two small programs, one for each of two
accounts that may connect. Each one says yes on the sign-in page. Then put your own address and programs in this:

```sh
SIGNIN_ADDRESS=https://mcp.example.com/mcp \
SIGNIN_APPROVE=./approve SIGNIN_APPROVE_OTHER=./approve-as-somebody-else \
just attack
```

It takes a few minutes. [`spec/signin/target.py`](../spec/signin/target.py) says what each program gets and prints. Some
attacks need a key, a click or a clock that only the stand-in gives them, and those skip. Only aim them at a server
that's yours.

## Report a problem

If you find a way in, [open an issue](https://github.com/spaghettigus/rpglms-mcp/issues) that says you found one and leaves
out how it works. I'll ask you for the rest in private.
