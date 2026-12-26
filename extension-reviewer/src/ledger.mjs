import {readFileSync, renameSync, writeFileSync} from 'node:fs';

const DAY = 24 * 60 * 60 * 1000;

const read = path => {
    if (!path) return [];
    try {
        return JSON.parse(readFileSync(path, 'utf8'));
    } catch (error) {
        if (error.code === 'ENOENT') return [];
        throw error;
    }
};

const createLedger = ({path = null, now = Date.now} = {}) => {
    let entries = read(path);
    const recent = () => {
        entries = entries.filter(({at}) => at > now() - DAY);
        return entries;
    };
    return {
        add: (author, costUsd) => {
            recent().push({at: now(), author, costUsd});
            if (!path) return;
            writeFileSync(`${path}.new`, JSON.stringify(entries));
            renameSync(`${path}.new`, path);
        },
        spent: (author = null) => recent().filter(entry => author === null || entry.author === author)
            .reduce((sum, {costUsd}) => sum + costUsd, 0)
    };
};

export default createLedger;
