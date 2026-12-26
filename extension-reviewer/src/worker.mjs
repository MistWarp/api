import {setTimeout as sleep} from 'node:timers/promises';
import check from './check.mjs';
import createLedger from './ledger.mjs';

const createWorker = ({
    api, key, budgetUsd, authorBudgetUsd = 8, ledger = createLedger(), fetchJson = fetch, reviewOne = check, log = console.log,
    pause = sleep, now = Date.now
}) => {
    let closedUntil = 0;

    const post = async (path, body) => {
        const response = await fetchJson(`${api}${path}`, {
            method: 'POST',
            headers: {'Content-Type': 'application/json', 'X-Extension-Reviewer-Key': key},
            body: JSON.stringify(body)
        });
        const answer = await response.json().catch(() => ({}));
        return {...answer, status: response.status};
    };

    const decide = async review => {
        if (ledger.spent(review.author) >= authorBudgetUsd) {
            return {outcome: 'later', reason: 'This author used up their review budget for today.', costUsd: 0};
        }
        try {
            return await reviewOne(review);
        } catch (error) {
            log(`${review.listing.name} ${review.listing.version}: ${error.stack}`);
            return {outcome: 'retry', reason: error.message, costUsd: 0};
        }
    };

    const save = async (path, body) => {
        for (let attempt = 1; ; attempt++) {
            const saved = await post(path, body).catch(error => ({status: 0, error}));
            if ((saved.status && saved.status < 500) || attempt === 4) return saved;
            await pause(attempt * 5000);
        }
    };

    const takeOne = async () => {
        if (ledger.spent() >= budgetUsd) return 'over budget';
        if (now() < closedUntil) return 'over budget';
        const claimed = await post('/extension-reviews', {});
        if (claimed.status !== 200) throw new Error(`MistWarp answered ${claimed.status} when asked for a review`);
        const {review} = claimed;
        if (!review) return 'nothing to do';
        const {costUsd, closedUntil: until = 0, ...decision} = await decide(review);
        closedUntil = until;
        if (costUsd) ledger.add(review.author, costUsd);
        const saved = await save(`/extension-reviews/${review.id}`, {claim: review.claim, ...decision});
        log(`${review.listing.name} ${review.listing.version}: ${decision.outcome}, $${costUsd.toFixed(3)}` +
            `${decision.reason ? `, ${decision.reason}` : ''}${saved.status === 200 ? '' : `, not saved (${saved.status})`}`);
        return decision.outcome;
    };

    return {takeOne};
};

export default createWorker;
