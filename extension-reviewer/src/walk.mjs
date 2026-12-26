const walk = (node, visit, parent = null, place = null) => {
    if (!node || typeof node.type !== 'string') return;
    visit(node, parent, place);
    for (const [key, value] of Object.entries(node)) {
        if (key === 'loc' || key === 'extra' || key.endsWith('Comments')) continue;
        if (Array.isArray(value)) value.forEach((child, index) => walk(child, visit, node, {list: value, index}));
        else if (value && typeof value.type === 'string') walk(value, visit, node, {list: node, index: key});
    }
};

export const lineOf = node => (node.loc ? node.loc.start.line : 0);
export default walk;
