import decide from './decide.mjs';
import prepareSafely from './prepare-safely.mjs';
import reviewCode from './review.mjs';

const NOTICE = /licen[cs]e|copyright|\(c\)|©|spdx/i;
const MAX_NOTICE = 20000;

const withNotices = ({code, writing}) => {
    const notices = writing.filter(({kind, text}) => kind === 'comment' && NOTICE.test(text))
        .map(({text}) => text)
        .join('\n')
        .slice(0, MAX_NOTICE)
        .replaceAll('*/', '* /');
    return notices ? `/*!\n${notices}\n*/\n${code}\n` : `${code}\n`;
};

const check = async ({source, previous, listing}, review = reviewCode) => {
    const prepared = await prepareSafely({source, previous, id: listing.id});
    if (prepared.denied) return {outcome: 'denied', reason: prepared.denied, costUsd: 0};
    const {scan, cleaned} = prepared;
    const reviewed = await review({
        listing: {...listing, mode: 'full access'}, cleaned, scan, previous: prepared.previous
    });
    const {outcome: decided, why} = decide({scan, review: reviewed, wantsFullAccess: true});
    const costUsd = Object.values(reviewed).reduce((sum, part) => sum + (part.costUsd || 0), 0);
    const closedUntil = Math.max(...Object.values(reviewed).map(part => (part.ok ? 0 : part.closedUntil || 0)));
    const outcome = decided === 'retry' && closedUntil ? 'later' : decided;
    const permissions = [...new Set([...Object.keys(scan.capabilities), ...(reviewed.judge.permissions || [])])];
    const answer = {outcome, reason: outcome === 'published' ? '' : why, costUsd, review: {
        judge: reviewed.judge.verdict || reviewed.judge.reason,
        blind: reviewed.blind.verdict || reviewed.blind.reason,
        aimedAtReview: Boolean(reviewed.screen.addressesReview || reviewed.judge.triesToInfluenceReview),
        capabilities: Object.keys(scan.capabilities),
        costUsd
    }};
    if (outcome === 'later') answer.closedUntil = closedUntil;
    if (outcome === 'published') Object.assign(answer, {source: withNotices(cleaned), summary: reviewed.judge.summary, permissions});
    return answer;
};

export {withNotices};
export default check;
