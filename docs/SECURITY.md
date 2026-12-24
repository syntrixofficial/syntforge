# Security

**Found a vulnerability?** Report it through GitHub's private vulnerability reporting on this repository, not in a public issue.

| Concern | Measure |
|---|---|
| One tenant reading another's designs | PostgreSQL row-level security on all tenant tables; the app role cannot bypass it; a query without a tenant returns nothing |
| Passwords and sessions | Argon2id; random session tokens stored only as SHA-256; `HttpOnly`, `Secure`, `SameSite=Lax`; removing a member ends their sessions |
| Password guessing | 10 failures per account or 50 per address in 15 minutes; equal timing for unknown accounts |
| Cross-site requests | Origin and custom header required on every change |
| Script injection | Angular escaping; strict content security policy; package files served in a sandbox |
| Customer input reaching tools | No customer text is run by a shell; names are filtered for C, SCAD and file names; tools get a minimal environment and time limits |
| Guests spending the host's Claude budget | Limits per network address (IPv6 per /64) and for everyone together; money is set aside before a call; the address is stored only as a keyed hash |
| Someone approving their own account | The approval link goes to the administrator's mailbox only, is stored as a hash, expires after 30 days and decides once; opening it changes nothing, so mail scanners cannot approve |
| Requesting an account with someone else's address | It stays on guest limits until the link sent to that address is opened and the password entered |
| OpenSCAD can read files | Generated code is refused if it contains `include`, `use`, `import`, `surface` or leaves its block, before OpenSCAD sees it |
| Instructions hidden in a brief | The brief is passed as data, the model has no tools, and its output must fit the spec schema |
| Build machines on Vercel | A fresh virtual machine per build, with the database, storage and, only when needed, the Claude key; no project-wide credentials |
| Database services that publish tables over HTTP | A migration withdraws table and function access from the public roles Supabase adds |
| History | Audit and usage tables are insert-only for the application |

## Open before production

- Password reset and two-step sign-in. Invitations return a link to copy; no email is sent.
- Email addresses are only verified when accounts need approval: the approval link has to be opened and the password entered. Open sign-up checks nothing.
- Behind a proxy, restrict uvicorn's `--forwarded-allow-ips` to that proxy, or the per-address limit can be avoided.
- Network policy for workers: allow only PostgreSQL, storage and `api.anthropic.com`.
- Backups, log retention, a data deletion process, and an external penetration test.
