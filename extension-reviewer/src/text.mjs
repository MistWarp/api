const PROSE = /^[\p{L}\p{N}\p{P}\p{Zs}\s]*$/u;
const ADDRESS = /https?:|wss?:|\w\.\w+\.\w/;
const CODE_MARKS = /[{}()<>;`$\\]/;
const WIDE = /[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}\p{Script=Hangul}\p{Script=Thai}]/gu;
const BLOB = /^[A-Za-z0-9+/_=,;:.-]{400,}$/;
const CAMEL_RUN = /(?:\p{Lu}?\p{Ll}{2,14}){0,3}(?:\p{Lu}\p{Ll}{2,14}){4,}/gu;

const wordsOf = value => value.match(/[\p{L}\p{M}]{2,}/gu) || [];

const isProse = value => {
    if (ADDRESS.test(value)) return false;
    const letters = (value.match(/[\p{L}\p{M}]/gu) || []).length;
    const wide = (value.match(WIDE) || []).length;
    const spaced = value.trim().split(/\s+/).length;
    if (spaced >= 5 && letters / value.replace(/\s/g, '').length > 0.88) return true;
    if (CODE_MARKS.test(value)) return false;
    if (spaced >= 3 && !value.includes('=') && PROSE.test(value)) return true;
    return wide >= 12 || (wordsOf(value).length >= 4 && letters / value.length > 0.6);
};

const readable = plain => {
    const shown = (plain.match(/[\p{L}\p{M}\p{N}\p{P}\p{S}\s]/gu) || []).length;
    return wordsOf(plain).length > 0 && shown / [...plain].length > 0.85 && !/[\u0000-\u0008]/.test(plain);
};

const decodeOnce = value => {
    const text = value.trim();
    if (text.length < 12) return null;
    let plain = null;
    if (/^(?:[0-9a-f]{2}[\s:,]?)+$/i.test(text)) plain = Buffer.from(text.replace(/[^0-9a-f]/gi, ''), 'hex').toString('utf8');
    else if (/^[A-Za-z0-9+/_\s-]+=*$/.test(text)) plain = Buffer.from(text, 'base64').toString('utf8');
    else if (/%[0-9a-f]{2}/i.test(text)) {
        try {
            plain = decodeURIComponent(text);
        } catch {
            plain = null;
        }
    }
    return plain && plain !== text ? plain : null;
};

const decodings = value => {
    const found = [];
    let current = value;
    for (let layer = 0; layer < 5; layer++) {
        current = decodeOnce(current);
        if (!current) break;
        if (readable(current)) found.push(current);
    }
    return found;
};

const shownText = value => {
    const payload = value.replace(/^data:[^,]{0,100},/, '');
    if (!BLOB.test(payload) || wordsOf(payload.replace(/[_.,:;=-]+/g, ' ')).some(word => word.length > 60 && !/\d/.test(word))) return value;
    if ((payload.match(/[_.,:;-]/g) || []).length / payload.length > 0.02) return value;
    const inside = Buffer.from(payload, 'base64').toString('utf8').match(/[\p{L}\p{M}\p{N}\p{P} ]{16,}/gu) || [];
    return [`[${payload.length} characters of data]`, ...(payload.match(CAMEL_RUN) || []), ...inside].join('\n');
};

export {decodings, isProse, shownText};
