// The AI bots page: make bots an AI plays through the MCP server, and the
// personal access tokens that let it (app/ai_bots.py, /v1/ai-bots).

const $ = (id) => document.getElementById(id);

function el(tag, props = {}, ...children) {
    const node = document.createElement(tag);
    for (const [k, v] of Object.entries(props)) {
        if (v === null || v === undefined || v === false) continue;
        if (k === 'text') node.textContent = v;
        else if (k === 'cls') node.className = v;
        else if (k.startsWith('on')) node.addEventListener(k.slice(2), v);
        else node.setAttribute(k, v === true ? '' : v);
    }
    for (const c of children.flat()) {
        if (c === null || c === undefined || c === false) continue;
        node.append(c instanceof Node ? c : document.createTextNode(String(c)));
    }
    return node;
}

async function call(path, options = {}) {
    let resp;
    try {
        resp = await fetch(path, { headers: { 'Content-Type': 'application/json' }, ...options });
    } catch {
        throw new Error('Connection problem: check your network and try again.');
    }
    if (resp.status === 401) {
        window.location.href = '/login';
        throw new Error('Please sign in.');
    }
    let data = null;
    try { data = await resp.json(); } catch { /* no body */ }
    if (!resp.ok) throw new Error(data?.error ?? 'Something went wrong: please try again.');
    return data;
}

const mcpUrl = `${window.location.origin}/mcp`;
let config = { bots: [], scopes: {}, default_scopes: [], expiry_days: [], default_expiry_days: 90 };
let fresh = null; // { botId, token } just made: shown once
let retiring = null; // bot id waiting for "yes, retire"

function showError(message) {
    const box = $('pageError');
    box.textContent = message;
    box.classList.toggle('hidden', !message);
}

async function act(work) {
    showError('');
    try {
        await work();
    } catch (e) {
        showError(e.message);
    }
}

function when(iso) {
    if (!iso) return null;
    const d = new Date(iso);
    return Number.isNaN(d.getTime()) ? null : d.toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' });
}

function cmdFor(token) {
    return `claude mcp add --transport http bartenders ${mcpUrl} \\\n  --header "Authorization: Bearer ${token}"`;
}

function tokenRow(bot, t) {
    const bits = [`${t.prefix}…`, t.scopes.join(', ')];
    if (t.state === 'active') bits.push(t.expires_at ? `expires ${when(t.expires_at)}` : 'never expires');
    else bits.push(t.state);
    bits.push(t.last_used_at ? `last used ${when(t.last_used_at)}` : 'not used yet');
    return el('li', { cls: t.state === 'active' ? '' : 'is-dead' },
        el('span', { cls: 'token-info' },
            el('span', { cls: 'token-name', text: t.name }),
            el('span', { cls: 'token-meta', text: bits.join(' · ') })),
        t.state === 'active'
            ? el('button', {
                type: 'button', cls: 'quiet', text: 'Revoke',
                'aria-label': `Revoke the token ${t.name} of ${bot.name}`,
                onclick: () => act(async () => {
                    await call(`/v1/ai-bots/${bot.id}/tokens/${t.id}`, { method: 'DELETE' });
                    await load();
                }),
            })
            : null);
}

