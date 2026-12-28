import {setTimeout as sleep} from 'node:timers/promises';
import createLedger from './ledger.mjs';
import createWorker from './worker.mjs';

const {
    MISTWARP_API = 'https://api.mistwarp.org/v1', EXTENSION_REVIEWER_KEY, ANTHROPIC_API_KEY, CLAUDE_CODE_OAUTH_TOKEN,
    REVIEW_BUDGET_USD = '25', REVIEW_AUTHOR_BUDGET_USD = '8', REVIEW_LEDGER = 'spending.json'
} = process.env;
if (!EXTENSION_REVIEWER_KEY || !(ANTHROPIC_API_KEY || CLAUDE_CODE_OAUTH_TOKEN)) {
    console.error('Set EXTENSION_REVIEWER_KEY, and either CLAUDE_CODE_OAUTH_TOKEN or ANTHROPIC_API_KEY.');
    process.exit(1);
}

delete process.env.EXTENSION_REVIEWER_KEY;

const worker = createWorker({
    api: MISTWARP_API, key: EXTENSION_REVIEWER_KEY, budgetUsd: Number(REVIEW_BUDGET_USD),
    authorBudgetUsd: Number(REVIEW_AUTHOR_BUDGET_USD), ledger: createLedger({path: REVIEW_LEDGER})
});
let running = true;
for (const signal of ['SIGINT', 'SIGTERM']) process.once(signal, () => {
    running = false;
});

while (running) {
    let state;
    try {
        state = await worker.takeOne();
    } catch {
        console.error('Review worker failed');
        state = 'failed';
    }
    const wait = {'nothing to do': 20000, 'over budget': 600000, 'failed': 60000}[state] || 0;
    for (let waited = 0; running && waited < wait; waited += 1000) await sleep(1000);
}
