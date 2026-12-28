import {createSdkMcpServer, query, tool} from '@anthropic-ai/claude-agent-sdk';
import {randomBytes} from 'node:crypto';
import {mkdtempSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import Ajv from 'ajv';
import {LoginUnavailable, reviewWithAstra} from './astra.mjs';
import {z} from 'zod';

const MODEL = 'claude-opus-5-6';
const SPENT = ['error_max_budget_usd', 'error_max_turns', 'error_max_structured_output_retries'];

const REFUSED = /too long|usage policy|exceeds? (?:the )?(?:context|limit)/i;
const KEPT_ENV = ['PATH', 'HOME', 'ANTHROPIC_API_KEY', 'CLAUDE_CODE_OAUTH_TOKEN', 'ANTHROPIC_BASE_URL'];
const ACCOUNT_ERRORS = ['authentication_failed', 'oauth_org_not_allowed', 'account_on_hold', 'verification_required', 'billing_error', 'rate_limit'];
const CLOSED_FOR = 30 * 60 * 1000;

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

const validator = new Ajv({ownProperties: true});
const PLAN_LIMITS = ['five_hour', 'seven_day', 'seven_day_opus'];

const planReset = message => {
    const retry = message.type === 'system' && message.subtype === 'api_retry' && message.error === 'rate_limit';
    const limit = retry ? message.usage_limit : message.type === 'rate_limit_event' && message.rate_limit_info;
    if (!limit || (!retry && (limit.status !== 'rejected' || limit.isUsingOverage || limit.overageInUse ||
        (limit.overageStatus && limit.overageStatus !== 'rejected')))) return 0;
    const kind = retry ? limit.rate_limit_type : limit.rateLimitType;
    const reset = retry ? limit.resets_at : limit.resetsAt;
    if (!(retry && kind === undefined) && !PLAN_LIMITS.includes(kind)) return 0;
    return Number.isSafeInteger(reset) && reset * 1000 > Date.now() ? reset * 1000 : 0;
};

export const createAsk = (opus = query, astra = reviewWithAstra) => async request => {
    const {system, prompt, schema, effort, code = null, fence = null, budget = 2} = request;
    const tools = code === null ? [] : codeTools(code, fence);
    const names = tools.map(entry => `mcp__submission__${entry.name}`);
    let final = null;
    let closedUntil = 0;
    let quota = 0;
    let otherError = false;
    const failure = (costUsd = 0) => ({ok: false, spent: false, closedUntil, reason: 'Review unavailable', costUsd});
    try {
        for await (const message of opus({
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
                if (extra.length) return failure();
            }
            if (message.type === 'assistant' && message.error) {
                if (ACCOUNT_ERRORS.includes(message.error)) closedUntil ||= Date.now() + CLOSED_FOR;
                if (message.error !== 'rate_limit') otherError = true;
            }
            if (message.type === 'rate_limit_event') {
                quota = planReset(message);
                if (message.rate_limit_info.status === 'rejected') closedUntil = quota || Date.now() + CLOSED_FOR;
            }
            if (message.type === 'system' && message.subtype === 'api_retry' && message.usage_limit) {
                quota = planReset(message);
                closedUntil = quota || Date.now() + CLOSED_FOR;
                break;
            }
            if (message.type === 'result') final = message;
        }
    } catch {
        // The SDK throws after emitting its terminal error result.
        if (!final) return failure();
    }
    const costUsd = final?.total_cost_usd || 0;
    const valid = validator.compile(schema);
    if (final?.subtype === 'success' && !final.is_error) {
        if (otherError || !valid(final.structured_output)) return failure(costUsd);
        return {...final.structured_output, ok: true, costUsd, seconds: Math.round(final.duration_ms / 1000), turns: final.num_turns};
    }
    const refused = final?.stop_reason === 'refusal' || REFUSED.test(final?.result || '');
    if (refused || SPENT.includes(final?.subtype)) {
        return {...failure(costUsd), spent: !closedUntil};
    }
    if (otherError || !quota || (final && final.subtype !== 'success' && final.subtype !== 'error_during_execution') ||
        !process.env.CLAUDE_CODE_OAUTH_TOKEN || process.env.ANTHROPIC_API_KEY || process.env.ANTHROPIC_BASE_URL ||
        !process.env.REVIEW_CODEX_HOME) return failure(costUsd);

    // Reserve the full pass allowance since ChatGPT reports tokens, not USD.
    const charged = costUsd + budget;
    try {
        const answer = await astra({system, prompt, schema, effort});
        if (valid(answer)) return {...answer, ok: true, costUsd: charged};
    } catch (error) {
        if (error instanceof LoginUnavailable) return failure(costUsd);
        // Keep provider diagnostics, including any echoed input, out of the queue and logs.
    }
    return failure(charged);
};

export default createAsk();
