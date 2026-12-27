# Extension reviewer

Reviews extensions people send to the MistWarp store, and publishes or denies them with no person involved. It uses Claude Opus 5.6 through the Claude Agent SDK. See [Extension store](https://mistwarp.org/docs/backend/extension-store/) for how it decides and how to run it.

```sh
npm ci
npm test
EXTENSION_REVIEWER_KEY=... CLAUDE_CODE_OAUTH_TOKEN=... npm start
```

`claude setup-token` makes the token, which lasts a year. An `ANTHROPIC_API_KEY` works in its place. When the plan's usage limit is reached, waiting extensions stay in the queue until it resets.
