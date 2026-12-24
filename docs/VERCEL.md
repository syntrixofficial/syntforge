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

## What to expect

An ESP32 design takes about three and a half minutes of processor time, an ATmega design less. The Hobby plan includes five hours of sandbox processor
time a month, so roughly 80 ESP32 builds. After that new builds are refused until the 1st, and the app says so. Hobby is for non-commercial use.
A sandbox ends when the person watching the build sees it finish, or at the 25-minute limit.
