import {execFile} from 'node:child_process';
import {mkdtemp, rm, writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';

export class LoginUnavailable extends Error {}

const MODEL = 'gpt-6.3-astra';
const disabled = ['shell_tool', 'unified_exec', 'apps', 'plugins', 'hooks', 'image_generation',
    'view_image', 'multi_agent', 'multi_agent_v2', 'memories', 'goals', 'js_repl', 'in_app_browser'];

const run = (args, options, input = '') => new Promise((resolve, reject) => {
    const child = execFile('codex', args, {...options, killSignal: 'SIGKILL', maxBuffer: 1024 * 1024},
        (error, stdout, stderr) => error ? reject(new Error('Codex failed')) : resolve({stdout, stderr}));
    child.stdin.on('error', () => child.kill('SIGKILL'));
    child.stdin.end(input);
});

const parse = stdout => {
    const events = stdout.trim().split('\n').map(line => JSON.parse(line));
    const [start, turn, reply, done] = events;
    if (events.length !== 4 || start.type !== 'thread.started' || turn.type !== 'turn.started' ||
        reply.type !== 'item.completed' || reply.item.type !== 'agent_message' || done.type !== 'turn.completed') {
        throw new Error('Unexpected Codex events');
    }
    return JSON.parse(reply.item.text);
};

export const reviewWithAstra = async ({system, prompt, schema, effort}, execute = run) => {
    const cwd = await mkdtemp(join(tmpdir(), 'astra-review-'));
    const env = {PATH: process.env.PATH, HOME: cwd, CODEX_HOME: process.env.REVIEW_CODEX_HOME,
        RUST_LOG: 'off', CODEX_SQLITE_HOME: cwd};
    try {
        const login = env.CODEX_HOME && await execute(['login', 'status'], {cwd, env, timeout: 10000}).catch(() => null);
        if (!login || (login.stdout + login.stderr).trim() !== 'Logged in using ChatGPT') {
            throw new LoginUnavailable('ChatGPT login required');
        }
        const instructions = join(cwd, 'instructions');
        await writeFile(instructions, system + '\n\nDo not use any tools. Reply only with the requested JSON.');
        await writeFile(join(cwd, 'schema.json'), JSON.stringify(schema));
        const {stdout} = await execute(['exec', '-c', 'approval_policy="never"', '--model', MODEL, '--effort', effort,
            '--ephemeral', '--ignore-user-config', '--ignore-rules', '--no-read-memories', '--no-subagents',
            '--skip-git-repo-check', '-c', 'default_permissions="review"',
            '-c', 'permissions.review.filesystem={":workspace_roots"="read"}',
            '-c', 'permissions.review.network.enabled=false', '--web-search', 'disabled',
            ...disabled.flatMap(name => ['--disable', name]),
            '-c', 'forced_login_method="chatgpt"', '-c', 'history.persistence="none"',
            '-c', 'skills.bundled.enabled=false', '-c', 'project_doc_max_bytes=0', '-c', 'model_instructions_file=' + JSON.stringify(instructions),
            '--output-schema', 'schema.json', '--json', '-'], {cwd, env, timeout: 300000}, prompt);
        return parse(stdout);
    } finally {
        await rm(cwd, {recursive: true, force: true});
    }
};
