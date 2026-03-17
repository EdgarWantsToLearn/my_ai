This is a [Next.js](https://nextjs.org) frontend for the AI agent backend.

## Getting Started

Install dependencies:

```bash
npm ci
```

Run the development server:

```bash
npm run dev
```

Open [http://localhost:3000](http://localhost:3000).

## Environment

Use `NEXT_PUBLIC_WS_URL` to point the frontend to the backend WebSocket endpoint.

Example:

```bash
NEXT_PUBLIC_WS_URL=ws://127.0.0.1:8001/ws
```

If omitted, the app uses smart fallback: in dev on `:3000`, it targets `ws://<same-host>:8001/ws`; otherwise it uses `<current-origin>/ws`.

## Quality Checks

```bash
npm run lint
npm run test:run
npm run build
```

