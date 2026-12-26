import {generate} from '@babel/generator';
import {parse} from '@babel/parser';
import {decodings, isProse, shownText} from './text.mjs';
import walk, {lineOf} from './walk.mjs';

const LONG_NAME = 28;
const GAP = ' ';

const print = ast => generate(ast, {
    comments: false, shouldPrintComment: () => false, retainLines: true, jsescOption: {minimal: true}
}).code;

const isText = node => node.type === 'StringLiteral';
const literal = (left, right, loc) => ({type: 'StringLiteral', value: left.value + right.value, loc});

const joinStrings = ast => walk(ast.program, () => {}, (node, parent, place) => {
    if (node.type !== 'BinaryExpression' || node.operator !== '+' || !place || !isText(node.right)) return;
    if (isText(node.left)) {
        place.list[place.index] = literal(node.left, node.right, node.loc);
    } else if (node.left.type === 'BinaryExpression' && node.left.operator === '+' && isText(node.left.right)) {
        node.right = literal(node.left.right, node.right, node.left.right.loc);
        node.left = node.left.left;
    }
});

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

const partText = part => part.value.cooked ?? part.value.raw;
const plainPattern = pattern => pattern.replace(/\\x20|\\[sbwd]|[[\](){}+*?^$|\\]/g, ' ');

const readTexts = (ast, writing) => {
    const hiddenStrings = [];
    const names = new Set();
    const seen = new Set();
    const note = (node, text) => {
        if (!text.trim() || seen.has(text)) return;
        seen.add(text);
        writing.push({line: lineOf(node), kind: 'string', text: shownText(text)});
        for (const plain of decodings(text)) {
            hiddenStrings.push({line: lineOf(node), text: plain});
            writing.push({line: lineOf(node), kind: 'encoded', text: plain});
        }
    };
    walk(ast.program, node => {
        if (isText(node)) {
            delete node.extra;
            note(node, node.value);
        } else if (node.type === 'TemplateLiteral') note(node, node.quasis.map(partText).join(GAP));
        else if (node.type === 'RegExpLiteral') note(node, plainPattern(node.pattern));
        else if (node.type === 'Identifier') names.add(node.name);
    });
    writing.push({line: 0, kind: 'names', text: [...names].join(GAP)});
    return hiddenStrings;
};

const makeMask = () => {
    let texts = 0;
    return value => `[text ${++texts}, ${value.length} characters]`;
};

const maskTexts = (ast, mask) => {
    const names = new Map();
    walk(ast.program, node => {
        if (isText(node)) {
            if (isProse(node.value)) node.value = mask(node.value);
        } else if (node.type === 'TemplateLiteral') {
            const whole = isProse(node.quasis.map(partText).join(GAP));
            for (const part of node.quasis) {
                const value = partText(part);
                if (!value.trim() || !(whole || isProse(value))) continue;
                const masked = mask(value);
                part.value = {raw: masked, cooked: masked};
            }
        } else if (node.type === 'RegExpLiteral') {
            if (!isProse(plainPattern(node.pattern))) return;
            delete node.extra;
            node.pattern = mask(node.pattern);
        } else if (node.type === 'Identifier' && node.name.length > LONG_NAME) {
            if (!names.has(node.name)) names.set(node.name, `longName${names.size + 1}`);
            node.name = names.get(node.name);
        }
    });
};

const clean = source => {
    const ast = parse(source, {sourceType: 'unambiguous', allowReturnOutsideFunction: true});
    const writing = (ast.comments || []).map(comment => ({line: lineOf(comment), kind: 'comment', text: comment.value.trim()}));
    if (ast.program.interpreter) writing.push({line: 1, kind: 'comment', text: ast.program.interpreter.value});
    dropDirectives(ast, writing);
    joinStrings(ast);
    const hiddenStrings = readTexts(ast, writing);
    const code = print(ast);
    const mask = makeMask();
    maskTexts(ast, mask);
    const blindStrings = hiddenStrings.map(entry => (isProse(entry.text) ? {...entry, text: mask(entry.text)} : entry));
    return {code, blindCode: print(ast), writing, hiddenStrings, blindStrings};
};

export default clean;
