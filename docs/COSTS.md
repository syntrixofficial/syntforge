# Running costs

SyntForge is free. Running it costs whoever hosts it a server and, if switched on, Claude calls.

## Claude, per design

Estimates. No live API call has been made yet; the Account page shows real figures once you add a key. Opus 5.6 costs $4 per million input tokens and
$20 per million output tokens [1].

| Item | Assumption | Cost |
|---|---|---|
| Reading a brief, medium effort | 2,500 tokens in, 4,000 out | $0.09 |
| Design review, high effort | 10,000 in, 8,000 out | $0.20 |

Without a key, briefs are read by keyword matching, and reviews and custom case features are off. Every check still runs.

## Limits for the host

| Setting | Default | Effect |
|---|---|---|
| `MONTHLY_AI_USD` | 10 | Claude calls stop for a team that reaches this in a calendar month |
| `MONTHLY_AI_USD_SERVER` | 0, no limit | The same for all teams together |
| `MONTHLY_BUILDS` | 0, no limit | Builds per team and month |
| `ALLOW_SIGNUP` | true | Set to false to accept invited people only |

If you host this for the public with your own key, close sign-up or set `MONTHLY_AI_USD_SERVER`: anyone can create another team.

## Why this model

Published results put Opus 5.6 at 91.4% on BenchCAD 2.1, up from 65.3% for Opus 5.5, and 82.2% on RoboDojo Sim, up from 39.4% [2]. Its default effort is
`medium`, one of five levels [3]. A benchmark score is no reason to skip validation, which is why the tool is built around checks.

## Sources

1. https://www.anthropic.com/claude/opus
2. https://www.meshy.ai/blog/claude-opus-5-6-release
3. https://platform.claude.com/docs/en/build-with-claude/effort
