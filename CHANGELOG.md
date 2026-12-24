# Changelog

## 0.1.0 (unreleased)

- Three tools, `get_format`, `list_courses` and `check_draft`, and two prompts, `draft_course_map` and `draft_unit`.
- Sign-in through RPGLMS, over OAuth. RPGLMS's half isn't live yet. A hosted server refuses anyone who hasn't signed in.
- A stand-in for RPGLMS and its sign-in, so the demo and the tests need no account and no key.
- Attacks on the sign-in, which run against the stand-in or a live server.
- [Setting it up](docs/setup.md): every setting, and what to do when something goes wrong.
- A study of whether assistants use the check when nobody tells them to.
- [An agent](docs/agent.md) that drafts a unit, checks it, fixes it, and stops for a person's yes. It comes with
  four recorded runs that play with no key, and ten measured runs against RPGLMS's real import check.
