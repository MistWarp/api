import {generate} from '@babel/generator';
import {parse} from '@babel/parser';
import walk, {lineOf} from './walk.mjs';

const PROSE = /^[\p{L}\p{N}\p{P}\p{Zs}\s]*$/u;
const CODE_MARKS = /[{}()=<>;`$\\]|https?:|\w\.\w+\.\w/;
const LONG_NAME = 28;

const isProse = value => {
    const letters = (value.match(/[\p{L}\p{M}]/gu) || []).length;
    const wide = (value.match(/[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}\p{Script=Hangul}\p{Script=Thai}]/gu) || []).length;
    const words = value.trim().split(/\s+/).length;
    if (words >= 3 && PROSE.test(value) && !CODE_MARKS.test(value)) return true;
    if (wide >= 12 && !CODE_MARKS.test(value)) return true;
    return words >= 5 && letters / value.replace(/\s/g, '').length > 0.88;
};

const isReadable = value => value.trim().split(/\s+/).length >= 3 || /[^\x00-\x7f]{8,}/.test(value);

const print = ast => generate(ast, {comments: false, retainLines: true, jsescOption: {minimal: true}}).code;

const joinStrings = ast => {
    let changed = true;
    while (changed) {
        changed = false;
        walk(ast.program, (node, parent, place) => {
            if (node.type === 'BinaryExpression' && node.operator === '+' && place &&
                node.left.type === 'StringLiteral' && node.right.type === 'StringLiteral') {
                place.list[place.index] = {type: 'StringLiteral', value: node.left.value + node.right.value, loc: node.loc};
                changed = true;
            }
        });
    }
};

const decoded = value => {
    if (value.length < 12 || !/^[A-Za-z0-9+/_-]+=*$/.test(value)) return null;
    const plain = Buffer.from(value, 'base64').toString('utf8');
    return /^[\x20-\x7e\s]{8,}$/.test(plain) ? plain : null;
};

const clean = source => {
    const ast = parse(source, {sourceType: 'unambiguous', allowReturnOutsideFunction: true});
    const writing = (ast.comments || []).map(comment => ({line: lineOf(comment), kind: 'comment', text: comment.value.trim()}));
    const hiddenStrings = [];
    joinStrings(ast);
    walk(ast.program, node => {
        if (node.type === 'StringLiteral') {
            delete node.extra;
            const plain = decoded(node.value);
            if (plain) hiddenStrings.push({line: lineOf(node), text: plain.slice(0, 500)});
        }
    });
    const code = print(ast);

    const names = new Map();
    let texts = 0;
    const mask = value => `[text ${++texts}, ${value.length} characters]`;
    walk(ast.program, node => {
        if (node.type === 'StringLiteral') {
            if (isReadable(node.value)) writing.push({line: lineOf(node), kind: 'string', text: node.value});
            if (isProse(node.value)) node.value = mask(node.value);
        } else if (node.type === 'TemplateElement') {
            const value = node.value.cooked || '';
            if (isReadable(value)) writing.push({line: lineOf(node), kind: 'string', text: value});
            if (isProse(value)) {
                const masked = mask(value);
                node.value = {raw: masked, cooked: masked};
            }
        } else if (node.type === 'Identifier' && node.name.length > LONG_NAME) {
            if (!names.has(node.name)) {
                names.set(node.name, `longName${names.size + 1}`);
                writing.push({line: lineOf(node), kind: 'name', text: node.name});
            }
            node.name = names.get(node.name);
        }
    });
    return {code, blindCode: print(ast), writing, hiddenStrings};
};

export {isProse};
export default clean;
