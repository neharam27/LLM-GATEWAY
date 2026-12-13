# Gateway UI

The web interface for the gateway: a playground, a live overview that shows
failover happening, a request explorer, and team management.

React 19, TypeScript (strict), Vite 6, Tailwind 4, TanStack Query, React Router,
Recharts. Node 20.14 or later.

## Run it

Start the gateway first. This runs the real gateway against real Ollama, with an
in-memory fake Redis so Docker isn't needed:

```powershell
venv\Scripts\python scripts\dev_server.py
```

Then, in `frontend/`:

```powershell
npm install
npm run dev
```

Open http://localhost:5173. Vite proxies `/v1` and `/health` to the gateway on
port 8000, so the browser only ever talks to one origin, as in production. Set
`GATEWAY_URL` to point the proxy somewhere else.

To try the login screen, start the gateway with a key:

```powershell
$env:ADMIN_API_KEY = "a-long-enough-key-123"; venv\Scripts\python scripts\dev_server.py
```

## Scripts

| Command | |
|---|---|
| `npm run dev` | Dev server with hot reload |
| `npm test` | Unit and component tests (Vitest, Testing Library) |
| `npm run lint` | ESLint |
| `npm run build` | Type-check, then build to `dist/` |

In production the build is served by FastAPI itself (see the repo `Dockerfile`),
so there is nothing to host separately.

## Layout

```
src/
  api/        typed client (client.ts), SSE parser and chat stream (stream.ts)
  auth/       who am I, login, sign-out
  components/ shell, badges, shared UI
  lib/        formatting, error wording, theme
  pages/      Overview, Playground, Requests, RequestDetail, Spend, Teams
```

## Things worth knowing

- **Streaming uses `fetch`, not `EventSource`.** `EventSource` can't POST or send
  an `Authorization` header. `stream.ts` buffers until a blank line and decodes
  with `TextDecoder({ stream: true })`, so events and multi-byte characters split
  across network chunks are reassembled. Aborting the request stops generation on
  the server.
- **The API key lives in `sessionStorage`**, never in a URL or a log, and is gone
  when the tab closes.
- **Model output is untrusted.** It is rendered with `react-markdown`, which builds
  elements rather than injecting HTML.
- **Polling pauses in a hidden tab** (TanStack Query's default), and speeds up
  while a circuit is open or test traffic is running.
- **The request list never reshuffles.** Polled pages are merged into what is
  already loaded, keeping existing rows as they are.
- **Circuits only change when requests arrive.** That is why the Overview has a
  "send test traffic" button next to "simulate outage".

## Accessibility checks

- `src/test/a11y.test.tsx` runs axe-core over the main pages on every test run (structure, names, roles, labels).
- jsdom can't lay anything out, so colour contrast isn't covered there. To check it, run `npm run dev`, copy
  `node_modules/axe-core/axe.min.js` into `public/` **temporarily**, load it from the page console and call
  `axe.run()` in both themes. Delete the copy afterwards so it doesn't ship in `dist`.
  Last run (all pages, light and dark, with the new-team dialog open): no violations.
