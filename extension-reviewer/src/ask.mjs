import {createSdkMcpServer, query, tool} from '@anthropic-ai/claude-agent-sdk';
import {randomBytes} from 'node:crypto';
import {mkdtempSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {z} from 'zod';

const MODEL = 'claude-opus-5-6';
const SPENT = ['error_max_budget_usd', 'error_max_turns', 'error_max_structured_output_retries'];

const REFUSED = /too long|usage policy|exceeds? (?:the )?(?:context|limit)/i;
const KEPT_ENV = ['PATH', 'HOME', 'ANTHROPIC_API_KEY', 'ANTHROPIC_BASE_URL'];

const emptyFolder = mkdtempSync(join(tmpdir(), 'extension-review-'));
const environment = () => ({
    ...Object.fromEntries(KEPT_ENV.filter(name => process.env[name]).map(name => [name, process.env[name]])),
    CLAUDE_CODE_DISABLE_ATTACHMENTS: '1',
    CLAUDE_CODE_DISABLE_AUTO_MEMORY: '1'
});

const text = value => ({content: [{type: 'text', text: value}]});

export const makeFence = () => {
    const name = `untrusted-${randomBytes(8).toString('hex')}`;
    return value => `<${name}>\n${typeof value === 'string' ? value : JSON.stringify(value, null, 2)}\n</${name}>`;
};

export const numbered = code => code.split('\n').map((line, index) => `${index + 1}\t${line}`).join('\n');

const codeTools = (code, fence) => [
    tool('find_in_code', 'Find a piece of text in the submitted code. Returns matching lines with their numbers.',
        {text: z.string().min(2).max(200)},
        async ({text: needle}) => text(fence(code.split('\n')
            .map((line, index) => [index + 1, line])
            .filter(([, line]) => line.toLowerCase().includes(needle.toLowerCase()))
            .slice(0, 60)
            .map(([number, line]) => `${number}\t${line.slice(0, 400)}`)
            .join('\n') || 'No matches.'))),
    tool('decode', 'Decode base64, hex or percent-encoded text found in the code. It is never run.',
        {encoding: z.enum(['base64', 'hex', 'percent']), value: z.string().max(100000)},
        async ({encoding, value}) => {
            try {
                return text(fence(encoding === 'percent' ?
                    decodeURIComponent(value) : Buffer.from(value, encoding).toString('utf8').slice(0, 24000)));
            } catch {
                return text('That could not be decoded.');
            }
        })
];

const once = async function* (content) {
    yield {type: 'user', message: {role: 'user', content}, parent_tool_use_id: null};
};

const ask = async ({system, prompt, schema, effort, code = null, fence = null, budget = 2}) => {
    const tools = code === null ? [] : codeTools(code, fence);
    const names = tools.map(entry => `mcp__submission__${entry.name}`);
    let final = null;
    try {
        for await (const message of query({
            prompt: once(prompt),
            options: {
                model: MODEL,
                effort,
                systemPrompt: system,
                tools: [],
                mcpServers: tools.length ? {submission: createSdkMcpServer({name: 'submission', tools})} : {},
                strictMcpConfig: true,
                allowedTools: names,
                permissionPrompts: 'none',
                settingSources: [],
                persistSession: false,
                maxTurns: 15,
                maxBudgetUsd: budget,
                outputFormat: {type: 'json_schema', schema},
                cwd: emptyFolder,
                env: environment()
            }
        })) {
            if (message.type === 'system' && message.subtype === 'init') {
                const extra = message.tools.filter(name => !names.includes(name) && name !== 'StructuredOutput');
                if (extra.length) throw new Error(`Unexpected tools: ${extra.join(', ')}`);
            }
            if (message.type === 'result') final = message;
        }
    } catch (error) {
        if (!final) return {ok: false, spent: false, reason: error.message, costUsd: 0};
    }
    if (!final) return {ok: false, spent: false, reason: 'No result', costUsd: 0};
    const stats = {costUsd: final.total_cost_usd, seconds: Math.round(final.duration_ms / 1000), turns: final.num_turns};
    if (final.subtype !== 'success' || !final.structured_output) {
        const refused = final.stop_reason === 'refusal' || REFUSED.test(final.result || '');
        return {
            ok: false, spent: refused || SPENT.includes(final.subtype),
            reason: `${final.subtype} ${final.stop_reason || ''}`.trim(), ...stats
        };
    }
    return {ok: true, ...final.structured_output, ...stats};
};

export default ask;
