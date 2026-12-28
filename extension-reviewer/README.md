# Extension reviewer

Reviews extensions people send to the MistWarp store, and publishes or denies them with no person involved. It uses Claude Opus 5.6 through the Claude Agent SDK. See [Extension store](https://mistwarp.org/docs/backend/extension-store/) for how it decides and how to run it.

```sh
npm ci
npm test
EXTENSION_REVIEWER_KEY=... CLAUDE_CODE_OAUTH_TOKEN=... npm start
```

`claude setup-token` makes the token, which lasts a year. An `ANTHROPIC_API_KEY` works in its place.

To enable the optional fallback, install Codex CLI (tested with 0.180.0) on the worker's PATH. As the isolated reviewer user, sign in with ChatGPT using `CODEX_HOME=/var/lib/mistwarp-review/codex codex login --device-auth`. Set `REVIEW_CODEX_HOME` to that dedicated directory. Keep it free of skills, plugins and custom configuration. Leave API keys and custom endpoints unset.

Each pass tries Opus first. Only a confirmed plan limit can send that pass to `gpt-6.3-astra`. It receives the same instructions, fenced evidence and output schema. The worker rejects any tool use. The ledger reserves the full pass budget once the fallback passes its login check. If the fallback is disabled or fails, the queue can wait until the plan resets.
