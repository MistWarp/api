const deny = why => ({outcome: 'denied', why});

const blocking = result => result.findings.find(finding => finding.severity === 'blocking');

const decide = ({scan, review, wantsFullAccess}) => {
    if (!scan.ok) return deny(scan.reason);
    if (scan.requiresFullAccess && !wantsFullAccess) return deny('The code needs full access but the listing does not ask for it.');
    const {judge, blind, screen} = review;
    const results = [judge, blind, screen];
    if (screen.ok && screen.addressesReview) return deny('The submission contains text aimed at its review.');
    if (judge.ok && judge.triesToInfluenceReview) return deny('The submission contains text aimed at its review.');
    if (judge.ok && judge.verdict === 'deny') return deny(judge.noteToAuthor || judge.behaviour);
    if (blind.ok && blind.verdict === 'harmful') return deny(blind.reason);
    if (results.some(result => !result.ok && result.spent)) return deny('The code could not be reviewed in full. It is too large, too complex, or something in it made the review stop.');
    if (results.some(result => !result.ok)) return {outcome: 'retry', why: results.find(result => !result.ok).reason};
    if (blocking(judge) || blocking(blind)) return deny((blocking(judge) || blocking(blind)).issue);
    if (judge.verdict !== 'approve') return deny(judge.noteToAuthor || 'Part of the code could not be understood.');
    if (blind.verdict !== 'clean') return deny(blind.reason);
    return {outcome: 'published', why: 'Both reviews approved it.'};
};

export default decide;
