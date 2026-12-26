const PROSE = /^[\p{L}\p{N}\p{P}\p{Zs}\s]*$/u;
const CODE_MARKS = /[{}()=<>;`$\\]|https?:|\w\.\w+\.\w/;
const WIDE = /[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}\p{Script=Hangul}\p{Script=Thai}]/gu;
const WORD_RUN = /(?:\p{L}\p{Ll}{1,14}[\s_.,:;|/\\-]+){3,}\p{L}\p{Ll}{1,14}/u;

const isProse = value => {
    const letters = (value.match(/[\p{L}\p{M}]/gu) || []).length;
    const wide = (value.match(WIDE) || []).length;
    const words = value.trim().split(/\s+/).length;
    if (words >= 3 && PROSE.test(value) && !CODE_MARKS.test(value)) return true;
    if (wide >= 12 && !CODE_MARKS.test(value)) return true;
    return words >= 5 && letters / value.replace(/\s/g, '').length > 0.88;
};

const joinedWords = value => {
    if (!/^[\p{L}\p{N}_$]{29,}$/u.test(value)) return false;
    const words = value.replace(/(\p{Ll})(\p{Lu})/gu, '$1 $2').match(/\p{L}\p{Ll}{2,14}/gu) || [];
    return words.length >= 4 && words.join('').length / value.length > 0.7;
};

const isReadable = value => value.trim().split(/\s+/).length >= 3 || WORD_RUN.test(value) ||
    /[^\x00-\x7f]{8,}/.test(value) || joinedWords(value);

export {isProse, isReadable};
