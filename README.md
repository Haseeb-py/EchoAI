This is a [Next.js](https://nextjs.org) project bootstrapped with [`create-next-app`](https://nextjs.org/docs/app/api-reference/cli/create-next-app).

## Getting Started

Double-click `Start-EchoAI.bat` on Windows, or run the full local stack from a terminal:

```bash
npm run dev
```

The default is a persistent local workspace seeded with 540 synthetic calls and six campaigns. The Windows launcher opens the public [EchoAI homepage](http://127.0.0.1:3000/). Choose **Operator Login** and use your usual local credentials, such as `admin@echoai.com` / `AdminPass123`. The admin, supervisor, and agent use the same database, with their normal role permissions. The demo does not modify the regular database or use cloud voice or AI.

For a live demonstration with the same populated local demo database, double-click `Start-EchoAI-Live-Demo.bat` or run `Start-EchoAI.bat --demo-live`. Configure Groq, Deepgram and LiveKit in the backend and VoicePipeline `.env` files (or inherited environment); LiveKit settings must refer to the same project in both. Live voice and AI usage can incur provider charges; previously queued post-call jobs may also make provider requests after startup. This is a local development launcher, not a public deployment. Stop the other launcher first because both use the same local ports. The default offline launcher remains available.

To work with the regular configured database instead, run `npm run dev -- --workspace` or `Start-EchoAI.bat --workspace`.

If you only want the frontend, run `npm run dev:frontend`.

For terminal launches, open the homepage URL printed by the launcher.

You can start editing the page by modifying `app/page.tsx`. The page auto-updates as you edit the file.

This project uses [`next/font`](https://nextjs.org/docs/app/building-your-application/optimizing/fonts) to automatically optimize and load [Geist](https://vercel.com/font), a new font family for Vercel.

## Learn More

To learn more about Next.js, take a look at the following resources:

- [Next.js Documentation](https://nextjs.org/docs) - learn about Next.js features and API.
- [Learn Next.js](https://nextjs.org/learn) - an interactive Next.js tutorial.

You can check out [the Next.js GitHub repository](https://github.com/vercel/next.js) - your feedback and contributions are welcome!

## Deploy on Vercel

The easiest way to deploy your Next.js app is to use the [Vercel Platform](https://vercel.com/new?utm_medium=default-template&filter=next.js&utm_source=create-next-app&utm_campaign=create-next-app-readme) from the creators of Next.js.

Check out our [Next.js deployment documentation](https://nextjs.org/docs/app/building-your-application/deploying) for more details.
