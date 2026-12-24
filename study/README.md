# How I tested it

With only the prompt teachers can paste, 33 of 40 drafts would import. With the server, all 40 would. [The main
page](../README.md#did-it-need-a-server) has that table, and this one has the rest.

## What I did

I wrote ten requests the way a teacher might: five for a course map and five for a unit. They're in
[`requests.toml`](requests.toml). Every request went to an AI model in a new session, at its medium setting. They all
ran in Antigravity from the command line, with this server connected and nothing else.

All of this ran before teachers could sign in. Back then, an assistant had to be handed a list of the course's terms.
Now it can name a course, and RPGLMS looks them up.

No request asks for a check. A test keeps words like "always" and "must" out of the tool descriptions. The format RPGLMS
sends back does ask for a second look at each objective's first word, but it never mentions the tool.

I did that seven times and changed the server along the way. Here's how many of ten first drafts would import, then how
many of the drafts the assistant handed over:

| Round | Claude Sonnet 5.5 | Claude Opus 5.5 | Gemini Helium | Gemini Neon |
|---|--:|--:|--:|--:|
| 1 | 8 → 10 |  | 10 → 10 |  |
| 2 | 8 → 10 |  | 9 → 10 |  |
| 3 | 6 → 8 |  | 9 → 10 |  |
| 4 | 8 → 10 |  | 9 → 10 |  |
| 5 | 9 → 10 |  | 10 → 10 |  |
| 6 | 6 → 10 |  | 10 → 10 |  |
| 7 |  | 10 → 10 |  | 8 → 10 |

The server didn't change between the sixth round and the seventh, so together they're the server's half of the
comparison. For the other half, I pasted each request into the prompt from RPGLMS, where it says to, with no server
connected. I wrote down how I'd score it before I ran it, and I ran it once.

Then I put all 198 drafts the assistants had checked, and the 40 from the prompt, through the real import, into a test
database. The import agreed with the check every time. It should, because they run the same code.

## Auditing & Improvements

| What I found | What I changed | Since then |
|---|---|---|
| The prompt teachers paste had a wrong example, and 4 of 12 drafts passed | I fixed the example and the wording | 22 of 24 passed |
| The server could send RPGLMS more calls than it takes, and a failed check left nothing in the log | It sends two at a time, and it logs each failure without the draft | A test covers each one |
| In round 3, Claude fixed its draft in the check but not in the file it handed over | A passing check says the file has to match | All 80 sessions ended in a draft that imports |
| In round 4, 2 of the 10 units were written straight into the chat, where copying by hand can drop the marks they need | A passing check asks for a code block or a file | All 30 units came in one or the other |
| Four of my requests were for younger grades than RPGLMS is made for | I replaced them before round 5 | Every later round uses the new ones |
| When a draft passed with warnings, the reply listed them and also said to hand over this exact text | I rewrote the reply before round 6 | It didn't help. Claude Sonnet skipped the last check in 10 of 50 sessions before, and in 5 of 10 after |
| I had never compared the server with the prompt alone | I ran the same requests both ways, and added two models | 33 of 40 with the prompt, 40 of 40 with the server |
| The server limited how many calls ran at once, but not how many a minute | It takes 60 a minute in all, and 30 from one connection | A test floods it. The rounds above ran before this |
| Anyone with the address could have used it | Each person needed a key of their own, with a last day | The keys worked, and they're gone. The last row says why |
| An invited person could still hold up everybody else by sending many requests at once | Each connection gets 5 at a time | A test sends a sixth |
| A request with one extra field made the MCP library write a draft into the log | The log keeps only the kind of error and where it happened | A test sends that request and searches the log |
| A key can be passed around, ChatGPT can't send one, and it doesn't say whose courses to show | Teachers sign in with RPGLMS, and the check can see the course | [`spec/signin`](../spec/signin) attacks the sign-in every time the code changes |

**What I left alone.** Claude Sonnet handed over a draft it hadn't checked in 15 of its 60 sessions, and 14 of those
import anyway. Gemini Helium did it once in 60, and the other two never did. I've stopped rewording the reply. The
server can ask for a check, but it can't make one happen. RPGLMS can, because it checks every draft again at import.

**What's next.** It has to be hosted before a teacher can use it. Then I want to invite a few to try it with requests of
their own.

## What it doesn't show

- **Whether the term check helps.** All 14 sessions that had a list of the course's terms steered clear of them without
  it.
- **Whether signing in changes any of this.** No round has used it.
- **What happens in a chat app.** A command-line program is used to having tools.
- **What happens when nobody says "RPGLMS".** Every request did.
- **What a real teacher would do.** I made up the requests, and nobody read the drafts for quality. I also scored the
  prompt's drafts exactly as they were written, and copying by hand can go wrong.
- **Which model is better.** Ten requests can't rank them. They aren't a statement about the models RPGLMS uses, either.

## Where the numbers come from

[`results.json`](results.json) has one entry for each session: the calls it made, what each check said, and what it
handed over. `just study` prints the tables, and a test fails if these pages and that file disagree. The drafts and the
replies aren't in the repo.
