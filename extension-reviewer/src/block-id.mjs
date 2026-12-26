import walk from './walk.mjs';

const nameOf = key => (key ? key.name ?? key.value : null);
const textOf = node => {
    if (!node) return null;
    if (node.type === 'StringLiteral') return node.value;
    if (node.type === 'TemplateLiteral' && node.quasis.length === 1) return node.quasis[0].value.cooked;
    return null;
};

const blockIds = program => {
    const constants = new Map();
    const methods = [];
    walk(program, node => {
        if (node.type === 'VariableDeclarator' && node.id.type === 'Identifier' && textOf(node.init) !== null) {
            constants.set(node.id.name, constants.has(node.id.name) ? null : textOf(node.init));
        }
        if (['ClassMethod', 'ObjectMethod'].includes(node.type) && nameOf(node.key) === 'getInfo') methods.push(node.body);
        if (['ObjectProperty', 'ClassProperty'].includes(node.type) && nameOf(node.key) === 'getInfo') methods.push(node.value);
        if (node.type === 'AssignmentExpression' && node.left.type === 'MemberExpression' &&
            nameOf(node.left.property) === 'getInfo') methods.push(node.right);
    });
    const found = new Set();
    const read = node => {
        const id = node.type === 'Identifier' ? constants.get(node.name) ?? null : textOf(node);
        if (id !== null) found.add(id);
    };
    for (const method of methods) {
        let depth = 0;
        walk(method, node => {
            if (node.type !== 'ObjectExpression') return;
            if (depth++ > 0) return;
            const property = node.properties.find(entry => entry.type === 'ObjectProperty' && nameOf(entry.key) === 'id');
            if (property) read(property.value);
        }, node => {
            if (node.type === 'ObjectExpression') depth--;
        });
    }
    return [...found];
};

export default blockIds;
