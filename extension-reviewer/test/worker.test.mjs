import assert from 'node:assert/strict';
import {mkdtempSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {test} from 'node:test';
import createLedger from '../src/ledger.mjs';
import createWorker from '../src/worker.mjs';

const REVIEW = {id: 'x1', author: 'u_1', claim: 'c1', source: 'code', previous: '', listing: {id: 'clock', name: 'Clock', version: '1'}};

const setup = ({queue = [REVIEW], reviewOne, budgetUsd = 25, claimStatus = 200} = {}) => {
    const sent = [];
    const lines = [];
    const clock = {time: 1000};
    const worker = createWorker({
        api: 'https://api.example/v1', key: 'secret', budgetUsd, reviewOne, ledger: createLedger({now: () => clock.time}), now: () => clock.time,
        log: line => lines.push(line),
        fetchJson: async (url, {headers, body}) => {
            sent.push({url, key: headers['X-Extension-Reviewer-Key'], body: JSON.parse(body)});
            const claiming = url.endsWith('/extension-reviews');
            return {status: claiming ? claimStatus : 200, json: async () => (claiming ? {review: queue.shift() || null} : {ok: true, status: 'published'})};
        }
    });
    return {worker, sent, clock, lines};
};

test('a review is claimed, decided and sent back with its claim', async () => {
    const {worker, sent, lines} = setup({reviewOne: async () => ({outcome: 'published', source: 'clean', costUsd: 0.2})});
    assert.equal(await worker.takeOne(), 'published');
    assert.deepEqual(sent[1], {url: 'https://api.example/v1/extension-reviews/x1', key: 'secret',
        body: {claim: 'c1', outcome: 'published', source: 'clean'}});
    assert.deepEqual(lines, ['Review published, $0.200']);
    assert.equal(await worker.takeOne(), 'nothing to do');
});

test('a review that crashes is tried again later, never published', async () => {
    const {worker, sent} = setup({reviewOne: async () => {
        throw new Error('out of credit');
    }});
    assert.equal(await worker.takeOne(), 'retry');
    assert.deepEqual(sent[1].body, {claim: 'c1', outcome: 'retry', reason: 'Review unavailable'});
});

test('reviews stop at the daily budget and start again a day later', async () => {
    const {worker, sent, clock} = setup({queue: [REVIEW, REVIEW], budgetUsd: 5, reviewOne: async () => ({outcome: 'denied', reason: 'No', costUsd: 6})});
    await worker.takeOne();
    assert.equal(await worker.takeOne(), 'over budget');
    assert.equal(sent.length, 2);
    clock.time += 24 * 60 * 60 * 1000 + 1;
    assert.equal(await worker.takeOne(), 'denied');
});

test('an answer that is not a queue is an error', async () => {
    await assert.rejects(setup({claimStatus: 401}).worker.takeOne(), /401/);
});

test('one author cannot use up the budget of everyone else', async () => {
    const other = {...REVIEW, id: 'x2', author: 'u_2'};
    const {worker, sent} = setup({queue: [REVIEW, REVIEW, other], reviewOne: async () => ({outcome: 'denied', reason: 'No', costUsd: 9})});
    assert.equal(await worker.takeOne(), 'denied');
    assert.equal(await worker.takeOne(), 'later');
    assert.equal(sent[3].body.outcome, 'later');
    assert.equal(await worker.takeOne(), 'denied');
});

test('spending survives a restart', () => {
    const path = join(mkdtempSync(join(tmpdir(), 'ledger-')), 'spending.json');
    createLedger({path}).add('u_1', 3);
    assert.equal(createLedger({path}).spent(), 3);
    assert.equal(createLedger({path}).spent('u_2'), 0);
});

test('a closed usage limit holds the queue until it resets', async () => {
    const {worker, sent, clock} = setup({queue: [REVIEW, REVIEW], reviewOne: async () => (
        {outcome: 'later', reason: 'The usage limit is reached', costUsd: 0, closedUntil: 5000}
    )});
    assert.equal(await worker.takeOne(), 'later');
    assert.equal(sent[1].body.closedUntil, undefined);
    assert.equal(await worker.takeOne(), 'over budget');
    assert.equal(sent.length, 2);
    clock.time = 5000;
    assert.equal(await worker.takeOne(), 'later');
});
