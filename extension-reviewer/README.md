# Extension reviewer

Reviews extensions people send to the MistWarp store, and publishes or denies them with no person involved. It uses Claude Opus 5.6 through the Claude Agent SDK. See [Extension store](https://mistwarp.org/docs/backend/extension-store/) for how it decides and how to run it.

```sh
npm ci
npm test
EXTENSION_REVIEWER_KEY=... ANTHROPIC_API_KEY=... npm start
```
