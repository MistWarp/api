import traverseModule from '@babel/traverse';

const traverse = traverseModule.default || traverseModule;
const UNREADABLE = null;
const MAX_STEPS = 5;

const textOf = node => {
    if (node && node.type === 'StringLiteral') return node.value;
    if (node && node.type === 'TemplateLiteral' && node.quasis.length === 1) return node.quasis[0].value.cooked;
    return null;
};
const nameOf = ({computed, key, property}) => {
    const node = key || property;
    return !computed && node.type === 'Identifier' ? node.name : textOf(node);
};

const keepsId = path => {
    const {parentPath: parent} = path;
    if (parent.isReturnStatement()) return true;
    if (!parent.isMemberExpression() || path.key !== 'object') return false;
    const name = nameOf(parent.node);
    return name !== null && (name !== 'id' || !(parent.parentPath.isAssignmentExpression() && parent.key === 'left'));
};

const valueOf = (path, steps = 0) => {
    if (!path || !path.node || steps > MAX_STEPS) return null;
    if (path.isParenthesizedExpression()) return valueOf(path.get('expression'), steps);
    if (!path.isIdentifier()) return path;
    const binding = path.scope.getBinding(path.node.name);
    if (!binding || !binding.constant) return null;
    if (binding.path.isFunctionDeclaration()) return binding.path;
    if (!binding.path.isVariableDeclarator() || !binding.path.get('id').isIdentifier()) return null;
    const value = valueOf(binding.path.get('init'), steps + 1);
    return value && value.isObjectExpression() && !binding.referencePaths.every(keepsId) ? null : value;
};

const idOf = object => {
    const properties = object.get('properties');
    const at = properties.findIndex(({node}) => node.type !== 'SpreadElement' && nameOf(node) === 'id');
    const unclear = properties.some(({node}, index) => (
        node.type === 'SpreadElement' ? index > at : nameOf(node) === null || (index !== at && nameOf(node) === 'id')
    ));
    if (unclear) return UNREADABLE;
    if (at === -1) return undefined;
    const value = properties[at].isObjectProperty() && valueOf(properties[at].get('value'));
    return value ? textOf(value.node) : UNREADABLE;
};

const returnedBy = method => {
    const body = method.get('body');
    if (!body.isBlockStatement()) return [body];
    const results = [];
    body.traverse({
        Function: path => path.skip(),
        ReturnStatement: path => {
            results.push(path.get('argument'));
        }
    });
    return results;
};

const idsFrom = (method, steps = 0) => {
    if (!method || !method.isFunction() || steps > MAX_STEPS) return [UNREADABLE];
    return returnedBy(method).flatMap(path => {
        const value = valueOf(path);
        if (value && value.isCallExpression()) return idsFrom(valueOf(value.get('callee')), steps + 1);
        return value && value.isObjectExpression() ? [idOf(value)] : [UNREADABLE];
    });
};

const blockIds = ast => {
    const found = [];
    const add = path => found.push(...idsFrom(path));
    traverse(ast, {
        Method: path => {
            if (nameOf(path.node) === 'getInfo') add(path);
        },
        Property: path => {
            if (nameOf(path.node) === 'getInfo' && !path.parentPath.isObjectPattern()) add(valueOf(path.get('value')));
        },
        AssignmentExpression: path => {
            if (path.get('left').isMemberExpression() && nameOf(path.node.left) === 'getInfo') add(valueOf(path.get('right')));
        }
    });
    return [...new Set(found)].filter(id => id !== undefined);
};

export default blockIds;
