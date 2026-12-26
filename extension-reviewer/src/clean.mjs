import {generate} from '@babel/generator';
import {parse} from '@babel/parser';
import {isProse, isReadable} from './text.mjs';
import walk, {lineOf} from './walk.mjs';

const LONG_NAME = 28;

const print = ast => generate(ast, {
    comments: false, shouldPrintComment: () => false, retainLines: true, jsescOption: {minimal: true}
}).code;

const joinStrings = ast => walk(ast.program, () => {}, (node, parent, place) => {
    if (node.type !== 'BinaryExpression' || node.operator !== '+' || !place) return;
    if (node.left.type !== 'StringLiteral' || node.right.type !== 'StringLiteral') return;
    place.list[place.index] = {type: 'StringLiteral', value: node.left.value + node.right.value, loc: node.loc};
});

const decoded = value => {
    if (value.length < 12 || !/^[A-Za-z0-9+/_-]+=*$/.test(value)) return null;
    const plain = Buffer.from(value, 'base64').toString('utf8');
    return /^[\x20-\x7e\s]{8,}$/.test(plain) ? plain : null;
};

const dropDirectives = (ast, writing) => {
    ast.program.interpreter = null;
    walk(ast.program, node => {
        if (!Array.isArray(node.directives)) return;
        node.directives = node.directives.filter(directive => {
            const text = directive.value.value;
            if (text === 'use strict') return true;
            writing.push({line: lineOf(directive), kind: 'string', text});
            return false;
        });
    });
};

const clean = source => {
    const ast = parse(source, {sourceType: 'unambiguous', allowReturnOutsideFunction: true});
    const writing = (ast.comments || []).map(comment => ({line: lineOf(comment), kind: 'comment', text: comment.value.trim()}));
    if (ast.program.interpreter) writing.push({line: 1, kind: 'comment', text: ast.program.interpreter.value});
    dropDirectives(ast, writing);
    joinStrings(ast);
    const hiddenStrings = [];
    walk(ast.program, node => {
        if (node.type !== 'StringLiteral') return;
        delete node.extra;
        const plain = decoded(node.value);
        if (!plain) return;
        hiddenStrings.push({line: lineOf(node), text: plain});
        if (isReadable(plain)) writing.push({line: lineOf(node), kind: 'encoded', text: plain});
    });
    const code = print(ast);

    const names = new Map();
    let texts = 0;
    const mask = value => `[text ${++texts}, ${value.length} characters]`;
    const note = (node, text) => isReadable(text) && writing.push({line: lineOf(node), kind: 'string', text});
    walk(ast.program, node => {
        if (node.type === 'StringLiteral') {
            note(node, node.value);
            if (isProse(node.value)) node.value = mask(node.value);
        } else if (node.type === 'TemplateElement') {
            const value = node.value.cooked ?? node.value.raw;
            note(node, value);
            if (isProse(value)) {
                const masked = mask(value);
                node.value = {raw: masked, cooked: masked};
            }
        } else if (node.type === 'RegExpLiteral') {
            const value = node.pattern.replace(/\\[sbwd]|\\x20|[[\](){}+*?^$|\\]/g, ' ');
            note(node, value);
            if (isReadable(value)) {
                delete node.extra;
                node.pattern = mask(node.pattern);
            }
        } else if (node.type === 'Identifier' && node.name.length > LONG_NAME) {
            if (!names.has(node.name)) {
                names.set(node.name, `longName${names.size + 1}`);
                writing.push({line: lineOf(node), kind: 'name', text: node.name});
            }
            node.name = names.get(node.name);
        }
    });
    const blindStrings = hiddenStrings.map(entry => (isReadable(entry.text) ? {...entry, text: mask(entry.text)} : entry));
    return {code, blindCode: print(ast), writing, hiddenStrings, blindStrings};
};

export default clean;
