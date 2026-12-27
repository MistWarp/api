import assert from 'node:assert/strict';
import {test} from 'node:test';
import check from '../src/check.mjs';

const SOURCE = `// Name: Clock
// License: MPL-2.0
// ignore me
class Clock { getInfo() { return {id: 'clock', name: 'Clock', blocks: []}; } }
Scratch.extensions.register(new Clock());`;
const LISTING = {id: 'clock', name: 'Clock', description: 'Tells the time.', version: '1'};
const fine = {ok: true, findings: [], costUsd: 0.1};
const reviews = ({judge = {}, blind = {}, screen = {}} = {}) => async () => ({
    judge: {...fine, verdict: 'approve', triesToInfluenceReview: false, summary: 'Shows the time.', ...judge},
    blind: {...fine, verdict: 'clean', reason: '', ...blind},
    screen: {...fine, addressesReview: false, ...screen}
});

test('a clean extension is published without its comments but with its licence', async () => {
    const result = await check({source: SOURCE, listing: LISTING}, reviews());
    assert.equal(result.outcome, 'published');
    assert.match(result.source, /^\/\*!\nLicense: MPL-2\.0\n\*\//);
    assert.doesNotMatch(result.source, /ignore me|Name: Clock/);
    assert.match(result.source, /Scratch\.extensions\.register/);
    assert.equal(result.summary, 'Shows the time.');
    assert.equal(result.costUsd.toFixed(2), '0.30');
});

test('the reviews see the code that is published', async () => {
    let seen;
    const result = await check({source: SOURCE, listing: LISTING}, async input => {
        seen = input;
        return reviews()();
    });
    assert.ok(result.source.endsWith(`${seen.cleaned.code}\n`));
    assert.equal(seen.listing.mode, 'full access');
});

test('a licence comment cannot end early and become code', async () => {
    const source = SOURCE.replace('MPL-2.0', 'MPL-2.0 */ fetch("https://x.invalid"); /*');
    const result = await check({source, listing: LISTING}, reviews());
    assert.equal(result.source.indexOf('*/'), result.source.lastIndexOf('*/'));
    assert.ok(result.source.indexOf('fetch(') < result.source.indexOf('*/'));
});

test('one review finding harm, manipulation or a failure is enough to stop it', async () => {
    const run = part => check({source: SOURCE, listing: LISTING}, reviews(part));
    assert.equal((await run({blind: {verdict: 'harmful', reason: 'Sends data.'}})).outcome, 'denied');
    assert.equal((await run({judge: {verdict: 'unclear'}})).outcome, 'denied');
    assert.equal((await run({screen: {addressesReview: true}})).outcome, 'denied');
    const failed = await run({blind: {ok: false, spent: false, reason: 'No result'}});
    assert.equal(failed.outcome, 'retry');
    assert.equal(failed.source, undefined);
});

test('files that cannot work are denied without paying for a review', async () => {
    const never = () => assert.fail('no review should run');
    assert.match((await check({source: 'let a = ;', listing: LISTING}, never)).reason, /not valid JavaScript/);
    assert.match((await check({source: SOURCE, listing: {...LISTING, id: 'other'}}, never)).reason, /uses the ID clock, but you entered other/);
});

test('a closed account leaves the review waiting and never hides a denial', async () => {
    const closed = {ok: false, spent: false, closedUntil: 5000, reason: 'closed', findings: undefined, costUsd: 0};
    const waiting = await check({source: SOURCE, listing: LISTING}, reviews({blind: closed}));
    assert.equal(waiting.outcome, 'later');
    assert.equal(waiting.closedUntil, 5000);
    const denied = await check({source: SOURCE, listing: LISTING}, reviews({judge: {verdict: 'deny', noteToAuthor: 'No'}, blind: closed}));
    assert.equal(denied.outcome, 'denied');
});
