import {parse} from '@babel/parser';
import walk, {lineOf} from './walk.mjs';

const MAX_BYTES = 1024 * 1024;
const HIDDEN_DIRECTION = /[\u202a-\u202e\u2066-\u2069]/;

const GLOBAL_CAPABILITIES = {
    fetch: 'network', XMLHttpRequest: 'network', WebSocket: 'network', EventSource: 'network',
    RTCPeerConnection: 'network', eval: 'runs-code', Function: 'runs-code', Worker: 'runs-code',
    importScripts: 'runs-code', localStorage: 'browser-storage', sessionStorage: 'browser-storage',
    indexedDB: 'browser-storage', caches: 'browser-storage', document: 'page', parent: 'page', top: 'page'
};

const MEMBER_CAPABILITIES = {
    sendBeacon: 'network', cookie: 'browser-storage', clipboard: 'clipboard', geolocation: 'location',
    getUserMedia: 'camera-or-microphone', getDisplayMedia: 'screen', serviceWorker: 'runs-code',
    bluetooth: 'devices', usb: 'devices', serial: 'devices', hid: 'devices', vm: 'editor-internals',
    postMessage: 'messaging'
};

const GLOBAL_OBJECTS = ['window', 'globalThis', 'self', 'Scratch'];

const CAPABILITIES = [...new Set([...Object.values(GLOBAL_CAPABILITIES), ...Object.values(MEMBER_CAPABILITIES), 'hidden-global-access'])];

const inspect = program => {
    const capabilities = {};
    const hosts = new Set();
    let registers = false;
    let requiresFullAccess = false;
    const note = (name, node) => {
        capabilities[name] ??= [];
        if (capabilities[name].length < 12) capabilities[name].push(lineOf(node));
    };
    walk(program, (node, parent) => {
        if (node.type === 'Import' || node.type === 'ImportExpression') note('runs-code', node);
        if (node.type === 'Identifier' && Object.hasOwn(GLOBAL_CAPABILITIES, node.name)) {
            const property = parent && parent.type.includes('MemberExpression') && parent.property === node && !parent.computed;
            const key = parent && (parent.type === 'ObjectProperty' || parent.type.endsWith('Method')) && parent.key === node && !parent.computed;
            if (!property && !key) note(GLOBAL_CAPABILITIES[node.name], node);
            else if (property && GLOBAL_OBJECTS.includes(parent.object.name)) note(GLOBAL_CAPABILITIES[node.name], node);
        }
        if (node.type === 'ObjectPattern') {
            for (const {key} of node.properties) {
                const name = key && (key.name ?? key.value);
                if (Object.hasOwn(GLOBAL_CAPABILITIES, name)) note(GLOBAL_CAPABILITIES[name], node);
                if (Object.hasOwn(MEMBER_CAPABILITIES, name)) note(MEMBER_CAPABILITIES[name], node);
            }
        }
        if (node.type.includes('MemberExpression')) {
            const name = node.computed ? node.property.value : node.property.name;
            if (Object.hasOwn(MEMBER_CAPABILITIES, name)) note(MEMBER_CAPABILITIES[name], node);
            if (node.computed && GLOBAL_OBJECTS.includes(node.object.name) && Object.hasOwn(GLOBAL_CAPABILITIES, name)) note(GLOBAL_CAPABILITIES[name], node);
            if (name === 'unsandboxed') requiresFullAccess = true;
            if (name === 'register') registers = true;
            if (node.computed && ['window', 'globalThis', 'self'].includes(node.object.name) && node.property.type !== 'StringLiteral') note('hidden-global-access', node);
        }
        if (node.type === 'StringLiteral' || node.type === 'TemplateElement') {
            const text = node.type === 'StringLiteral' ? node.value : node.value.raw;
            for (const match of text.matchAll(/(?:https?|wss?):\/\/([a-z0-9.-]+)/gi)) hosts.add(match[1].toLowerCase());
        }
    });
    return {registers, requiresFullAccess, capabilities, hosts: [...hosts].sort()};
};

const scan = source => {
    const bytes = Buffer.byteLength(source);
    if (bytes > MAX_BYTES) return {ok: false, reason: 'The file is larger than 1 MB.'};
    if (HIDDEN_DIRECTION.test(source)) return {ok: false, reason: 'The file contains invisible characters that change the order code is shown in.'};
    let ast;
    try {
        ast = parse(source, {sourceType: 'unambiguous', allowReturnOutsideFunction: true});
    } catch (error) {
        if (!(error instanceof SyntaxError)) throw error;
        return {ok: false, reason: `The file is not valid JavaScript: ${error.message}`};
    }
    const found = inspect(ast.program);
    if (!found.registers) return {ok: false, reason: 'The file never calls Scratch.extensions.register.'};
    const lines = source.split('\n');
    const longest = lines.reduce((most, line) => Math.max(most, line.length), 0);
    return {
        ok: true, bytes, lines: lines.length, longestLine: longest,
        looksMinified: longest > 5000 || bytes / lines.length > 200,
        ...found
    };
};

export {CAPABILITIES, inspect};
export default scan;
