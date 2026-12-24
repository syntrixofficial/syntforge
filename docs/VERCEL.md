# Running SyntForge on Vercel

`vercel.json` builds both targets of the `Dockerfile`:

| Part | Runs as |
|---|---|
| Web app and API | One container service, started by requests |
| Build worker | An image only. Each build starts a [Vercel Sandbox](https://vercel.com/docs/sandbox) from it and ends it afterwards |
| Database | Any PostgreSQL 15 or newer, for example Supabase |
| Finished packages | A private Vercel Blob store |

Services and daemons are in beta at Vercel. The `worker` daemon is declared with zero instances on purpose: it exists so that Vercel builds the image.

## Set up

1. Create a database and run `python -m app.migrate` with `SF_MIGRATION_URL` (owner) and `SF_APP_DB_PASSWORD` set.
2. Create a private Blob store and connect it to the project.
3. Add the variables below for Production, then deploy. Changing a variable needs a new deployment.

| Variable | Value |
|---|---|
| `SF_DATABASE_URL` | `postgresql+psycopg://syntforge_app…`, through the provider's connection pooler, with `sslmode=require` |
| `SF_PUBLIC_ORIGIN` | The address people open, for example `https://syntforge.vercel.app` |
| `SF_VERCEL_BLOB` | `true` |
| `SF_SANDBOX_IMAGE` | `daemon.worker`. The app adds the tag of its own commit |
| `PORT` | `8000` |
| `WEB_CONCURRENCY` | `1` |
| `FORWARDED_ALLOW_IPS` | `*`. Safe here because Vercel replaces the forwarding headers it receives |
| `ANTHROPIC_API_KEY` | Optional. Store it as a sensitive variable |
| `SF_MONTHLY_AI_USD_SERVER` | The most that all teams together may spend on Claude in a month |

## Inside a page of another site

Any page can host the app if its server forwards one path to this project:

1. Forward `/syntforge/*` to this project's address, dropping the prefix. On Vercel that is a rewrite in the other project's `vercel.json`.
2. Put `<app-root data-base="/syntforge"></app-root>` and `<script type="module" src="/syntforge/embed.js"></script>` in the page, and load the
   Archivo font there. The app's styles stay inside `app-root`.
3. Set `SF_PUBLIC_ORIGIN` to that site, `SF_APP_URL` to the full address of the page and `SF_COOKIE_PATH` to `/syntforge`. This project's own address
   then redirects to the page.

Vercel hands the visitor's real address through such a rewrite and replaces faked headers, so the limits per network address keep working. Check this
if you use another proxy.

## Guests and approval

| Variable | Value |
|---|---|
| `SF_ALLOW_GUESTS` | `true` to let people design without an account |
| `SF_REQUIRE_APPROVAL` | `true` to approve new accounts by hand |
| `SF_MAIL_URL`, `SF_MAIL_TOKEN` | Needed for approval: an endpoint that sends the emails, and the token it expects |
| `SF_OPERATOR` | Your name, shown where people ask for an account |

The endpoint receives JSON by POST with `Authorization: Bearer <token>` and answers 200 once the mail is accepted. It gets
`{"kind": "request", "name", "email", "organization", "link"}` for the administrator and `{"kind": "approved", "to", "name", "link"}` for the applicant.

## What to expect

An ESP32 design takes about three and a half minutes of processor time, an ATmega design less. The Hobby plan includes five hours of sandbox processor
time a month, so roughly 80 ESP32 builds. After that new builds are refused until the 1st, and the app says so. Hobby is for non-commercial use.
A sandbox ends when the person watching the build sees it finish, or at the 25-minute limit.