function tokenForm(bot) {
    const id = (s) => `${s}-${bot.id}`;
    const name = el('input', { id: id('tokName'), required: true, maxlength: 60, autocomplete: 'off', placeholder: 'e.g. My laptop' });
    const scopes = Object.entries(config.scopes).map(([scope, desc]) => {
        const box = el('input', { type: 'checkbox', id: id(`scope-${scope}`), value: scope });
        box.checked = config.default_scopes.includes(scope);
        return el('label', { cls: 'scope', for: id(`scope-${scope}`) }, box,
            el('span', {}, el('strong', { text: scope }), ` ${desc}`));
    });
    const expiry = el('select', { id: id('tokExpiry') },
        config.expiry_days.map((d) => {
            const o = el('option', { value: String(d), text: `${d} days` });
            o.selected = d === config.default_expiry_days;
            return o;
        }),
        el('option', { value: 'never', text: 'Never expires' }));
    const form = el('form', {
        onsubmit: (e) => {
            e.preventDefault();
            act(async () => {
                const chosen = scopes.map((l) => l.querySelector('input')).filter((b) => b.checked).map((b) => b.value);
                const made = await call(`/v1/ai-bots/${bot.id}/tokens`, {
                    method: 'POST',
                    body: JSON.stringify({
                        name: name.value,
                        scopes: chosen,
                        expires_in_days: expiry.value === 'never' ? null : Number(expiry.value),
                    }),
                });
                fresh = { botId: bot.id, token: made.token, name: made.name };
                await load();
                document.getElementById(`fresh-${bot.id}`)?.focus();
            });
        },
    }, el('fieldset', { cls: 'token-form' },
        el('legend', { text: 'New token' }),
        el('div', { cls: 'row-form' }, el('label', { for: id('tokName'), text: 'Name' }), name),
        scopes,
        el('div', { cls: 'row-form' }, el('label', { for: id('tokExpiry'), text: 'Lasts' }), expiry),
        el('div', {}, el('button', { type: 'submit', text: 'Make token', 'aria-label': `Make a token for ${bot.name}` }))));
    return form;
}

function freshBox(bot) {
    if (!fresh || fresh.botId !== bot.id) return null;
    const copy = el('button', {
        type: 'button', text: 'Copy token', 'aria-label': 'Copy the new token',
        onclick: async () => {
            try {
                await navigator.clipboard.writeText(fresh.token);
                copy.textContent = 'Copied';
            } catch {
                copy.textContent = 'Select it and copy';
            }
        },
    });
    return el('div', { cls: 'new-token', id: `fresh-${bot.id}`, tabindex: '-1', role: 'status' },
        el('strong', { text: `Your new token "${fresh.name}". Copy it now: you won't see it again.` }),
        el('code', { text: fresh.token }),
        el('div', {}, copy, ' ', el('button', {
            type: 'button', cls: 'quiet', text: 'Done', 'aria-label': 'Hide the new token',
            onclick: () => { fresh = null; render(); },
        })),
        el('span', { cls: 'small', text: 'In Claude Code:' }),
        el('pre', { cls: 'cmd', text: cmdFor(fresh.token) }));
}

function botCard(bot) {
    const tokens = bot.tokens ?? [];
    const head = el('div', { cls: 'bot-head' },
        el('span', { cls: 'bot-name', text: bot.name }),
        retiring === bot.id
            ? el('span', { cls: 'row-form' },
                el('span', { text: 'Retire it? Its tokens stop working.' }),
                el('button', {
                    type: 'button', cls: 'danger', text: 'Yes, retire', 'aria-label': `Yes, retire ${bot.name}`,
                    onclick: () => act(async () => {
                        await call(`/v1/ai-bots/${bot.id}`, { method: 'DELETE' });
                        retiring = null;
                        await load();
                    }),
                }),
                el('button', { type: 'button', cls: 'quiet', text: 'Keep it', 'aria-label': `Keep ${bot.name}`, onclick: () => { retiring = null; render(); } }))
            : el('button', { type: 'button', cls: 'quiet', text: 'Retire', 'aria-label': `Retire ${bot.name}`, onclick: () => { retiring = bot.id; render(); } }));
    return el('li', {},
        head,
        freshBox(bot),
        tokens.length
            ? el('ul', { cls: 'token-list', 'aria-label': `Tokens for ${bot.name}` }, tokens.map((t) => tokenRow(bot, t)))
            : el('p', { cls: 'small', text: 'No tokens yet: make one so an AI can play this bot.' }),
        tokenForm(bot));
}

function render() {
    $('botsEmpty').classList.toggle('hidden', config.bots.length > 0);
    $('botList').replaceChildren(...config.bots.map(botCard));
}

async function load() {
    config = await call('/v1/ai-bots');
    render();
}

window.addEventListener('DOMContentLoaded', () => {
    $('mcpUrl').textContent = mcpUrl;
    $('exampleCmd').textContent = cmdFor('<your token>');
    $('newBotForm').addEventListener('submit', (e) => {
        e.preventDefault();
        act(async () => {
            await call('/v1/ai-bots', { method: 'POST', body: JSON.stringify({ name: $('newBotName').value }) });
            $('newBotName').value = '';
            await load();
        });
    });
    act(load);
});
