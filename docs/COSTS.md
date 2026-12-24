# Running costs

SyntForge is free. Running it costs whoever hosts it a server and, if switched on, Claude calls.

## Claude, per design

Measured on a few live calls in December 2026; the Account page shows your own figures. Opus 5.6 costs $4 per million input tokens and $20 per million
output tokens [1].

| Item | Cost |
|---|---|
| Reading a brief, medium effort | about $0.03 |
| Design review, high effort | about $0.12 |

Without a key, briefs are read by keyword matching, and reviews and custom case features are off. Every check still runs.

## Limits for the host

| Setting | Default | Effect |
|---|---|---|
| `DAILY_AI_USD` | 0, no limit | Claude calls stop for a team that reaches this in a day (UTC) |
| `MONTHLY_AI_USD` | 10 | Claude calls stop for a team that reaches this in a calendar month |
| `MONTHLY_AI_USD_SERVER` | 0, no limit | The same for everyone together, guests included |
| `MONTHLY_BUILDS` | 0, no limit | Builds per team and month |
| `ALLOW_SIGNUP` | true | Set to false to accept invited people only |
| `REQUIRE_APPROVAL` | false | New accounts keep guest limits until someone approves them by email |
| `ALLOW_GUESTS` | false | Lets people design without an account |
| `GUEST_DAILY_AI_USD` | 10 | Claude spending a day for all guests on one network address |
| `GUEST_DAILY_BUILDS` | 5 | Builds a day for all guests on one network address |

On Vercel these take the prefix `SF_`.

If you host this for the public with your own key, set `MONTHLY_AI_USD_SERVER`. Daily limits hold back one network or one account, but people can use
several networks, so only the limit for everyone together caps your bill.

A running call sets aside $0.15 (brief), $0.40 (review) or $0.60 (custom case feature) until its real cost is known. Calls sent at the same time
therefore cannot pass a limit together, and the last cents of a limit may stay unused. A single call can cost more than it set aside, so treat the
limits as accurate to about a dollar.

## Why this model

Published results put Opus 5.6 at 91.4% on BenchCAD 2.1, up from 65.3% for Opus 5.5, and 82.2% on RoboDojo Sim, up from 39.4% [2]. Its default effort is
`medium`, one of five levels [3]. A benchmark score is no reason to skip validation, which is why the tool is built around checks.

## Sources

1. https://www.anthropic.com/claude/opus
2. https://www.meshy.ai/blog/claude-opus-5-6-release
3. https://platform.claude.com/docs/en/build-with-claude/effort
