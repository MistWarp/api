import check from './check.mjs';

const DAY = 24 * 60 * 60 * 1000;

const createWorker = ({api, key, budgetUsd, fetchJson = fetch, reviewOne = check, now = Date.now, log = console.log}) => {
    let spent = [];

    const post = async (path, body) => {
        const response = await fetchJson(`${api}${path}`, {
            method: 'POST',
            headers: {'Content-Type': 'application/json', 'X-Extension-Reviewer-Key': key},
            body: JSON.stringify(body)
        });
        const answer = await response.json().catch(() => ({}));
        return {...answer, status: response.status};
    };

    const spentToday = () => {
        spent = spent.filter(({at}) => at > now() - DAY);
        return spent.reduce((sum, {costUsd}) => sum + costUsd, 0);
    };

    const takeOne = async () => {
        if (spentToday() >= budgetUsd) return 'over budget';
        const claimed = await post('/extension-reviews', {});
        if (claimed.status !== 200) throw new Error(`MistWarp answered ${claimed.status} when asked for a review`);
        const {review} = claimed;
        if (!review) return 'nothing to do';
        let result;
        try {
            result = await reviewOne(review);
        } catch (error) {
            log(`${review.listing.name} ${review.listing.version}: ${error.stack}`);
            result = {outcome: 'retry', reason: error.message, costUsd: 0};
        }
        const {costUsd, ...decision} = result;
        spent.push({at: now(), costUsd});
        const saved = await post(`/extension-reviews/${review.id}`, {claim: review.claim, ...decision});
        log(`${review.listing.name} ${review.listing.version}: ${decision.outcome}, $${costUsd.toFixed(3)}` +
            `${decision.reason ? `, ${decision.reason}` : ''}${saved.status === 200 ? '' : `, not saved (${saved.status})`}`);
        return decision.outcome;
    };

    return {takeOne, spentToday};
};

export default createWorker;
