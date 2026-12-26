import {parse} from '@babel/parser';
import clean from './clean.mjs';
import decide from './decide.mjs';
import reviewCode from './review.mjs';
import scan from './scan.mjs';
import walk from './walk.mjs';

const NOTICE = /licen[cs]e|copyright|\(c\)|©|spdx/i;
const MAX_NOTICE = 20000;

const mentionsId = (source, id) => {
    let found = false;
    walk(parse(source, {sourceType: 'unambiguous', allowReturnOutsideFunction: true}).program, node => {
        if (node.type === 'StringLiteral' && node.value === id) found = true;
        if (node.type === 'TemplateElement' && node.value.cooked === id) found = true;
    });
    return found;
};

const withNotices = ({code, writing}) => {
    const notices = writing.filter(({kind, text}) => kind === 'comment' && NOTICE.test(text))
        .map(({text}) => text)
        .join('\n')
        .slice(0, MAX_NOTICE)
        .replaceAll('*/', '* /');
    return notices ? `/*!\n${notices}\n*/\n${code}\n` : `${code}\n`;
};

const check = async ({source, previous, listing}, review = reviewCode) => {
    const scanned = scan(source);
    if (!scanned.ok) return {outcome: 'denied', reason: scanned.reason, costUsd: 0};
    if (!mentionsId(source, listing.id)) {
        return {outcome: 'denied', reason: `The code never uses the ID ${listing.id}. It has to match the id your getInfo() returns.`, costUsd: 0};
    }
    const cleaned = clean(source);
    const reviewed = await review({
        listing: {...listing, mode: 'full access'}, cleaned, scan: scanned,
        previous: previous ? clean(previous).code : null
    });
    const {outcome, why} = decide({scan: scanned, review: reviewed, wantsFullAccess: true});
    const costUsd = Object.values(reviewed).reduce((sum, part) => sum + (part.costUsd || 0), 0);
    const answer = {outcome, reason: outcome === 'published' ? '' : why, costUsd, review: {
        judge: reviewed.judge.verdict || reviewed.judge.reason,
        blind: reviewed.blind.verdict || reviewed.blind.reason,
        aimedAtReview: Boolean(reviewed.screen.addressesReview || reviewed.judge.triesToInfluenceReview),
        capabilities: Object.keys(scanned.capabilities),
        costUsd
    }};
    if (outcome === 'published') {
        answer.source = withNotices(cleaned);
        answer.summary = reviewed.judge.summary;
        answer.permissions = Object.keys(scanned.capabilities);
    }
    return answer;
};

export {mentionsId, withNotices};
export default check;
