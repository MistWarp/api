const walk = (node, visit, leave = null, parent = null, place = null) => {
    if (!node || typeof node.type !== 'string') return;
    visit(node, parent, place);
    for (const [key, value] of Object.entries(node)) {
        if (key === 'loc' || key === 'extra' || key.endsWith('Comments')) continue;
        if (Array.isArray(value)) value.forEach((child, index) => walk(child, visit, leave, node, {list: value, index}));
        else if (value && typeof value.type === 'string') walk(value, visit, leave, node, {list: node, index: key});
    }
    if (leave) leave(node, parent, place);
};

export const lineOf = node => (node.loc ? node.loc.start.line : 0);
export default walk;
