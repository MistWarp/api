import {parse} from '@babel/parser';
import blockIds from './block-id.mjs';
import clean from './clean.mjs';
import scan, {inspect} from './scan.mjs';

const MAX_CODE = 1024 * 1024;
const MAX_WRITING = 600000;

const cleanedCode = source => {
    try {
        return clean(source).code;
    } catch {
        return null;
    }
};

const prepare = ({source, previous, id}) => {
    const scanned = scan(source);
    if (!scanned.ok) return {denied: scanned.reason};
    const cleaned = clean(source);
    if (cleaned.code.length > MAX_CODE) return {denied: 'The code is nested too deeply to review. Send the file as you wrote it, not minified.'};
    const ast = parse(cleaned.code, {sourceType: 'unambiguous', allowReturnOutsideFunction: true});
    const ids = blockIds(ast);
    if (!ids.length || ids.includes(null)) return {denied: `getInfo() has to return an object with its id written out, like {id: '${id}', ...}, so it can be compared with the ID you entered.`};
    const other = ids.find(found => found !== id);
    if (other) return {denied: `The code uses the ID ${String(other).slice(0, 60)}, but you entered ${id}. They have to match.`};
    if (cleaned.writing.reduce((sum, {text}) => sum + text.length, 0) > MAX_WRITING) {
        return {denied: 'The file holds too much text to check. Move large texts out of the code.'};
    }
    return {scan: {...scanned, ...inspect(ast.program)}, cleaned, previous: previous ? cleanedCode(previous) : null};
};

export default prepare;
