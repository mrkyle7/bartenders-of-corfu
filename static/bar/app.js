// Bar Top view — the game laid out as the physical box on a table. Every
// piece is on show; you act by touching the piece itself (a token, the bag,
// a glass, your bladder, a card). Legality comes from /valid-actions, so this
// file only decides how things look and which request a touch sends.

import { api } from './api.js';
import {
    BOOZY, CARD_KINDS, COCKTAILS, DRUNK_LABELS, FREE_ACTIONS, GLASS_SPECIALS, ICE_TOKENS, ING, MIXERS, MODES, PAIRINGS,
    RULES, RULES_INTRO, SEAT_COLOURS, SPECIALS, SPIRITS, cardCost, cardText, describeMove, drinkName, isOnTheRocks, isSpecial,
    orderRecipe, servesOrder, splitGlass,
} from './data.js';
import { inviteBox } from '/static/invite.js';
import { initLive, layout, liveZoom } from './live.js';
import { play, snapshot } from './motion.js';

const POLL_MS = 2000;
const MAX_DRUNK = 5;
const INITIAL_BLADDER = 8;
const CUP_SIZE = 5;
const gameId = new URLSearchParams(window.location.search).get('id');

let me = null;
let game = null;
let valid = { actions: [], available_types: {}, can_end_turn: false };
let moves = [];
const names = {};
const owners = {}; // AI bot id → the player who owns it (app/ai_bots.py)
let busy = false;
let lastSignature = '';
let endingShown = false;

// Local, not-yet-sent state: tokens picked off the display, where each token
// in your hand is going, and the question currently asked in the turn bar.
const ui = {
    picks: [], // open-display slot indexes, in the order picked up
    pickedFrom: '', // the display the picks refer to
    specialPicks: [], // specials-tray indexes, in the order picked up
    specialsFrom: '', // the specials tray the picks refer to
    // hand key -> { to: 'cup', cup } | { to: 'mouth' } |
    //             { to: 'mat', choice?, swap?, leave? } for a special token
    staged: {},
    specialDraft: {}, // hand key -> { choice } while a "choose any" is half made
    selected: null, // hand key being placed
    prompt: null, // { text, choices: [{ label, onclick, kind }] }
    historyOpen: false, // show every move, not just the latest
    sheet: null, // 'menu' | 'rules' | 'recap': the panel opened from the turn bar
    leaving: null, // 'cancel' | 'quit': asking to call the game off or leave it
};

const SPECIAL_TYPES = ['bitters', 'cointreau', 'lemon', 'sugar', 'vermouth'];
const MAX_SPECIALS = 2;

const $ = (id) => document.getElementById(id);

// ─── Tiny DOM helper ────────────────────────────────────────────────────────

function h(spec, props = {}, ...children) {
    const [tag, ...classes] = spec.split('.');
    const node = document.createElement(tag || 'div');
    if (classes.length) node.className = classes.join(' ');
    for (const [key, value] of Object.entries(props ?? {})) {
        if (value === undefined || value === null || value === false) continue;
        if (key === 'text') node.textContent = value;
        else if (key === 'svg') node.innerHTML = value; // constants from this file only
        else if (key.startsWith('on')) node.addEventListener(key.slice(2), value);
        else if (key === 'style') for (const [k, v] of Object.entries(value)) node.style.setProperty(k, v);
        else if (key === 'cls') node.classList.add(...String(value).split(' ').filter(Boolean));
        else node.setAttribute(key, value === true ? '' : value);
    }
    for (const child of children.flat(Infinity)) {
        if (child === null || child === undefined || child === false) continue;
        node.append(child instanceof Node ? child : document.createTextNode(String(child)));
    }
    return node;
}

function toast(message, tone = 'info') {
    const box = $('toasts');
    const note = h('div.toast', { cls: tone, role: tone === 'error' ? 'alert' : 'status', text: message });
    box.append(note);
    setTimeout(() => note.classList.add('gone'), tone === 'error' ? 5200 : 3800);
    setTimeout(() => note.remove(), tone === 'error' ? 5600 : 4200);
}

const plural = (n, word) => `${n} ${word}${n === 1 ? '' : 's'}`;
const nameOf = (pid) => (pid === me?.id ? 'You' : (names[pid] ?? 'A player'));
const seatName = (pid) => names[pid] ?? 'A player';

// ─── Pictures ───────────────────────────────────────────────────────────────

const SPECIAL_ICONS = {
    lemon: '<svg viewBox="0 0 24 24"><ellipse cx="12" cy="12" rx="9" ry="6.5" fill="#f7d633" stroke="#8a6d00" stroke-width="1.4"/><circle cx="3.6" cy="12" r="1.3" fill="#f7d633" stroke="#8a6d00"/><path d="M8 10.5q4-2 8 0" stroke="#fff6b0" stroke-width="1.4" fill="none"/></svg>',
    cointreau: '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="9" fill="#f08a24" stroke="#8a4200" stroke-width="1.4"/><circle cx="12" cy="12" r="6" fill="#ffc27a"/><path d="M12 6v12M6 12h12M7.8 7.8l8.4 8.4M16.2 7.8l-8.4 8.4" stroke="#f08a24" stroke-width="1.1"/></svg>',
    sugar: '<svg viewBox="0 0 24 24"><path d="M12 3l8 4.5v9L12 21l-8-4.5v-9z" fill="#fff" stroke="#6b6b6b" stroke-width="1.3"/><path d="M4 7.5L12 12l8-4.5M12 12v9" stroke="#9a9a9a" stroke-width="1.1" fill="none"/></svg>',
    bitters: '<svg viewBox="0 0 24 24"><path d="M10 2h4v4l2 2v13H8V8l2-2z" fill="#7a2d12" stroke="#2b0f05" stroke-width="1.2"/><rect x="8.6" y="11" width="6.8" height="6" fill="#f3e3c3"/></svg>',
    vermouth: '<svg viewBox="0 0 24 24"><path d="M4 4h16l-8 9z" fill="#e8c9d6" stroke="#6d3a50" stroke-width="1.3"/><path d="M12 13v7M8 21h8" stroke="#6d3a50" stroke-width="1.5"/><circle cx="14" cy="7" r="1.6" fill="#5f8d2d"/></svg>',
};


const AMBULANCE = '<svg viewBox="0 0 32 20" aria-hidden="true"><path d="M2 4h17v12H2z" fill="#fff" stroke="#7d1f15" stroke-width="1.2"/><path d="M19 7h6l4 5v4H19z" fill="#fff" stroke="#7d1f15" stroke-width="1.2"/><path d="M21 8.5h3.4l2.6 3.3H21z" fill="#bfe3f5"/><path d="M8.5 6.5h2v3h3v2h-3v3h-2v-3h-3v-2h3z" fill="#e0452b"/><path d="M2 13h27" stroke="#e0452b" stroke-width="1.2"/><circle cx="7" cy="16.5" r="2.3" fill="#2b2b2b"/><circle cx="24" cy="16.5" r="2.3" fill="#2b2b2b"/><rect x="11" y="2" width="3" height="2" fill="#2f8fdb"/></svg>';

// The cup doublers, as they stand in a glass. Each straw is one of a few
// crazy straws in one of a few colours, picked at random but the same
// every time for that card in that game. They're drawn in a 40×80 box
// with the tube coming up out of the glass at x = 20; the shaft below is
// CSS (.straw-shaft) so it reaches the bottom of any size of glass.
const STRAW_SHAPES = {
    bendy: { d: 'M20 80V38Q20 24 30 18L38 12', ridges: 'M20 40Q20 24 31 17.4', striped: true },
    wavy: { d: 'M20 80V62C20 56 8 58 8 52S32 48 32 42S8 38 8 32S20 28 20 22V11Q20 4 27 2' },
    heart: { d: 'M20 80V42C9 34 3 28 4.5 20C6 11 16 10 20 18C24 10 34 11 35.5 20C37 28 31 34 20 42M20 18V8Q20 3 26 1' },
};
const STRAW_COLOURS = [
    { tube: '#4fd16a', dark: '#1d6b30', hi: '#c9f7d1' },
    { tube: '#4aa8ff', dark: '#154f8a', hi: '#cfe8ff' },
    { tube: '#ff9a2e', dark: '#8a4a00', hi: '#ffe0b8' },
    { tube: '#ffd84a', dark: '#8a6d00', hi: '#fff4c2' },
    { tube: '#b07cff', dark: '#4b2a8a', hi: '#e9dcff' },
    { tube: '#ff5a5a', dark: '#8a1c1c', hi: '#ffd0d0' },
];

function strawLook(seed) {
    let n = 0;
    for (const ch of seed) n = (Math.imul(n, 31) + ch.charCodeAt(0)) >>> 0;
    const shapes = Object.keys(STRAW_SHAPES);
    return { shape: shapes[n % shapes.length], colour: STRAW_COLOURS[(n >>> 4) % STRAW_COLOURS.length] };
}

function strawTop({ shape, colour }) {
    const { d, ridges, striped } = STRAW_SHAPES[shape];
    const path = (stroke, width, extra = '') => `<path d="${d}" stroke="${stroke}" stroke-width="${width}"${extra}/>`;
    return '<svg viewBox="0 0 40 80" aria-hidden="true" fill="none" stroke-linecap="round" stroke-linejoin="round">'
        + path(colour.dark, 6.4)
        + (striped ? path('#fff', 5) + path(colour.tube, 5, ' stroke-dasharray="4 4" stroke-linecap="butt"') : path(colour.tube, 5))
        + (ridges ? `<path d="${ridges}" stroke="rgba(0,0,0,.28)" stroke-width="5.4" stroke-dasharray="1 1.5" stroke-linecap="butt"/>` : '')
        + path(colour.hi, 1.6, ' stroke-opacity=".9"')
        + '</svg>';
}
const UMBRELLA = '<svg viewBox="0 0 48 80" aria-hidden="true">'
    + '<path d="M24 5V80" stroke="#7a4a1c" stroke-width="2.6"/><path d="M24 5V80" stroke="#e2b07a" stroke-width="1.4"/>'
    + '<g stroke="rgba(70,10,30,.45)" stroke-width=".8" stroke-linejoin="round">'
    + '<path d="M24 4Q5 5 2 20Q7.5 16.5 13 20Z" fill="#ffd23f"/>'
    + '<path d="M24 4L13 20Q18.5 16.5 24 20Z" fill="#ff4f8b"/>'
    + '<path d="M24 4L24 20Q29.5 16.5 35 20Z" fill="#ffd23f"/>'
    + '<path d="M24 4L35 20Q40.5 16.5 46 20Q43 5 24 4Z" fill="#ff4f8b"/>'
    + '</g>'
    + '<path d="M9 9.5Q15 5.6 21 5" fill="none" stroke="rgba(255,255,255,.55)" stroke-width="1.2" stroke-linecap="round"/>'
    + '<rect x="22.4" y="21" width="3.2" height="2.6" rx=".8" fill="#7a4a1c"/>'
    + '<circle cx="24" cy="3.6" r="1.8" fill="#fff" stroke="rgba(70,10,30,.5)" stroke-width=".7"/>'
    + '</svg>';

// Ingredient pictures, as printed on the real tokens. `currentColor` is the
// token's ink; `var(--fill)` cuts detail back out in the token's colour.
const ING_ICONS = {
    SODA: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9"><circle cx="8.5" cy="15.5" r="4.3"/><circle cx="16" cy="12.5" r="3"/><circle cx="12.5" cy="6.8" r="2.3"/><circle cx="18.3" cy="5.6" r="1.4"/></svg>',
    COLA: '<svg viewBox="0 0 24 24"><path d="M5.5 9.5h13l-1.4 12H6.9z" fill="none" stroke="currentColor" stroke-width="1.8"/><path d="M6.4 13.5h11.2l-.9 7H7.3z" fill="currentColor"/><circle cx="10" cy="6" r="1.5" fill="currentColor"/><circle cx="14.2" cy="4.2" r="1.9" fill="currentColor"/><circle cx="12.6" cy="7.9" r="1" fill="currentColor"/></svg>',
    CRANBERRY: '<svg viewBox="0 0 24 24" fill="currentColor"><path d="M12 8.5C9.5 4 5 4.5 3.5 6c2.5.3 5.6 1.6 8.5 2.5zM12 8.5c2.5-4.5 7-4 8.5-2.5-2.5.3-5.6 1.6-8.5 2.5z"/><circle cx="7.6" cy="14" r="4" style="stroke:var(--fill)" stroke-width="1.2"/><circle cx="16.4" cy="14" r="4" style="stroke:var(--fill)" stroke-width="1.2"/><circle cx="12" cy="11.3" r="3.7" style="stroke:var(--fill)" stroke-width="1.2"/><circle cx="7" cy="12.8" r=".9" style="fill:var(--fill)"/><circle cx="15.8" cy="12.8" r=".9" style="fill:var(--fill)"/></svg>',
    TEQUILA: '<svg viewBox="0 0 24 24" fill="currentColor"><path d="M12 21L11 3.5 13 3.5z"/><path d="M12 21L6.5 6l2.2-.4z"/><path d="M12 21l5.5-15-2.2-.4z"/><path d="M12 21L2 10.5l2-1z"/><path d="M12 21l10-10.5-2-1z"/><path d="M12 21L.8 16.5l1.3-1.6z"/><path d="M12 21l11.2-4.5-1.3-1.6z"/><path d="M6 21h12v1H6z"/></svg>',
    RUM: '<svg viewBox="0 0 24 24" fill="currentColor"><path d="M2.5 15.5h19l-2.6 4.7H5.4z"/><path d="M8.3 3.5v12M15.3 2.5v13" stroke="currentColor" stroke-width="1"/><path d="M4.8 5.5q3.5 1 0 5h6.8q3.5-4 0-5zM4.3 11.2q3 .8.2 3.5h7.4q2.6-2.5 0-3.5z"/><path d="M11.8 4q3.5 1.2 0 5.6h7q3.5-4.3 0-5.6zM11.4 10.5q3 .8.2 4h7.6q2.6-3 0-4z"/><path d="M15.3 2.5l3 .9-3 .9z"/><circle cx="8.3" cy="17.6" r=".75" style="fill:var(--fill)"/><circle cx="12" cy="17.6" r=".75" style="fill:var(--fill)"/><circle cx="15.7" cy="17.6" r=".75" style="fill:var(--fill)"/></svg>',
    WHISKEY: '<svg viewBox="0 0 24 24"><path d="M6.2 3h11.6q2.6 9 0 18H6.2q-2.6-9 0-18z" fill="currentColor"/><path d="M5.3 7.5h13.4M5.3 16.5h13.4" style="stroke:var(--fill)" stroke-width="1.3"/><path d="M10 3.2v17.6M14 3.2v17.6" style="stroke:var(--fill)" stroke-width=".8"/></svg>',
    VODKA: '<svg viewBox="0 0 24 24"><path d="M4.5 3.5h15l-2.2 17H6.7z" fill="none" stroke="currentColor" stroke-width="1.9"/><path d="M6.4 11.5h11.2l-1.2 7.5H7.6z" fill="currentColor"/></svg>',
    GIN: '<svg viewBox="0 0 24 24" fill="currentColor"><path d="M12 22c0-6 1-11 4-17" fill="none" stroke="currentColor" stroke-width="1.5"/><path d="M13 13c-3-1-6-3-7.5-6 3 .4 6 2.2 7.5 6zM14.4 9.5c2.8-1 5-3 6-5.8-2.8.8-5.2 2.8-6 5.8z"/><circle cx="8.3" cy="15.7" r="2.4"/><circle cx="12.3" cy="18" r="2.2"/><circle cx="17.3" cy="13.6" r="2.3"/><circle cx="7.6" cy="15" r=".7" style="fill:var(--fill)"/></svg>',
    TONIC: '<svg viewBox="0 0 24 24"><path d="M2.5 7.5a9.5 9.5 0 0 0 19 0z" fill="currentColor"/><path d="M4.3 8.8a7.7 7.7 0 0 0 15.4 0z" style="fill:var(--fill)"/><path d="M5.6 8.8a6.4 6.4 0 0 0 12.8 0z" fill="currentColor"/><path d="M12 8.8v6.4M12 8.8l-4.6 4.4M12 8.8l4.6 4.4M12 8.8L5.8 10.8M12 8.8l6.2 2" style="stroke:var(--fill)" stroke-width="1.1"/></svg>',
    SPECIAL: '<svg viewBox="0 0 24 24"><polygon fill="currentColor" points="12.0,1.5 13.8,5.2 17.2,2.9 16.9,7.1 21.1,6.8 18.8,10.2 22.5,12.0 18.8,13.8 21.1,17.2 16.9,16.9 17.2,21.1 13.8,18.8 12.0,22.5 10.2,18.8 6.8,21.1 7.1,16.9 2.9,17.3 5.2,13.8 1.5,12.0 5.2,10.2 2.9,6.7 7.1,7.1 6.7,2.9 10.2,5.2"/><polygon style="fill:var(--fill)" points="12.0,8.0 13.0,10.6 15.8,10.8 13.6,12.5 14.4,15.2 12.0,13.7 9.6,15.2 10.4,12.5 8.2,10.8 11.0,10.6"/></svg>',
    ANY_SPIRIT: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"><path d="M8.5 8.5a3.5 3.5 0 1 1 5 3.2c-1 .5-1.5 1.2-1.5 2.3v.8"/><circle cx="12" cy="18.6" r=".6" fill="currentColor"/></svg>',
};

const TOKEN_NAMES = {
    WHISKEY: 'Whisky', SODA: 'Soda', TONIC: 'Tonic', SPECIAL: 'Special', ANY_SPIRIT: 'Any',
};

// A token, drawn like the real ones: a thick coloured disc with an engraved
// ring, a picture and its name. Tokens are one size wherever they sit;
// `print` is only for the small pictures printed on a card.
// `name` is an ingredient key, 'ANY_SPIRIT', or a rolled special ('lemon'…).
function token(name, { onclick, label, state, selected, key, print, printed: printedName, from } = {}) {
    const meta = ING[name];
    const special = SPECIALS[name] ?? SPECIALS[meta?.special];
    const kind = special ? 'rolled' : meta?.kind ?? 'spirit';
    const text = special?.label ?? meta?.label ?? 'Any one spirit';
    const printed = printedName ?? special?.label ?? TOKEN_NAMES[name] ?? meta?.label ?? '';
    const node = h(onclick ? 'button.tok' : 'span.tok', {
        cls: `tok-${kind} ing-${name.toLowerCase()}${state ? ` is-${state}` : ''}${selected ? ' is-selected' : ''}${print ? ' tok-print' : ''}`,
        style: { '--len': String(Math.max(printed.length, 4)) },
        type: onclick ? 'button' : undefined,
        onclick,
        'aria-label': label ?? text,
        'aria-pressed': onclick && selected !== undefined ? String(!!selected) : undefined,
        title: label ?? text,
        'data-k': key,
        'data-n': print ? undefined : name,
        'data-from': from,
        role: onclick ? undefined : 'img',
    });
    node.append(h('span.tok-icon', { svg: special ? SPECIAL_ICONS[meta?.special ?? name] : ING_ICONS[name] ?? '', 'aria-hidden': 'true' }));
    if (!print) node.append(h('span.tok-name', { text: printed, 'aria-hidden': 'true' }));
    return node;
}

// A token as it sits on the table: a special token shows its rolled face.
function tableToken(name, face, opts = {}) {
    if (name !== 'SPECIAL') return token(name, opts);
    if (face && face !== 'any') return token(face, { ...opts, label: opts.label ?? `${SPECIALS[face].label} special` });
    return token('SPECIAL', { ...opts, printed: 'Any', label: opts.label ?? 'Special: choose any' });
}

const tokenLabel = (name, face) => (name !== 'SPECIAL' ? ING[name].label
    : face && face !== 'any' ? `${SPECIALS[face].label} special` : 'choose-any special');

function slot(child, cls = '') {
    return h('span.slot', { cls }, child);
}

// ─── Loading and polling ────────────────────────────────────────────────────

async function boot() {
    if (!gameId) {
        window.location.href = '/';
        return;
    }
    try {
        me = await api.me();
        initLive(() => render({ force: true }));
        await refresh();
    } catch (e) {
        if (e.status === 403 || e.status === 404) {
            $('table').replaceChildren(h('p.empty-table', { text: 'This game is private or no longer exists.' }),
                h('a.btn', { href: '/', text: 'Back to the games' }));
            return;
        }
        toast(e.message, 'error');
    }
    // Polls only while the page is showing. Whether you're looking at the
    // game, for notifications, is reported separately (watchGame in static/push.js).
    setInterval(() => {
        if (!busy && document.visibilityState === 'visible') refresh().catch(() => {});
    }, POLL_MS);
    window.bocPush?.sync().then(() => { if (game?.status === 'NEW') render({ force: true }); });
    window.bocPush?.watchGame(gameId);
    document.addEventListener('keydown', (e) => {
        if (e.key === 'Escape' && ui.sheet) closeSheet();
    });
}

async function ensureNames(g) {
    const missing = [...new Set([g.host, ...g.players])].filter((id) => !names[id]);
    await Promise.all(missing.map(async (id) => {
        try {
            const u = await api.user(id);
            names[id] = u.username ?? 'A player';
            if (u.owner_id) owners[id] = u.owner_id;
        } catch {
            names[id] = 'A player';
        }
    }));
}

async function refresh() {
    const g = await api.game(gameId);
    await ensureNames(g);
    const before = JSON.stringify(game?.game_state ?? null) + game?.status;
    game = g;
    if (g.status === 'STARTED') {
        valid = await api.validActions(gameId).catch(() => valid);
    } else {
        valid = { actions: [], available_types: {}, can_end_turn: false };
    }
    if (g.status !== 'NEW' && (before !== JSON.stringify(g.game_state) + g.status || !moves.length)) {
        await loadMoves(true);
    }
    await loadRecap();
    render();
}

// The display as the game began, for the top of the history.
let openingDisplay = null;
let openingFor = null;

async function loadOpeningDisplay() {
    if (openingFor === gameId) return;
    openingFor = gameId;
    try {
        const { game_state: start } = await api.stateAtTurn(gameId, 0);
        const rows = (start?.card_rows ?? []).filter((r) => r.position !== 1);
        const named = (r) => (r.cards ?? []).map((c) => c.name || 'a card').join(', ');
        const parts = rows.map((r) => `${r.position === 2 ? 'Orders' : r.position === 3 ? 'Abilities' : `Row ${r.position}`}: ${named(r)}`);
        openingDisplay = parts.length ? `The bar opened. ${parts.join('. ')}` : null;
    } catch {
        openingFor = null; // try again next time
    }
}

async function loadMoves(announce) {
    loadOpeningDisplay().then(() => { if (openingDisplay) render({ force: true }); });
    try {
        const { moves: all } = await api.history(gameId);
        if (announce && moves.length) {
            for (const move of all.slice(moves.length)) {
                if (move.player_id !== me.id) toast(describeMove(move, nameOf));
            }
        }
        moves = all;
    } catch {
        // The log is a nicety; the table still works without it.
    }
}

// Run one request, then show the state it returns straight away.
async function act(request, { after } = {}) {
    if (busy) return null;
    busy = true;
    ui.prompt = null;
    document.body.classList.add('is-busy');
    try {
        const result = await request();
        if (result?.game_state) {
            game.game_state = result.game_state;
            valid = game.status === 'STARTED' && !result.game_state.winner
                ? await api.validActions(gameId).catch(() => valid)
                : valid;
        }
        after?.(result);
        await loadMoves(false);
        return result;
    } catch (e) {
        toast(e.message, 'error');
        await refresh().catch(() => {});
        return null;
    } finally {
        busy = false;
        document.body.classList.remove('is-busy');
        render({ force: true });
    }
}

// ─── Reading the state ──────────────────────────────────────────────────────

const gs = () => game.game_state;
const mine = () => gs().player_states[me.id];
const isMember = () => game.players.includes(me.id);
const myTurn = () => game.status === 'STARTED' && !gs().winner && gs().player_turn === me.id;
const can = (type) => myTurn() && Object.prototype.hasOwnProperty.call(valid.available_types ?? {}, type);
const actionsOf = (type) => (myTurn() ? (valid.actions ?? []).filter((a) => a.action_type === type) : []);
const isFree = (type) => !!valid.available_types?.[type]?.is_free;
const freeNote = (type) => (isFree(type) && gs().main_action_taken_this_turn ? ' (free)' : '');
const takeUnderway = () => myTurn() && (gs().ingredients_taken_this_turn > 0 || gs().bag_draw_pending.length > 0);

function seatOrder() {
    const order = gs()?.turn_order?.length ? gs().turn_order : game.players;
    return order.filter((pid) => gs().player_states?.[pid]);
}

const seatColour = (pid) => SEAT_COLOURS[Math.max(0, seatOrder().indexOf(pid)) % SEAT_COLOURS.length];

function handItems() {
    if (!myTurn()) return [];
    const faces = gs().bag_draw_pending_specials ?? [];
    const pending = gs().bag_draw_pending.map((name, i) => ({
        key: `p${i}`, name, source: 'pending', face: faces[i] ?? (name === 'SPECIAL' ? 'any' : null),
    }));
    const picks = ui.picks.map((slotIndex) => ({
        key: `d${slotIndex}`,
        name: gs().open_display[slotIndex],
        source: 'display',
        slotIndex,
        face: displayFace(slotIndex),
    }));
    const specials = ui.specialPicks.map((i) => ({
        key: `s${i}`, name: specialsTray()[i], source: 'specials', face: null,
    }));
    return [...pending, ...picks, ...specials];
}

// ─── Specials ───────────────────────────────────────────────────────────────

// Specials drawn from the bag, waiting for anyone to take them.
const specialsTray = () => gs().specials_display ?? [];

// Games started before specials were ingredients use special dice tokens
// and put specials on the mat; show that part of the mat only for them.
const oldSpecials = () => Object.values(gs().player_states).some((ps) => ps.special_ingredients.length)
    || gs().open_display.includes('SPECIAL') || gs().bag_draw_pending.includes('SPECIAL');

// What a special token on the display shows: a special, or 'any'.
function displayFace(slotIndex) {
    if (gs().open_display[slotIndex] !== 'SPECIAL') return null;
    return (gs().display_specials ?? [])[slotIndex] ?? 'any';
}

const isSpecialToken = (it) => it.name === 'SPECIAL';

// Specials nobody holds and no token is showing, less those already chosen in
// your hand: what a "choose any" can become.
function freeSpecialTypes(exceptKey) {
    const taken = new Set();
    for (const ps of Object.values(gs().player_states)) for (const s of ps.special_ingredients) taken.add(s);
    for (const f of [...(gs().display_specials ?? []), ...(gs().bag_draw_pending_specials ?? [])]) {
        if (f && f !== 'any') taken.add(f);
    }
    for (const [key, st] of Object.entries(ui.staged)) {
        if (key !== exceptKey && st.to === 'mat' && st.choice) taken.add(st.choice);
    }
    return SPECIAL_TYPES.filter((t) => !taken.has(t));
}

// How many specials you'd hold once the specials already placed from your
// hand (other than `exceptKey`) land on your mat.
function specialsAfterHand(exceptKey) {
    let count = mine().special_ingredients.length;
    for (const it of handItems()) {
        const st = ui.staged[it.key];
        if (it.key === exceptKey || !st || st.to !== 'mat' || st.leave || st.swap) continue;
        count += 1;
    }
    return count;
}

// The special a staged special token will become (null if left).
function specialOf(it) {
    const st = ui.staged[it.key];
    if (!st || st.leave) return null;
    return it.face === 'any' ? st.choice : it.face;
}

// The hand item being held, if it's a spirit or mixer (specials go to the mat).
function heldIngredient() {
    const it = handItems().find((x) => x.key === ui.selected);
    return it && !isSpecialToken(it) ? it : null;
}

const takeLeft = () => (mine() ? mine().take_count - gs().ingredients_taken_this_turn - handItems().length : 0);
// What this turn's take has already put down (a take can come in batches):
// how many of the last ingredients in each glass, and in the bladder, are new.
function takenThisTurn(pid) {
    const records = gs().player_turn === pid ? gs().taken_records_this_turn ?? [] : [];
    const cups = [0, 0];
    let drunk = 0;
    for (const r of records) {
        if (r.disposition === 'cup') cups[r.cup_index] = (cups[r.cup_index] ?? 0) + 1;
        else if (r.disposition === 'drink') drunk += 1;
    }
    return { cups, drunk };
}
const FRESH = ', taken this turn';

const stagedTo = (to, cup) => handItems().filter((it) => ui.staged[it.key]?.to === to
    && (cup === undefined || ui.staged[it.key].cup === cup));

// Keep local state honest when the table changes underneath it.
function reconcile() {
    if (!myTurn() || ui.pickedFrom !== gs().open_display.join()) {
        ui.picks = [];
    }
    if (!myTurn() || ui.specialsFrom !== specialsTray().join()) {
        ui.specialPicks = [];
    }
    const keys = new Set(handItems().map((it) => it.key));
    for (const key of Object.keys(ui.staged)) if (!keys.has(key)) delete ui.staged[key];
    for (const key of Object.keys(ui.specialDraft)) if (!keys.has(key)) delete ui.specialDraft[key];
    // A special showing a face goes straight to your mat when there's room;
    // "choose any" and a third special wait for you to decide.
    for (const it of handItems()) {
        if (!isSpecialToken(it) || ui.staged[it.key]) continue;
        if (it.face !== 'any' && specialsAfterHand(it.key) < MAX_SPECIALS) ui.staged[it.key] = { to: 'mat' };
    }
    if (ui.selected && (!keys.has(ui.selected) || ui.staged[ui.selected])) ui.selected = null;
    if (!ui.selected) ui.selected = handItems().find((it) => !ui.staged[it.key])?.key ?? null;
    if (!myTurn()) ui.prompt = null;
}

// How drunk you'd be after drinking `extra` on top of what this turn has
// already drunk (the drunk track only moves once the whole take is done).
function drunkAfter(extra) {
    const ps = mine();
    const refreshers = new Set(ps.cards.filter((c) => c.card_type === 'refresher').map((c) => c.mixer_type));
    const drunk = [...gs().drunk_ingredients_this_turn, ...extra];
    const spirits = drunk.filter((i) => ING[i]?.kind === 'spirit' || BOOZY.includes(i)).length;
    const hot = drunk.filter((i) => ING[i]?.kind === 'mixer' && refreshers.has(i)).length;
    // Lemon and sugar sober you like a plain mixer; the boozy specials don't
    const plain = drunk.filter((i) => (ING[i]?.kind === 'mixer' && !refreshers.has(i)) || (isSpecial(i) && !BOOZY.includes(i))).length;
    let delta = spirits - hot;
    if (!spirits) delta -= plain;
    return Math.max(0, ps.drunk_level + delta);
}

// ─── Player moves ───────────────────────────────────────────────────────────

function ask(text, choices) {
    ui.prompt = { text, choices };
    render({ force: true });
    document.querySelector('#turnbar [data-k="prompt-0"]')?.focus();
}

function pickFromDisplay(slotIndex) {
    if (ui.picks.includes(slotIndex)) {
        ui.picks = ui.picks.filter((s) => s !== slotIndex);
        delete ui.staged[`d${slotIndex}`];
        render({ force: true });
        return;
    }
    if (takeLeft() < 1) {
        toast(`Your hand is full: you take ${mine().take_count} this turn. Place what you're holding first.`, 'error');
        return;
    }
    ui.pickedFrom = gs().open_display.join();
    ui.picks.push(slotIndex);
    ui.selected = `d${slotIndex}`;
    render({ force: true });
    showHand();
}

function pickFromSpecials(index) {
    if (ui.specialPicks.includes(index)) {
        ui.specialPicks = ui.specialPicks.filter((s) => s !== index);
        delete ui.staged[`s${index}`];
        render({ force: true });
        return;
    }
    if (takeLeft() < 1) {
        toast(`Your hand is full: you take ${mine().take_count} this turn. Place what you're holding first.`, 'error');
        return;
    }
    ui.specialsFrom = specialsTray().join();
    ui.specialPicks.push(index);
    ui.selected = `s${index}`;
    render({ force: true });
    showHand();
}

// Bring your hand and glasses into view once you're holding something, so
// you can see where it goes: below the turn bar, and above the drinks menu
// when that opens from the bottom of a phone.
function showHand() {
    const hand = document.querySelector('.mat.is-mine .mat-board');
    if (!hand) return;
    const r = hand.getBoundingClientRect();
    const top = ($('turnbar')?.getBoundingClientRect().bottom ?? 0) + 8;
    let bottom = window.innerHeight - 8;
    const sheet = $('sheet');
    if (!sheet.hidden) {
        const s = sheet.getBoundingClientRect();
        if (s.top > 0 && s.left <= r.left) bottom = Math.max(top + 120, s.top - 8);
    }
    const room = bottom - top;
    let by = 0;
    if (r.top < top) by = r.top - top;
    else if (r.bottom > bottom) by = Math.min(r.top - top, r.bottom - bottom);
    if (Math.abs(by) < 2) return;
    const smooth = !window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    window.scrollBy({ top: room > 0 ? by : r.top - top, behavior: smooth ? 'smooth' : 'instant' });
}

function drawFromBag(count) {
    // A blind draw has to be placed before the next one: put down what you
    // drew, then draw again.
    if (gs().bag_draw_pending.length) {
        finishPlacing({ then: () => drawFromBag(count) });
        return;
    }
    act(() => api.drawFromBag(gameId, count), {
        after: () => { ui.selected = null; },
    });
}

function selectInHand(key) {
    delete ui.staged[key];
    delete ui.specialDraft[key];
    ui.selected = ui.selected === key ? null : key;
    render({ force: true });
}

// Settle a special token in your hand: which special ("choose any"), and
// what to do when you'd hold more than two.
function settleSpecial(key, decision) {
    const it = handItems().find((x) => x.key === key);
    if (!it) return;
    const draft = { ...(ui.specialDraft[key] ?? {}), ...decision };
    const atLimit = specialsAfterHand(key) >= MAX_SPECIALS;
    if (it.face === 'any' && !draft.choice && !draft.leave) {
        ui.specialDraft[key] = draft;
    } else if (atLimit && !draft.swap && !draft.leave) {
        ui.specialDraft[key] = draft;
    } else {
        ui.staged[key] = { to: 'mat', ...draft };
        delete ui.specialDraft[key];
        ui.selected = handItems().find((x) => !ui.staged[x.key])?.key ?? null;
    }
    render({ force: true });
}

function placeSelected(to, cup) {
    const item = heldIngredient();
    if (!item) return;
    if (to === 'cup') {
        const room = glassRoom(cup);
        if (isSpecial(item.name) && room.specials < 1) {
            toast(`Glass ${cup + 1} has two specials already: that's the limit.`, 'error');
            return;
        }
        if (!isSpecial(item.name) && room.base < 1) {
            toast(`Glass ${cup + 1} is full: five spirits and mixers is the limit.`, 'error');
            return;
        }
    }
    ui.staged[item.key] = { to, cup };
    ui.selected = handItems().find((it) => !ui.staged[it.key])?.key ?? null;
    render({ force: true });
}

// Room left in one of your glasses, counting what you've placed but not sent.
function glassRoom(cup) {
    const all = [...mine().cups[cup].ingredients, ...stagedTo('cup', cup).map((it) => it.name)];
    const specials = all.filter(isSpecial).length;
    return { base: CUP_SIZE - (all.length - specials), specials: GLASS_SPECIALS - specials };
}

function finishPlacing({ then } = {}) {
    const items = handItems();
    if (items.some((it) => !ui.staged[it.key])) {
        toast('Put everything in your hand into a glass or your mouth first.', 'error');
        return;
    }
    const assignments = items.map((it) => {
        const where = ui.staged[it.key];
        const a = {
            ingredient: it.name,
            source: it.source,
            disposition: where.to === 'cup' ? 'cup' : 'drink',
            cup_index: where.to === 'cup' ? where.cup : 0,
        };
        if (it.source === 'display') a.display_index = displayIndexAtSend(it, items);
        if (where.to === 'mat') {
            if (where.choice) a.special_type = where.choice;
            if (where.swap) a.swap_special = where.swap;
        }
        return a;
    });
    const drinks = items.filter((it) => ui.staged[it.key].to === 'mouth').map((it) => it.name);
    const finishing = mine().take_count - gs().ingredients_taken_this_turn - items.length === 0;
    const run = () => act(() => api.takeIngredients(gameId, assignments), {
        after: (result) => {
            ui.picks = [];
            ui.specialPicks = [];
            ui.staged = {};
            ui.selected = null;
            for (const record of result?.move?.taken ?? []) {
                if (record.disposition !== 'special') continue;
                const got = SPECIALS[record.special_type]?.label;
                if (!got) toast('You left the special. Its token goes back in the bag.');
                else if (record.swapped) toast(`${got} is on your mat; ${SPECIALS[record.swapped]?.label} went back.`);
                else toast(`${got} is on your mat.`);
            }
            const status = result?.game_state?.player_states?.[me.id]?.status;
            if (status === 'hospitalised') toast('You passed out and went to hospital. You are out of the game.', 'error');
            if (status === 'wet') toast('Your bladder gave way. You are out of the game.', 'error');
        },
    }).then((result) => { if (result && then && myTurn() && takeLeft() > 0) then(); });
    const ps = mine();
    const overflow = ps.bladder.length + drinks.length > ps.bladder_capacity;
    const hospital = finishing && drunkAfter(drinks) > MAX_DRUNK;
    if (overflow || hospital) {
        ask(overflow ? 'That overflows your bladder and puts you out of the game.' : 'That much drink puts you in hospital and out of the game.', [
            { label: 'Drink it anyway', onclick: run, kind: 'danger' },
            { label: 'Think again', onclick: () => { ui.prompt = null; render({ force: true }); } },
        ]);
        return;
    }
    run();
}

// The server takes display tokens one at a time, so a slot further along the
// display moves down by one for each earlier slot taken before it.
function displayIndexAtSend(item, items) {
    const earlier = items.filter((x) => x.source === 'display' && items.indexOf(x) < items.indexOf(item));
    return item.slotIndex - earlier.filter((x) => x.slotIndex < item.slotIndex).length;
}

function sell(params) {
    const body = { cup_index: params.cup_index, declared_specials: params.declared_specials ?? [] };
    if (params.additional_cups) body.additional_cups = params.additional_cups;
    act(() => api.sellCup(gameId, body), {
        after: (result) => {
            const earned = result?.move?.points_earned;
            const served = (result?.move?.orders ?? []).map((o) => `${o.name} (+${o.bonus})`);
            if (earned !== undefined) {
                toast(`Sold for ${plural(earned, 'point')}.${served.length ? ` Order served: ${served.join(', ')}.` : ''}`);
            }
        },
    });
}

function drinkCup(cupIndex) {
    const ps = mine();
    const contents = ps.cups[cupIndex].ingredients;
    const run = () => act(() => api.drinkCup(gameId, cupIndex));
    const overflow = ps.bladder.length + contents.length > ps.bladder_capacity;
    const hospital = drunkAfter(contents) > MAX_DRUNK;
    ask(overflow ? `Drinking glass ${cupIndex + 1} overflows your bladder and puts you out.`
        : hospital ? `Drinking glass ${cupIndex + 1} puts you in hospital and out of the game.`
            : `Drink everything in glass ${cupIndex + 1}? That's your action for the turn.`, [
        { label: 'Drink it', onclick: run, kind: overflow || hospital ? 'danger' : 'go' },
        { label: 'Keep it', onclick: () => { ui.prompt = null; render({ force: true }); } },
    ]);
}

function wee() {
    act(() => api.goForAWee(gameId), { after: () => toast('Much better. One level more sober.') });
}

function claim(card) {
    const options = actionsOf('claim_card').filter((a) => a.params.card_id === card.id);
    if (!options.length) return;
    const points = CARD_KINDS[card.card_type]?.points ?? 0;
    const send = (params) => act(() => api.claimCard(gameId, params), {
        after: (result) => { if (result) toast(`${card.name} is yours: ${plural(points, 'point')}.`); },
    });
    const back = { label: 'Leave it', onclick: () => { ui.prompt = null; render({ force: true }); } };
    if (card.card_type === 'cup_doubler') {
        // Any spirit with three in your bladder meets the cost; only the glass matters
        const byGlass = new Map();
        for (const a of options) if (!byGlass.has(a.params.cup_index)) byGlass.set(a.params.cup_index, a);
        ask(`${card.name}: which glass does it go on for good? Your bladder keeps what you've drunk.`, [
            ...[...byGlass.values()].map((a) => ({
                label: `Glass ${a.params.cup_index + 1}`,
                onclick: () => send(a.params),
                kind: 'go',
            })),
            back,
        ]);
        return;
    }
    const free = isFree('claim_card') ? ' It doesn’t use your action.' : '';
    const extra = card.card_type === 'store'
        ? ` All the ${ING[card.spirit_type].label} in your bladder moves onto the card.`
        : card.card_type === 'ice'
            ? ` It comes with ${plural(ICE_TOKENS, 'ice token')}, each for one double on the rocks.`
            : ' Your bladder keeps what you\u2019ve drunk.';
    ask(`Claim ${card.name} for ${plural(points, 'point')}?${extra}${free}`, [
        { label: 'Claim it', onclick: () => send(options[0].params), kind: 'go' },
        back,
    ]);
}

function reserve(card) {
    const option = actionsOf('reserve_order').find((a) => a.params.card_id === card.id);
    if (!option) return;
    ask(`Reserve the ${card.name} order? Only you can serve it, for +${card.bonus}, and a new order is dealt in its place. You can't reserve another until you've served it. This is free, once a turn.`, [
        { label: 'Reserve it', onclick: () => act(() => api.reserveOrder(gameId, card.id), { after: (r) => { if (r) toast(`The ${card.name} order is yours to serve.`); } }), kind: 'go' },
        { label: 'Leave it', onclick: () => { ui.prompt = null; render({ force: true }); } },
    ]);
}

function clearRow(position) {
    const orders = position === 2;
    ask(orders
        ? 'Clear the orders? All three are discarded and three new ones are dealt. This is free, once a turn.'
        : 'Swipe the ability cards? They are all discarded and a fresh row is dealt. This is free, once a turn.', [
        { label: orders ? 'Clear the orders' : 'Swipe them', onclick: () => act(() => api.refreshCardRow(gameId, position)), kind: 'go' },
        { label: 'Leave them', onclick: () => { ui.prompt = null; render({ force: true }); } },
    ]);
}

function storeDrink(cardIndex) {
    act(() => api.drinkStoredSpirit(gameId, cardIndex, 1));
}

function storePour(cardIndex, cupIndex) {
    act(() => api.useStoredSpirit(gameId, cardIndex, cupIndex));
}

function endTurn() {
    act(() => api.endTurn(gameId));
}

// Calling the game off (host) or leaving it asks first, right by the
// button: it can happen on anyone's turn.
function askLeave(kind) {
    ui.leaving = kind;
    render({ force: true });
    document.querySelector('[data-k="leave-yes"]')?.focus();
}

function leave() {
    const kind = ui.leaving;
    ui.leaving = null;
    act(() => (kind === 'cancel' ? api.cancel(gameId) : api.quit(gameId)), {
        after: () => refresh().catch(() => {}),
    });
}

function leaveConfirm() {
    if (!ui.leaving) return null;
    const cancel = ui.leaving === 'cancel';
    const inLobby = game.status === 'NEW';
    return h('div.leave-confirm', { role: 'group', 'aria-label': cancel ? 'Call off the game' : 'Leave the game' },
        h('p', {
            text: cancel
                ? (inLobby ? 'Call off this game? Everyone seated goes back to the games list.' : 'Call off the game for everyone? No one wins.')
                : 'Leave the game? You can’t come back to it; the others play on.',
        }),
        h('div.prompt-choices', {},
            h('button.btn.danger', { type: 'button', onclick: leave, text: cancel ? 'Call it off' : 'Leave the game', 'data-k': 'leave-yes' }),
            h('button.btn', { type: 'button', onclick: () => { ui.leaving = null; render({ force: true }); }, text: 'Stay', 'data-k': 'leave-no' })));
}

function proposeUndo() {
    act(async () => {
        await api.proposeUndo(gameId);
        await refresh();
        toast('Asked the table to take back the last move.');
        return null;
    });
}

// "Ana asked to take back: Ben drew 2 from the bag."
function undoQuestion(undo) {
    const who = nameOf(undo.proposed_by);
    const target = undo.target_move_number == null ? null
        : moves.find((m) => m.turn_number === undo.target_turn_number && m.move_number === undo.target_move_number);
    if (!target) return `${who} asked to take back the last move.`;
    return `${who} asked to take back: ${describeMove(target, nameOf)}.`;
}

function voteUndo(vote) {
    act(async () => {
        await api.voteUndo(gameId, game.pending_undo.id, vote);
        await refresh();
        return null;
    });
}

// ─── The turn bar ───────────────────────────────────────────────────────────

function turnbar() {
    const bar = $('turnbar');
    const state = gs();
    const kids = [];
    let tone = 'wait';
    let headline;
    let detail = '';

    if (game.status === 'NEW') {
        headline = game.host === me?.id ? 'Seat your players, then open the bar' : 'Waiting for the host to open the bar';
    } else if (state.winner) {
        tone = state.winner === me.id ? 'win' : 'wait';
        headline = state.winner === me.id ? 'You won!' : `${seatName(state.winner)} won the game`;
        detail = winReason(state)?.text ?? '';
    } else if (game.status === 'ENDED') {
        headline = 'This game was called off';
    } else if (myTurn()) {
        tone = 'you';
        headline = 'Your turn';
        const left = mine().take_count - state.ingredients_taken_this_turn;
        const hand = handItems();
        if (hand.length) {
            const unplaced = hand.filter((it) => !ui.staged[it.key]).length;
            const held = hand.find((it) => it.key === ui.selected);
            detail = !unplaced && takeLeft() > 0 ? `Take ${plural(takeLeft(), 'more ingredient')}: tap tokens on the display or the specials tray, or draw from the bag.`
                : !unplaced ? 'Everything is placed. Press "Done placing" on your mat.'
                : held && isSpecialToken(held) ? 'Decide what to do with the special in your hand.'
                    : `Tap a glass or your mouth to put down the ${held ? ING[held.name].label : 'token'} you're holding.`;
        } else if (takeUnderway()) {
            detail = `Take ${plural(left, 'more ingredient')}: tap tokens on the display or the specials tray, or draw from the bag.`;
        } else if (state.main_action_taken_this_turn) {
            detail = 'Main action done. Use a free action or end your turn.';
        } else if (valid.can_end_turn) {
            // A free-action card's action stood in for the main action
            const used = state.free_actions_used_this_turn ?? [];
            const left = [
                used.includes('take_ingredients') ? null : `take ${plural(mine().take_count, 'ingredient')}`,
                used.includes('sell_cup') ? null : 'sell',
                'drink a glass',
                used.includes('go_for_a_wee') ? null : 'wee',
            ].filter(Boolean);
            const last = left.pop();
            const list = left.length ? `${left.join(', ')} or ${last}` : last;
            detail = `Free action done. ${list[0].toUpperCase()}${list.slice(1)}, or end your turn.`;
        } else {
            detail = `Take ${plural(mine().take_count, 'ingredient')}, sell, drink a glass or wee.`;
        }
    } else {
        headline = `${seatName(state.player_turn)} is playing`;
        const ps = mine();
        if (ps && ps.status !== 'active') detail = ps.status === 'hospitalised' ? 'You’re in hospital, out of this game.' : 'You wet yourself and are out of this game.';
    }
    if (state?.last_round && !state.winner && game.status === 'STARTED') detail = `${detail} Last round: everyone gets one more turn.`.trim();

    kids.push(h('div.turn-words', {},
        h('p.turn-head', { text: headline }),
        detail ? h('p.turn-detail', { text: detail }) : null));
    const strip = myTurn() ? actionStrip() : null;

    const buttons = [];
    if (myTurn() && valid.can_end_turn && !handItems().length) {
        buttons.push(h('button.btn.go', { type: 'button', onclick: endTurn, text: 'End turn', 'data-k': 'end-turn' }));
    }
    if (game.status !== 'NEW') {
        const sheets = [['menu', 'Drinks menu'], ['rules', 'Rules']];
        if (hasRecap()) sheets.unshift(['recap', 'Since your last turn']);
        for (const [sheet, label] of sheets) {
            buttons.push(h('button.btn.tiny.sheet-btn', {
                type: 'button', text: label, 'data-k': `open-${sheet}`,
                cls: ui.sheet === sheet ? 'is-open' : '',
                'aria-expanded': String(ui.sheet === sheet), 'aria-controls': 'sheet',
                onclick: () => toggleSheet(sheet),
            }));
        }
    }
    if (buttons.length) kids.push(h('div.turn-buttons', {}, buttons));
    if (strip) kids.push(strip);

    const undo = game.pending_undo;
    if (undo && undo.status === 'pending') {
        const voted = (undo.votes ?? {})[me.id] !== undefined;
        kids.push(h('div.prompt', { role: 'group', 'aria-label': 'Undo request' },
            h('p', { text: undoQuestion(undo) }),
            voted ? h('p.prompt-note', { text: 'Waiting for everyone to answer.' })
                : h('div.prompt-choices', {},
                    h('button.btn.go', { type: 'button', onclick: () => voteUndo('agree'), text: 'Agree', 'data-k': 'undo-yes' }),
                    h('button.btn', { type: 'button', onclick: () => voteUndo('disagree'), text: 'Disagree', 'data-k': 'undo-no' }))));
    }
    if (ui.prompt) {
        kids.push(h('div.prompt', { role: 'group', 'aria-label': 'Question' },
            h('p', { text: ui.prompt.text }),
            h('div.prompt-choices', {}, ui.prompt.choices.map((c, i) => h('button.btn', {
                type: 'button', cls: c.kind, onclick: c.onclick, text: c.label, 'data-k': `prompt-${i}`,
            })))));
    }
    bar.className = `turnbar tone-${tone}`;
    bar.replaceChildren(...kids);
}

// The free actions you could use right now; nothing else (the line above
// already says whether your main action is still to do).
function actionStrip() {
    const state = gs();
    const ps = mine();
    const used = new Set(state.free_actions_used_this_turn ?? []);
    const open = new Set(valid.free_actions_left ?? []);
    const mainDone = state.main_action_taken_this_turn;
    const cardFree = new Set(ps.cards.filter((c) => c.card_type === 'free_action').map((c) => c.free_action_type));
    const clearRowOf = { refresh_orders_row: 2, refresh_ability_row: 3 };
    const tiles = [];
    for (const [type, label] of Object.entries(FREE_ACTIONS)) {
        const always = type === 'claim_card' || type === 'reserve_order' || type in clearRowOf;
        if ((!always && !cardFree.has(type)) || used.has(type)) continue;
        const row = clearRowOf[type];
        const usable = row
            ? actionsOf('refresh_card_row').some((a) => a.params.row_position === row)
            : type === 'reserve_order' ? actionsOf('reserve_order').length > 0
                : open.has(type) || (!mainDone && can(type));
        if (usable) tiles.push(h('li.act', { text: label }));
    }
    if (!tiles.length) return null;
    return h('ul.action-strip', { 'aria-label': 'Free actions you can use now' },
        h('li.act-lead', { text: 'Free now:' }), tiles);
}

// ─── Cards ──────────────────────────────────────────────────────────────────

function bladderCounts(ps) {
    const counts = {};
    for (const i of ps?.bladder ?? []) counts[i] = (counts[i] ?? 0) + 1;
    return counts;
}

// How many of your cost tokens you already have, for hollowing out the rest.
function costHave(card, ps) {
    if (!ps) return Infinity;
    const have = bladderCounts(ps);
    if (card.card_type === 'cup_doubler' || card.card_type === 'ice') return Math.max(0, ...SPIRITS.map((s) => have[s] ?? 0));
    return have[cardCost(card)[0]] ?? 0;
}

function costCaption(card) {
    const cost = cardCost(card);
    if (card.card_type === 'order') return 'Wanted';
    if (card.card_type === 'cup_doubler') return '3 of one spirit';
    if (card.card_type === 'ice') return '2 of one spirit';
    return `${cost.length} ${ING[cost[0]]?.label.replace(' water', '') ?? ''}`;
}

const STAR = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 1.6l3 6.6 7.2.8-5.4 4.9 1.5 7.1L12 17.4 5.7 21l1.5-7.1L1.8 9l7.2-.8z" fill="#f4c537" stroke="#6b4a0c" stroke-width="1.1" stroke-linejoin="round"/><path d="M12 4.4l2.2 4.8 5.2.6" fill="none" stroke="#fff3c2" stroke-width=".9" stroke-linecap="round"/></svg>';

// The token a card is about, drawn big in its art: the spirit or mixer.
const cardSubject = (card) => card.spirit_type ?? card.mixer_type ?? null;

// Each card's painted scene (static/bar/img/cards): one per kind, and the
// doublers and free-action cards each have their own.
const FREE_ACTION_ART = { Entrepreneur: 'entrepreneur', 'Greedy Bartender': 'greedy', 'Weak Bladder': 'weak-bladder' };

function cardArt(card) {
    if (card.card_type === 'cup_doubler') return /umbrella/i.test(card.name) ? 'doubler-umbrella' : 'doubler-straw';
    if (card.card_type === 'free_action') return FREE_ACTION_ART[card.name] ?? 'entrepreneur';
    if (card.card_type === 'ice') return 'refresher'; // a glass over ice
    return ['karaoke', 'store', 'refresher', 'specialist', 'order'].includes(card.card_type) ? card.card_type : 'order';
}

// A card laid out like the printed ones: Greek-key border, art panel with the
// cost badge and points star, name ribbon, kind, and the rule in a frame.
function cardFace(card, { claimable, owner, index, compact, pile } = {}) {
    const kind = CARD_KINDS[card.card_type] ?? { label: 'Card', points: 0 };
    const isOrder = card.card_type === 'order';
    const ps = owner || isOrder ? null : (game.status === 'STARTED' && mine()?.status === 'active' ? mine() : null);
    const cost = cardCost(card);
    const have = costHave(card, ps);
    const short = Math.max(0, cost.length - have);
    const label = isOrder
        ? `${owner ? 'Reserved order' : 'Order'}: ${card.name}. ${cardText(card)}${owner ? ` Only ${owner === me.id ? 'you' : seatName(owner)} can serve it.` : ''}${claimable ? ' You can reserve it.' : ''}`
        : `${card.name}, ${kind.label} card, ${plural(kind.points, 'point')}. ${cardText(card)} Costs ${costCaption(card)} in your bladder${card.card_type === 'karaoke' ? ', and Drunk Level 3 or more' : ''}.${ps && short ? ` You need ${short} more.` : ''}${claimable ? ' You can claim it.' : ''}`;
    const subject = isOrder ? null : cardSubject(card);
    const specials = isOrder ? orderRecipe(card).specials : [];

    const face = h(claimable ? 'button.card' : 'div.card', {
        cls: `kind-${card.card_type}${claimable ? ' is-claimable' : ''}${compact ? ' is-compact' : ''}`,
        type: claimable ? 'button' : undefined,
        onclick: claimable ? () => (isOrder ? reserve(card) : claim(card)) : undefined,
        'aria-label': label,
        role: claimable ? undefined : 'group',
        'data-k': claimable ? `card-${card.id}` : undefined,
        'data-m': `card-${card.id}`,
        'data-pile': pile,
    },
    h('span.card-art', { 'aria-hidden': 'true', style: { '--art': `url("/static/bar/img/cards/${cardArt(card)}.webp")` } },
        subject ? h('span.card-subject', {}, token(subject, { print: true })) : null,
        h('span.card-costbadge', { cls: `${ps && short ? 'is-short' : ''}${isOrder ? ' is-order' : ''}` },
            h('span.card-costtoks', {},
                cost.map((name, i) => token(name, { print: true, state: i >= have ? 'missing' : undefined })),
                specials.map((sp) => token(sp, { print: true }))),
            h('span.card-costcap', { text: costCaption(card) })),
        h('span.card-star', {},
            h('span.card-star-shape', { svg: STAR }),
            h('span.card-star-num', { text: isOrder ? `+${card.bonus}` : kind.points }),
            h('span.card-star-cap', { text: isOrder ? 'Bonus' : 'Points' }))),
    h('span.card-ribbon', {}, h('span.card-name', { text: card.name, style: { '--len': String(card.name.length) } })),
    h('span.card-kind', { text: kind.label }),
    compact ? null : h('span.card-rule', {}, h('span', { text: cardText(card) })));

    if (card.card_type === 'store' && owner) {
        face.append(h('span.card-store', { 'aria-label': `${plural(card.stored_spirits.length, 'spirit')} stored`, 'data-loc': `store-${card.id}` },
            card.stored_spirits.length
                ? card.stored_spirits.map((s) => token(s))
                : h('span.card-store-empty', { text: 'Nothing stored' })));
        if (owner === me.id && index !== undefined) {
            const drink = actionsOf('drink_stored_spirit').some((a) => a.params.store_card_index === index && a.params.count === 1);
            const pours = actionsOf('use_stored_spirit').filter((a) => a.params.store_card_index === index);
            if (drink || pours.length) {
                face.append(h('span.card-actions', {},
                    drink ? h('button.btn.tiny', { type: 'button', onclick: () => storeDrink(index), text: 'Drink one', 'data-k': `sdrink-${index}` }) : null,
                    pours.map((a) => h('button.btn.tiny', {
                        type: 'button', onclick: () => storePour(index, a.params.cup_index),
                        text: `Pour into glass ${a.params.cup_index + 1}`, 'data-k': `spour-${index}-${a.params.cup_index}`,
                    }))));
            }
        }
    }
    if (card.card_type === 'ice' && owner) {
        // The ice left on it: each sells one double on the rocks
        const left = card.ice_tokens ?? 0;
        face.append(h('span.card-ice', { role: 'img', 'aria-label': left ? `${plural(left, 'ice token')} left` : 'All the ice is used' },
            Array.from({ length: ICE_TOKENS }, (_, i) => h('span.ice-cube', { cls: i < left ? '' : 'is-melted' }))));
    }
    return face;
}

function cardBack(count, label, word = 'Bartenders of Corfu', pile) {
    return h('div.pile', { role: 'img', 'aria-label': label, 'data-loc': pile ? `pile-${pile}` : undefined },
        count ? h('div.card.card-back', {}, h('span.back-mark', { text: word })) : h('div.card-space'),
        h('span.pile-count', { text: count ? plural(count, 'card') : 'Empty' }));
}

function renderMarket() {
    const state = gs();
    const claimable = new Set([...actionsOf('claim_card'), ...actionsOf('reserve_order')].map((a) => a.params.card_id));
    const clearable = new Set(actionsOf('refresh_card_row').map((a) => a.params.row_position));
    const rowOf = (position) => state.card_rows.find((r) => r.position === position) ?? { cards: [] };
    // New cards in a row are dealt from its pile (the karaoke stage has none)
    const PILES = { 2: 'orders', 3: 'abilities' };
    const cells = (position, size) => {
        const row = rowOf(position);
        return Array.from({ length: Math.max(size, row.cards.length) }, (_, i) => (row.cards[i]
            ? cardFace(row.cards[i], { claimable: claimable.has(row.cards[i].id), pile: PILES[position] })
            : h('div.card-space', { role: 'img', 'aria-label': 'Empty slot' })));
    };
    const tag = (title, note, position, buttonText) => h('div.row-tag', {},
        h('span', { text: title }),
        position && clearable.has(position)
            ? h('button.btn.tiny', { type: 'button', onclick: () => clearRow(position), text: buttonText, 'data-k': `clear-${position}` })
            : h('span.row-note', { text: note }));

    // Games dealt before the karaoke cards joined the ability deck keep
    // their karaoke row.
    const stage = state.card_rows.some((r) => r.position === 1);
    const abilitySize = stage ? 3 : 5;
    return h('section.market', { 'aria-label': 'Cards', cls: stage ? '' : 'has-five' },
        stage ? h('div.card-row.is-karaoke', { 'aria-label': 'Karaoke stage', role: 'group' },
            tag('Karaoke stage', 'Sing at Drunk Level 3+ with 2 of the song’s spirit. Three songs wins.'),
            h('div.row-cards', {}, cells(1, 3))) : null,
        h('div.card-row', { 'aria-label': 'Orders', role: 'group' },
            tag('Orders', 'Sell what they want for the bonus. Tap one to reserve it for yourself (free). Clear at Drunk Level 2+ (free).', 2, 'Clear (free)'),
            h('div.row-cards', {}, cells(2, 3)),
            cardBack(state.order_deck_size ?? 0, `Order deck, ${plural(state.order_deck_size ?? 0, 'order')}`, 'Orders', 'orders')),
        h('div.card-row.is-abilities', { 'aria-label': 'Ability and karaoke cards', role: 'group', cls: stage ? '' : 'is-five' },
            tag('Ability cards', 'Karaoke songs turn up here too. Swipe at Drunk Level 3+ (free).', 3, 'Swipe (free)'),
            h('div.row-cards', {}, cells(3, abilitySize)),
            cardBack(state.deck_size, `Ability deck, ${plural(state.deck_size, 'card')}`, 'Abilities', 'abilities')));
}

// ─── Bag and open display ───────────────────────────────────────────────────

function renderSupply() {
    const state = gs();
    const taking = can('take_ingredients');
    const pendingDraw = state.bag_draw_pending.length > 0;
    const left = taking ? takeLeft() : 0;
    // Specials that come out of the bag go to the tray, so only spirits and
    // mixers can be drawn.
    const drawable = state.bag_contents.filter((n) => !isSpecial(n)).length;
    // With a blind draw all placed, drawing again puts it down first.
    const pendingPlaced = pendingDraw && handItems().every((it) => ui.staged[it.key]);
    const maxDraw = taking && (!pendingDraw || pendingPlaced) ? Math.min(left, drawable) : 0;

    const display = h('div.display', { role: 'group', 'aria-label': 'Open display', 'data-loc': 'display' },
        Array.from({ length: 5 }, (_, i) => {
            const name = state.open_display[i];
            if (!name) return slot(null, 'is-empty');
            const face = displayFace(i);
            const what = tokenLabel(name, face);
            const picked = ui.picks.includes(i);
            if (picked) {
                return slot(tableToken(name, face, {
                    state: 'lifted', key: `disp-${i}`,
                    label: `${what} is in your hand. Tap to put it back.`,
                    onclick: () => pickFromDisplay(i),
                }), 'is-lifted');
            }
            const canPick = taking && left > 0;
            return slot(tableToken(name, face, {
                key: `disp-${i}`,
                label: canPick ? `Take the ${what}` : what,
                onclick: canPick ? () => pickFromDisplay(i) : undefined,
                state: canPick ? 'takeable' : undefined,
            }));
        }));

    const bag = h('div.bag-wrap', {},
        h('div.bag', { role: 'img', 'aria-label': `The bag, ${plural(state.bag_contents.length, 'ingredient')} inside`, 'data-loc': 'bag' },
            h('span.bag-body', {}, h('span.bag-count', { text: state.bag_contents.length }), h('span.bag-word', { text: 'in the bag' }))),
        maxDraw > 0
            ? h('div.draws', { role: 'group', 'aria-label': 'Draw blind from the bag' },
                h('span.draws-label', { text: 'Draw blind' }),
                Array.from({ length: maxDraw }, (_, i) => h('button.btn.tiny', {
                    type: 'button', onclick: () => drawFromBag(i + 1), text: i + 1,
                    'aria-label': `Draw ${i + 1} from the bag`, 'data-k': `draw-${i + 1}`,
                })))
            : taking && pendingDraw ? h('p.bag-note', { text: 'Place what you drew before drawing again.' }) : null);

    const tray = specialsTray();
    const canPick = taking && left > 0;
    const specials = h('div.specials-tray', { role: 'group', 'aria-label': 'Specials tray' },
        h('div.zone-head', {},
            h('span.zone-name', { text: 'Specials tray' }),
            h('span.zone-count', { text: tray.length ? 'Into a glass, or drink it' : '' })),
        h('div.specials-tray-row', { 'data-loc': 'tray' },
            tray.length
                ? tray.map((name, i) => {
                    const what = ING[name]?.label ?? name;
                    const picked = ui.specialPicks.includes(i);
                    return slot(token(name, {
                        key: `spec-${i}`,
                        state: picked ? 'lifted' : canPick ? 'takeable' : undefined,
                        label: picked ? `${what} is in your hand. Tap to put it back.` : canPick ? `Take the ${what}` : what,
                        onclick: picked || canPick ? () => pickFromSpecials(i) : undefined,
                    }), picked ? 'is-lifted' : '');
                })
                : h('span.zone-empty', { text: 'Specials that come out of the bag wait here.' })));

    return h('section.supply', { 'aria-label': 'Ingredients' }, bag, display, specials);
}

// ─── Score track ────────────────────────────────────────────────────────────

function renderScoreTrack() {
    const seats = seatOrder();
    const target = gs().score_to_win ?? 40;
    const cells = Array.from({ length: target + 1 }, (_, n) => {
        const here = seats.filter((pid) => Math.min(target, gs().player_states[pid].points) === n);
        return h('li.score-cell', { cls: n % 5 === 0 ? 'is-five' : '' },
            n % 5 === 0 || n === target ? h('span.score-num', { text: n === target ? `${target}+ last round` : n, 'aria-hidden': 'true' }) : null,
            here.map((pid) => h('span.pawn', {
                'data-m': `score-${pid}`,
                style: { '--seat': seatColour(pid) }, role: 'img',
                'aria-label': `${seatName(pid)}: ${plural(gs().player_states[pid].points, 'point')}`,
            })));
    });
    return h('section.score', { 'aria-label': 'Score track' },
        h('h2.plaque', { text: 'Score track' }),
        h('ol.score-track', {}, cells));
}

// ─── Player mats ────────────────────────────────────────────────────────────

// The cup doubler cards on a glass. Games from before cards remembered
// their glass just know the glass is doubled: they get a straw.
function doublersOn(ps, cupIndex) {
    if (!ps.cups[cupIndex].has_cup_doubler) return [];
    const placed = (ps.cards ?? []).filter((c) => c.card_type === 'cup_doubler');
    const here = placed.filter((c) => c.cup_index === cupIndex);
    if (here.length) return here;
    const unplaced = placed.filter((c) => c.cup_index == null);
    return unplaced.length ? unplaced.slice(0, 1) : [{ name: 'Bendy Straw' }];
}

function doublerPicture(card, cupIndex) {
    if (/umbrella/i.test(card.name)) return h('span.umbrella', { svg: UMBRELLA, 'aria-hidden': 'true' });
    const look = strawLook(`${gameId}:${card.id ?? cupIndex}`);
    return h('span.straw', {
        'aria-hidden': 'true',
        cls: `is-${look.shape}`,
        style: { '--straw': look.colour.tube, '--straw-dark': look.colour.dark, '--straw-hi': look.colour.hi },
    },
    h('span.straw-top', { svg: strawTop(look) }),
    h('span.straw-shaft'));
}

// The two glass pictures (static/bar/img/glass-N.webp): their size, where
// the circles drawn on them are (centres, in % of the picture; base spaces
// fill bottom-left, bottom-right, middle-left, middle-right, top) and how
// much of the picture the handle takes beside the glass's body.
const GLASS_ART = [
    {
        src: '/static/bar/img/glass-1.webp', w: 314, h: 505, bodyLeft: 26.8, bodyRight: 0.6,
        specials: [[47.74, 22.89], [79.86, 22.78]],
        label: [63.8, 11.6],
        base: [[46.78, 84.67], [78.49, 84.59], [47.99, 66.08], [79.41, 66.09], [62.94, 46.37]],
    },
    {
        src: '/static/bar/img/glass-2.webp', w: 313, h: 503, bodyLeft: 1, bodyRight: 28.8,
        specials: [[20.76, 23.61], [53.65, 23.29]],
        label: [37.2, 11.9],
        base: [[21.55, 84.25], [53.77, 84.55], [20.86, 66.17], [53.65, 66.14], [36.61, 46.37]],
    },
];

function glass(pid, cupIndex, { interactive }) {
    const ps = gs().player_states[pid];
    const cup = ps.cups[cupIndex];
    const incoming = interactive ? stagedTo('cup', cupIndex) : [];
    const held = interactive ? heldIngredient() : null;
    const placing = !!held;
    const space = interactive ? glassRoom(cupIndex) : null;
    const room = placing && (isSpecial(held.name) ? space.specials > 0 : space.base > 0);
    const staged = (it) => token(it.name, {
        state: 'placed', key: `staged-${it.key}`, from: `hand-${it.key}`,
        label: `${ING[it.name].label} going into glass ${cupIndex + 1}. Tap to pick it back up.`,
        onclick: () => selectInHand(it.key),
    });
    // Spirits and mixers fill the glass; specials have their own two
    // spaces at the top of it.
    // The last few in the glass may have gone in earlier this turn.
    const freshFrom = cup.ingredients.length - (takenThisTurn(pid).cups[cupIndex] ?? 0);
    const sitting = cup.ingredients.map((name, i) => ({ name, fresh: i >= freshFrom }));
    const settled = ({ name, fresh }) => token(name, fresh ? { state: 'fresh', label: `${tokenLabel(name)}${FRESH}` } : {});
    const contents = [
        ...sitting.filter((x) => !isSpecial(x.name)).map(settled),
        ...incoming.filter((it) => !isSpecial(it.name)).map(staged),
    ];
    const garnish = [
        ...sitting.filter((x) => isSpecial(x.name)).map(settled),
        ...incoming.filter((it) => isSpecial(it.name)).map(staged),
    ];
    // Each space sits over one of the circles drawn on the glass.
    const art = GLASS_ART[cupIndex];
    const placed = (node, [x, y]) => { node.style.left = `${x}%`; node.style.top = `${y}%`; return node; };
    const layers = Array.from({ length: CUP_SIZE }, (_, i) => placed(slot(contents[i] ?? null, contents[i] ? '' : 'is-empty'), art.base[i]));
    const specialSpaces = h('span.glass-specials', {},
        placed(h('span.glass-specials-label', { text: 'Specials only' }), art.label),
        Array.from({ length: GLASS_SPECIALS }, (_, i) => placed(slot(garnish[i] ?? null, garnish[i] ? '' : 'is-empty'), art.specials[i])));

    const vessel = h(room ? 'button.glass' : 'div.glass', {
        cls: `${room ? 'is-target' : ''}${cup.has_cup_doubler ? ' has-doubler' : ''}`,
        type: room ? 'button' : undefined,
        onclick: room ? () => placeSelected('cup', cupIndex) : undefined,
        'aria-label': `Glass ${cupIndex + 1}: ${cup.ingredients.length ? cup.ingredients.map((i) => ING[i].label).join(', ') : 'empty'}${cup.has_cup_doubler ? `, scores double (${doublersOn(ps, cupIndex).map((c) => c.name).join(' and ')})` : ''}${room ? '. Tap to put the token here.' : ''}`,
        'data-k': room ? `glass-${cupIndex}` : undefined,
    },
    h('span.glass-body', {
        'data-loc': `glass-${pid}-${cupIndex}`,
        style: {
            '--art': `url("${GLASS_ART[cupIndex].src}")`,
            '--art-ratio': `${GLASS_ART[cupIndex].w} / ${GLASS_ART[cupIndex].h}`,
            '--art-w': String(GLASS_ART[cupIndex].w),
            '--body-left': `${GLASS_ART[cupIndex].bodyLeft}%`,
            '--body-right': `${GLASS_ART[cupIndex].bodyRight}%`,
        },
    }, ...doublersOn(ps, cupIndex).map((c) => doublerPicture(c, cupIndex)), layers, specialSpaces),
    h('span.glass-foot', { 'aria-hidden': 'true' }));

    const buttons = [];
    if (interactive && !handItems().length) {
        for (const a of actionsOf('sell_cup').filter((x) => x.params.cup_index === cupIndex && !x.params.additional_cups)) {
            const specials = a.params.declared_specials ?? [];
            const name = drinkName(cup.ingredients, specials);
            const order = a.params.order ? ` (+${a.params.order_bonus} order)` : '';
            buttons.push(h('button.btn.go.tiny', {
                type: 'button', onclick: () => sell(a.params), 'data-k': `sell-${cupIndex}-${specials.join('-')}`,
                'aria-label': `Sell glass ${cupIndex + 1} as ${name} for ${plural(a.params.points, 'point')}${a.params.order ? `, including +${a.params.order_bonus} for the ${a.params.order} order` : ''}`,
            }, h('strong', { text: `Sell${isOnTheRocks(cup.ingredients, specials) ? ' on the rocks' : ''} for ${a.params.points}${freeNote('sell_cup')}` }), h('span', { text: `${name}${order}` })));
        }
        if (actionsOf('drink_cup').some((a) => a.params.cup_index === cupIndex)) {
            buttons.push(h('button.btn.tiny', {
                type: 'button', onclick: () => drinkCup(cupIndex), text: 'Drink it', 'data-k': `drinkcup-${cupIndex}`,
            }));
        }
    }
    return h('div.glass-spot', {},
        vessel,
        h('span.glass-label', { text: `Glass ${cupIndex + 1}${cup.has_cup_doubler ? ', doubled' : ''}` }),
        buttons.length ? h('div.glass-actions', {}, buttons) : null);
}

// One action can sell both glasses.
function sellBoth() {
    if (handItems().length) return null;
    const options = actionsOf('sell_cup').filter((a) => a.params.additional_cups?.length);
    if (!options.length) return null;
    const cups = mine().cups;
    return h('div.sell-both', {}, options.map((a) => {
        const second = a.params.additional_cups[0];
        const orderFor = (ci) => (a.params.orders ?? []).find((o) => o.cup_index === ci);
        const label = (ci, declared) => {
            const o = orderFor(ci);
            return `${drinkName(cups[ci].ingredients, declared ?? [])}${o ? ` (+${o.bonus} order)` : ''}`;
        };
        const names = `${label(a.params.cup_index, a.params.declared_specials)} and ${label(second.cup_index, second.declared_specials)}`;
        return h('button.btn.go.tiny', {
            type: 'button', onclick: () => sell(a.params), 'data-k': `sellboth-${JSON.stringify(a.params)}`,
            'aria-label': `Sell both glasses, ${names}, for ${plural(a.params.points, 'point')}`,
        }, h('strong', { text: `Sell both for ${a.params.points}${freeNote('sell_cup')}` }), h('span', { text: names }));
    }));
}

// A pair of lips, parted into a grin: the spot you drop tokens to drink them.
const LIPS_SVG = '<svg viewBox="0 0 64 34" aria-hidden="true">'
    + '<path d="M5 15.5C15 15 24 14.5 32 15.5C40 14.5 49 15 59 15.5C51 22 43 23.5 32 23.5S13 22 5 15.5Z" fill="#3b0a13"/>'
    + '<path d="M13 15.8C21 16.4 27 16 32 16.6C37 16 43 16.4 51 15.8C47 18.6 40 19.2 32 19.2S17 18.6 13 15.8Z" fill="#fbf3ea"/>'
    + '<path d="M3 15.5C10 10 18 4.5 24.5 4.8C28 5 30.2 6.8 32 8.8C33.8 6.8 36 5 39.5 4.8C46 4.5 54 10 61 15.5C52 14.2 42 13.4 32 15C22 13.4 12 14.2 3 15.5Z" fill="#b8233a" stroke="#7a1022" stroke-width="1" stroke-linejoin="round"/>'
    + '<path d="M5 15.5C13 22 22 23.5 32 23.5S51 22 59 15.5C57 24 46 31.5 32 31.5S7 24 5 15.5Z" fill="#d23249" stroke="#7a1022" stroke-width="1" stroke-linejoin="round"/>'
    + '<path d="M21 26.5C26 28.4 38 28.4 43 26.5" fill="none" stroke="#ff9eab" stroke-width="2.2" stroke-linecap="round" opacity=".75"/>'
    + '<path d="M17 9.6C19.5 8 22 7.4 24.5 7.6" fill="none" stroke="#e8687b" stroke-width="1.6" stroke-linecap="round" opacity=".8"/>'
    + '</svg>';

function mouth() {
    const drinks = stagedTo('mouth');
    const already = gs().drunk_ingredients_this_turn ?? [];
    const placing = !!heldIngredient();
    const after = drunkAfter(drinks.map((it) => it.name));
    const node = h(placing ? 'button.mouth' : 'div.mouth', {
        cls: placing ? 'is-target' : '',
        type: placing ? 'button' : undefined,
        onclick: placing ? () => placeSelected('mouth') : undefined,
        'aria-label': placing ? 'Your mouth: tap to drink the token you are holding' : 'Your mouth',
        'data-k': placing ? 'mouth' : undefined,
    },
    h('span.lips', { 'aria-hidden': 'true', svg: LIPS_SVG }),
    h('span.mouth-word', { text: 'Drink' }));
    return h('div.mouth-spot', {},
        node,
        h('div.mouth-tokens', { 'data-loc': 'mouth' },
            // Drunk earlier this turn: already down, but they still count
            // toward how drunk the take leaves you.
            already.map((name) => token(name, { state: 'fresh', label: `${tokenLabel(name)}, drunk this turn` })),
            drinks.map((it) => token(it.name, {
                state: 'placed', key: `staged-${it.key}`, from: `hand-${it.key}`,
                label: `${ING[it.name].label} to drink. Tap to pick it back up.`,
                onclick: () => selectInHand(it.key),
            }))),
        drinks.length || already.length
            ? h('span.mouth-note', { cls: after > MAX_DRUNK ? 'is-danger' : '', text: after > MAX_DRUNK ? 'Hospital!' : `Drunk Level ${after} after this turn` })
            : null,
        soberNote(already, drinks.map((it) => it.name)));
}

// Mixers only sober you up if no spirit goes down in the same take.
function soberNote(already, drinks) {
    const all = [...already, ...drinks];
    if (!all.length) return null;
    const boozy = (i) => ING[i]?.kind === 'spirit' || BOOZY.includes(i);
    const spirit = all.find(boozy);
    const refreshers = mine().cards.some((c) => c.card_type === 'refresher');
    if (spirit) return h('span.mouth-hint', { text: `${ING[spirit].label} drunk: ${refreshers ? 'only your refresher mixers sober' : "mixers won't sober"} you this turn` });
    return h('span.mouth-hint', { text: 'No spirits yet: mixers sober you up' });
}

function bladder(pid, { interactive }) {
    const ps = gs().player_states[pid];
    const incoming = interactive ? stagedTo('mouth') : [];
    const sealed = INITIAL_BLADDER - ps.bladder_capacity;
    const freshFrom = ps.bladder.length - takenThisTurn(pid).drunk;
    const filled = [
        ...ps.bladder.map((n, i) => ({ n, fresh: i >= freshFrom })),
        ...incoming.map((it) => ({ n: it.name, staged: true })),
    ];
    const slots = Array.from({ length: INITIAL_BLADDER }, (_, i) => {
        if (i >= ps.bladder_capacity) return slot(h('span.loo', { role: 'img', 'aria-label': 'Sealed by a toilet token' }), 'is-sealed');
        const f = filled[i];
        const state = f?.staged ? 'placed' : f?.fresh ? 'fresh' : undefined;
        return slot(f ? token(f.n, { state, label: f.fresh ? `${tokenLabel(f.n)}${FRESH}` : undefined }) : null, f ? '' : 'is-empty');
    });
    const overflow = filled.length > ps.bladder_capacity;
    const full = filled.length >= ps.bladder_capacity;
    const canWee = interactive && !handItems().length && actionsOf('go_for_a_wee').length > 0;
    return h('div.bladder', {
        cls: `${full ? 'is-full' : ''}${overflow ? ' is-over' : ''}`,
        role: 'group',
        'aria-label': `Bladder: ${ps.bladder.length} of ${ps.bladder_capacity} spaces used, ${sealed} sealed`,
    },
    h('div.zone-head', {},
        h('span.zone-name', { text: 'Bladder' }),
        h('span.zone-count', { text: `${ps.bladder.length} of ${ps.bladder_capacity}` })),
    h('div.bladder-slots', { 'data-loc': `bladder-${pid}` }, slots),
    h('div.loo-reserve', { role: 'img', 'aria-label': `${plural(ps.toilet_tokens, 'toilet token')} left`, 'data-loc': `loos-${pid}` },
        Array.from({ length: ps.toilet_tokens }, () => h('span.loo')),
        h('span.reserve-word', { text: ps.toilet_tokens ? 'toilet tokens left' : 'No toilet tokens left' })),
    overflow ? h('p.zone-warn', { text: 'Overflowing!' }) : null,
    canWee ? h('button.btn.go.tiny', { type: 'button', onclick: wee, text: `Go for a wee${freeNote('go_for_a_wee')}`, 'data-k': 'wee' }) : null);
}

function drunkTrack(pid) {
    const ps = gs().player_states[pid];
    const out = ps.status === 'hospitalised';
    const steps = Array.from({ length: MAX_DRUNK + 2 }, (_, lvl) => {
        const hospital = lvl === MAX_DRUNK + 1;
        const here = hospital ? out : !out && ps.drunk_level === lvl;
        return h('li.drunk-step', { cls: `lvl-${lvl}${here ? ' is-here' : ''}` },
            hospital
                ? h('span.drunk-ambulance', { svg: AMBULANCE })
                : h('span.drunk-num', { text: lvl, 'aria-hidden': 'true' }),
            h('span.drunk-word', { text: hospital ? 'Hospital' : DRUNK_LABELS[lvl], 'aria-hidden': 'true' }),
            here ? h('span.pawn', { style: { '--seat': seatColour(pid) }, 'aria-hidden': 'true', 'data-m': `drunk-${pid}` }) : null);
    });
    const where = out ? 'in hospital' : `${DRUNK_LABELS[ps.drunk_level] ?? ''}, level ${ps.drunk_level} of ${MAX_DRUNK}`;
    return h('div.drunk', { role: 'group', 'aria-label': `Drunk Level: ${where}` },
        h('div.zone-head', {},
            h('span.zone-name', { text: 'Drunk Level' }),
            h('span.zone-count', { text: out ? 'In hospital' : `Takes ${ps.take_count} a turn` })),
        h('ol.drunk-steps', {}, steps));
}

// Specials on a player's mat: only in games started with the special dice.
function matSpecials(pid, { interactive }) {
    const ps = gs().player_states[pid];
    const incoming = interactive ? handItems().filter((it) => isSpecialToken(it) && ui.staged[it.key]) : [];
    const leaving = new Set(incoming.map((it) => ui.staged[it.key].swap).filter(Boolean));
    const arriving = incoming.map((it) => specialOf(it)).filter(Boolean);
    return h('div.specials', { role: 'group', 'aria-label': 'Specials' },
        h('div.zone-head', {},
            h('span.zone-name', { text: 'Specials' }),
            h('span.zone-count', { text: `${ps.special_ingredients.length} of ${MAX_SPECIALS}` })),
        h('div.specials-row', { 'data-loc': `matspec-${pid}` },
            ps.special_ingredients.map((s) => token(s, {
                state: leaving.has(s) ? 'ghost' : undefined,
                label: leaving.has(s) ? `${SPECIALS[s]?.label}, going back` : SPECIALS[s]?.label,
            })),
            arriving.map((s) => token(s, { state: 'placed', label: `${SPECIALS[s]?.label}, coming to your mat` })),
            !ps.special_ingredients.length && !arriving.length ? h('span.zone-empty', { text: 'None yet' }) : null));
}

// Choices for the special token you're holding: which special ("choose any")
// and, when you'd have more than two, which to give back.
function specialChoices(it) {
    const draft = ui.specialDraft[it.key] ?? {};
    const atLimit = specialsAfterHand(it.key) >= MAX_SPECIALS;
    if (it.face === 'any' && !draft.choice) {
        const options = freeSpecialTypes(it.key);
        return h('div.special-choice', { role: 'group', 'aria-label': 'Choose a special' },
            h('p', { text: options.length ? 'Choose any special nobody holds:' : 'Every special is taken. Leave this one.' }),
            h('div.special-options', {},
                options.map((t) => h('button.btn.tiny', {
                    type: 'button', onclick: () => settleSpecial(it.key, { choice: t }), 'data-k': `choose-${t}`,
                }, token(t, { print: true }), h('span', { text: SPECIALS[t].label }))),
                h('button.btn.tiny.quiet-dark', { type: 'button', onclick: () => settleSpecial(it.key, { leave: true }), text: 'Leave it', 'data-k': 'leave-special' })));
    }
    if (atLimit) {
        const want = SPECIALS[draft.choice ?? it.face]?.label ?? 'it';
        return h('div.special-choice', { role: 'group', 'aria-label': 'Swap or leave' },
            h('p', { text: `You hold two specials already. Swap one back for ${want}, or leave it:` }),
            h('div.special-options', {},
                mine().special_ingredients.map((sp) => h('button.btn.tiny', {
                    type: 'button', onclick: () => settleSpecial(it.key, { swap: sp }), 'data-k': `swap-${sp}`,
                }, token(sp, { print: true }), h('span', { text: `Give back ${SPECIALS[sp].label}` }))),
                h('button.btn.tiny.quiet-dark', { type: 'button', onclick: () => settleSpecial(it.key, { leave: true }), text: `Leave ${want}`, 'data-k': 'leave-special' })));
    }
    return null;
}

function hand() {
    const items = handItems();
    // Done once the whole take is in hand and placed, not part of it.
    const allPlaced = items.length && items.every((it) => ui.staged[it.key]);
    const left = takeLeft();
    const ready = allPlaced && left <= 0;
    return h('div.hand', { role: 'group', 'aria-label': 'In your hand' },
        h('div.zone-head', {},
            h('span.zone-name', { text: 'In your hand' }),
            h('span.zone-count', { text: `${gs().ingredients_taken_this_turn + items.length} of ${mine().take_count} taken` })),
        h('div.hand-row', { 'data-loc': 'hand' },
            items.length
                ? items.map((it) => tableToken(it.name, it.face, {
                    key: `hand-${it.key}`,
                    from: it.source === 'display' ? `disp-${it.slotIndex}` : it.source === 'specials' ? `spec-${it.key.slice(1)}` : undefined,
                    state: ui.staged[it.key] ? 'ghost' : undefined,
                    selected: ui.selected === it.key,
                    onclick: () => selectInHand(it.key),
                    label: ui.staged[it.key]
                        ? `${tokenLabel(it.name, it.face)}, placed. Tap to change.`
                        : `${tokenLabel(it.name, it.face)}${it.source === 'pending' ? ' from the bag' : ''}${ui.selected === it.key ? ', holding' : ', tap to hold'}`,
                }))
                : h('span.zone-empty', { text: 'Tap tokens on the display, or draw from the bag.' })),
        (() => {
            const held = items.find((it) => it.key === ui.selected);
            return held && isSpecialToken(held) && !ui.staged[held.key] ? specialChoices(held) : null;
        })(),
        items.some((it) => it.source === 'pending')
            ? h('p.hand-note', { text: 'Bag draws can’t go back. Everything goes in a glass or your mouth.' }) : null,
        items.length
            ? h('button.btn.go', {
                type: 'button', disabled: !ready, onclick: () => finishPlacing(), text: 'Done placing', 'data-k': 'done-placing',
                'aria-label': ready ? 'Done placing: send your take' : allPlaced
                    ? `Done placing, waiting: take ${plural(left, 'more ingredient')} first` : 'Done placing, waiting: put everything in your hand down first',
            })
            : null,
        items.length && allPlaced && left > 0
            ? h('p.hand-note', { text: `Take ${plural(left, 'more ingredient')}, then press Done placing.` }) : null);
}

function mat(pid) {
    const ps = gs().player_states[pid];
    const isMe = pid === me.id;
    const interactive = isMe && myTurn();
    const theirTurn = gs().player_turn === pid && !gs().winner && game.status === 'STARTED';
    const songs = ps.cards.filter((c) => c.card_type === 'karaoke').length;
    const status = ps.status === 'hospitalised' ? 'In hospital' : ps.status === 'wet' ? 'Wet themselves' : ps.status === 'quit' ? 'Left' : null;
    const taking = interactive && (can('take_ingredients') || handItems().length > 0);

    return h('section.mat', {
        cls: `${isMe ? 'is-mine' : 'is-theirs'}${theirTurn ? ' is-turn' : ''}${ps.status !== 'active' ? ' is-out' : ''}`,
        style: { '--seat': seatColour(pid) },
        'aria-label': isMe ? 'Your mat' : `${seatName(pid)}'s mat`,
    },
    h('header.mat-head', {},
        h('span.pawn', { 'aria-hidden': 'true' }),
        h('h2.mat-name', { text: isMe ? `${seatName(pid)} (you)` : seatName(pid) }),
        theirTurn ? h('span.mat-turn', { text: isMe ? 'Your turn' : 'Playing' }) : null,
        pid === seatOrder()[0] ? h('span.mat-first', { text: 'Starting player', title: 'Took the first turn: turns go round from here' }) : null,
        status ? h('span.mat-status', { text: status }) : null,
        h('span.mat-songs', { text: songs ? `${songs} of 3 songs` : '' }),
        h('span.mat-points', {}, h('strong', { text: ps.points, 'data-pts': pid, 'data-v': String(ps.points) }), ' points')),
    matRecap(pid),
    h('div.mat-board', {},
        taking ? hand() : null,
        h('div.bar-area', {},
            glass(pid, 0, { interactive }),
            glass(pid, 1, { interactive }),
            reservedSlot(pid),
            taking ? mouth() : null,
            interactive ? sellBoth() : null),
        h('div.body-area', {},
            bladder(pid, { interactive }),
            drunkTrack(pid),
            oldSpecials() ? matSpecials(pid, { interactive }) : null)),
    h('div.mat-cards', { role: 'group', 'aria-label': isMe ? 'Your cards' : `${seatName(pid)}'s cards` },
        ps.cards.length
            ? ps.cards.map((c, i) => cardFace(c, { owner: pid, index: i, compact: !isMe }))
            : h('span.zone-empty', { text: 'No cards claimed yet' })));
}

// The reserved order stands on the bar beside the glasses that will fill it.
// An empty spot is a dashed outline; on your turn it says how to fill it.
function reservedSlot(pid) {
    const order = gs().player_states[pid].reserved_order;
    const isMe = pid === me.id;
    const canReserve = isMe && actionsOf('reserve_order').length > 0;
    return h('div.reserve-spot', { cls: order ? 'is-held' : '', 'data-loc': `reserve-${pid}` },
        order
            ? cardFace(order, { owner: pid, compact: !isMe })
            : h('div.reserve-empty', {
                role: 'img',
                cls: canReserve ? 'is-open' : '',
                'aria-label': isMe ? 'No order reserved' : `${seatName(pid)} has no order reserved`,
            }, canReserve ? h('span', { text: 'Tap an order to keep it here' }) : null),
        h('span.glass-label', { text: 'Reserved order' }));
}

// Stand each reserved order on the same line as the glass bottoms, so its
// plaque lines up with theirs: the glasses' height comes from their artwork.
function standReservedOrders() {
    for (const bar of document.querySelectorAll('.bar-area')) {
        const glass = bar.querySelector('.glass-spot .glass');
        if (glass) bar.style.setProperty('--stand', `${glass.offsetHeight}px`);
    }
}
window.addEventListener('resize', standReservedOrders);

// ─── Menu and log ───────────────────────────────────────────────────────────

// Where a special is, for the menu: in your glass, on the specials tray, or
// still in the bag (games with special dice: on someone's mat).
function specialWhere(sp) {
    const name = sp.toUpperCase();
    if (mine()?.cups.some((c) => c.ingredients.includes(name))) return 'in your glass';
    const onTray = specialsTray().filter((n) => n === name).length;
    if (onTray) return onTray > 1 ? `${onTray} on the tray` : 'on the tray';
    for (const [pid, ps] of Object.entries(gs().player_states)) {
        if (ps.special_ingredients.includes(sp)) return pid === me.id ? 'yours' : `${seatName(pid)} has it`;
    }
    if ((gs().display_specials ?? []).includes(sp)) return 'on the display';
    return 'in the bag';
}

// How close one of your glasses is to a recipe: what still has to go in,
// or null when the glass holds something the recipe doesn't want.
function glassProgress(cup, recipe) {
    const need = [...recipe];
    for (const i of cup) {
        const at = need.indexOf(i);
        if (at === -1) return null;
        need.splice(at, 1);
    }
    return need;
}

const listTokens = (names) => {
    const counts = {};
    for (const n of names) counts[n] = (counts[n] ?? 0) + 1;
    return Object.entries(counts).map(([n, c]) => `${c} ${ING[n].label.replace(' water', '')}`).join(', ');
};

// The drinks menu, printed like a taverna menu. On your turn it reads your
// glasses and specials: what each glass is close to, and which specials you
// have or where they are.
function menu() {
    const started = game.status === 'STARTED' && isMember() && mine();
    // Your glasses, with what you've just placed in them this turn
    const cups = started
        ? mine().cups.map((c, i) => [...c.ingredients, ...(myTurn() ? stagedTo('cup', i).map((it) => it.name) : [])])
        : [];
    const orders = (gs().card_rows.find((r) => r.position === 2)?.cards ?? []).filter((c) => c.card_type === 'order');
    const wanted = (fn) => orders.find(fn);

    // What each glass still needs for a recipe, specials included (in older
    // games a special can also come from your mat).
    const glassNotes = (recipe, specials = []) => cups.map((cup, i) => {
        if (!cup.length) return null;
        const parts = splitGlass(cup);
        const need = glassProgress(parts.base, recipe);
        const needSpecials = glassProgress(parts.specials, specials);
        if (need === null || needSpecials === null) return null;
        const missing = needSpecials.filter((sp) => !mine().special_ingredients.includes(sp)).map((sp) => SPECIALS[sp].label);
        const add = [listTokens(need), ...missing].filter(Boolean).join(', ');
        if (add) return h('span.menu-glass', { text: `Glass ${i + 1}: add ${add}` });
        return h('span.menu-glass.is-ready', { text: `Glass ${i + 1}: ready to sell` });
    }).filter(Boolean);

    const cocktails = COCKTAILS.map((c) => {
        const order = wanted((o) => o.drink === 'cocktail' && o.cocktail === c.name);
        const specialBits = c.specials.map((sp) => {
            const where = started ? specialWhere(sp) : null;
            return h('span.menu-special', { cls: where === 'yours' || where === 'in your glass' ? 'is-yours' : '' },
                token(sp, { print: true }), `${SPECIALS[sp].label}${where ? ` (${where})` : ''}`);
        });
        return h('li.menu-item', { cls: order ? 'is-wanted' : '' },
            h('div.menu-line', {},
                h('span.menu-name', { text: c.name }),
                order ? h('span.menu-wanted', { text: `Wanted +${order.bonus}` }) : null,
                h('span.menu-dots', { 'aria-hidden': 'true' }),
                h('b.menu-points', { text: c.points })),
            h('div.menu-recipe', {},
                h('span.menu-toks', { 'aria-label': listTokens(c.cup) }, c.cup.map((i) => token(i, { print: true }))),
                specialBits),
            started ? h('div.menu-glasses', {}, glassNotes(c.cup, c.specials)) : null);
    });

    const longDrinks = [];
    for (const s of SPIRITS) {
        for (const m of PAIRINGS[s]) {
            const order = wanted((o) => o.drink === 'simple' && o.spirit_type === s && o.mixer_type === m);
            const names = cups.map((cup, i) => (cup.length && servesOrder({ drink: 'simple', spirit_type: s, mixer_type: m }, cup)
                ? `Glass ${i + 1}` : null)).filter(Boolean);
            longDrinks.push(h('li.menu-long', { cls: order ? 'is-wanted' : '' },
                h('span.menu-toks', {}, token(s, { print: true }), token(m, { print: true })),
                h('span.menu-name', { text: `${ING[s].label} and ${ING[m].label.replace(' water', '')}` }),
                order ? h('span.menu-wanted', { text: `Wanted +${order.bonus}` }) : null,
                names.length ? h('span.menu-glass.is-ready', { text: `${names.join(' and ')}: ready` }) : null));
        }
    }
    const slammerOrder = wanted((o) => o.drink === 'slammer');
    // Doubles with nothing else, over a token from an ice card
    const rocks = SPIRITS.filter((s) => s !== 'TEQUILA').map((s) => {
        const order = wanted((o) => o.drink === 'rocks' && o.spirit_type === s);
        return h('li.menu-long', { cls: order ? 'is-wanted' : '' },
            h('span.menu-toks', {}, token(s, { print: true }), token(s, { print: true })),
            h('span.menu-name', { text: `${ING[s].label} on the rocks` }),
            order ? h('span.menu-wanted', { text: `Wanted +${order.bonus}` }) : null);
    });

    return h('section.menu', { 'aria-label': 'Drinks menu' },
        h('header.menu-head', {},
            h('p.menu-house', { text: 'Taverna Corfu' }),
            h('h2.menu-title', { text: 'Drinks' }),
            h('p.menu-sub', { text: 'Prices in points. Orders on the table add their bonus.' })),
        h('h3.menu-section', { text: 'Cocktails' }),
        h('p.menu-note', { text: 'The glass must match exactly, specials included: take them off the specials tray into the glass.' }),
        h('ul.menu-list', {}, cocktails),
        h('h3.menu-section', { text: 'Long drinks' }),
        h('p.menu-note', { text: 'One spirit and one kind of mixer: 1 point. Two of the same spirit: 3.' }),
        h('ul.menu-longs', {}, longDrinks),
        h('h3.menu-section', { text: 'Shots' }),
        h('ul.menu-longs', {}, h('li.menu-long', { cls: slammerOrder ? 'is-wanted' : '' },
            h('span.menu-toks', {}, token('TEQUILA', { print: true }), token('TEQUILA', { print: true })),
            h('span.menu-name', { text: 'Tequila Slammer, 3 points' }),
            slammerOrder ? h('span.menu-wanted', { text: `Wanted +${slammerOrder.bonus}` }) : null)),
        h('h3.menu-section', { text: 'On the rocks' }),
        h('p.menu-note', { text: 'Two of the same spirit, nothing else, over a token from an Ice card: 3 points. Not tequila.' }),
        h('ul.menu-longs', {}, rocks));
}

// ─── Since your last turn ───────────────────────────────────────────────────
// As your turn starts, a panel says what everyone else did since your last
// one: each of their turns, from the move log, and what that changed on the
// table, from the state as your last turn ended and as this one began. It
// opens by itself once a turn; "Since your last turn" in the turn bar opens it
// again. Until you make your first move, each mat says what changed on it.

let recap = null; // { turn, turns: [{ pid, lines }], changes: [text], mats: { pid: [text] } }
let recapFor = null; // the turn a recap is loading or loaded for

async function loadRecap() {
    if (game.status !== 'STARTED' || gs().winner || !isMember() || !myTurn()) return;
    const turn = gs().turn_number;
    if (recapFor === turn) return;
    recapFor = turn;
    // From the turn after your last one up to this one
    let last = -1;
    for (const m of moves) if (m.player_id === me.id && m.turn_number < turn) last = Math.max(last, m.turn_number);
    const from = last + 1;
    const theirs = moves.filter((m) => m.turn_number >= from && m.turn_number < turn && m.player_id !== me.id);
    let before = null;
    let after = null;
    if (theirs.length) {
        try {
            [before, after] = (await Promise.all([api.stateAtTurn(gameId, from), api.stateAtTurn(gameId, turn)]))
                .map((r) => r.game_state);
        } catch {
            // The turns alone still tell the story.
        }
    }
    if (recapFor !== turn) return;
    recap = buildRecap(turn, theirs, before, after);
    if (recap.turns.length && !recapSeen(turn)) {
        markRecapSeen(turn);
        ui.sheet = 'recap';
    }
}

// A running joke for one player, who only ever makes cocktails.
const COCKTAIL_FAN = 'dan';
const isCocktailFan = () => (me?.username ?? '').trim().toLowerCase() === COCKTAIL_FAN;

const recapKey = () => `bar-recap-${gameId}`;
function recapSeen(turn) {
    try { return localStorage.getItem(recapKey()) === String(turn); } catch { return false; }
}
function markRecapSeen(turn) {
    try { localStorage.setItem(recapKey(), String(turn)); } catch { /* shown again next time */ }
}

const hasRecap = () => !!recap && recap.turn === gs()?.turn_number && recap.turns.length > 0 && myTurn();

// The mats keep their notes until you make your first move this turn.
function recapMarks() {
    if (!hasRecap()) return false;
    return !moves.some((m) => m.player_id === me.id && m.turn_number === recap.turn);
}

function buildRecap(turn, theirs, before, after) {
    const turns = [];
    for (const m of theirs) {
        if (m.action?.type === 'end_turn') continue;
        let t = turns[turns.length - 1];
        if (!t || t.turnNumber !== m.turn_number || t.pid !== m.player_id) {
            t = { turnNumber: m.turn_number, pid: m.player_id, lines: [] };
            turns.push(t);
        }
        t.lines.push(describeMove(m, nameOf));
    }
    // A turn that only ended still happened
    for (const m of theirs) {
        if (!turns.some((t) => t.turnNumber === m.turn_number && t.pid === m.player_id)) {
            turns.push({ turnNumber: m.turn_number, pid: m.player_id, lines: [`${nameOf(m.player_id)} ended their turn`] });
        }
    }
    turns.sort((a, b) => a.turnNumber - b.turnNumber);
    const changes = [];
    const mats = {};
    if (before && after) {
        for (const pid of after.turn_order ?? []) {
            if (pid === me.id) continue;
            const b = before.player_states?.[pid];
            const a = after.player_states?.[pid];
            if (!a || !b) continue;
            const notes = [];
            const name = seatName(pid);
            if (a.points !== b.points) notes.push(`${a.points > b.points ? '+' : ''}${plural(a.points - b.points, 'point')}`);
            const newCards = (a.cards ?? []).filter((c) => !(b.cards ?? []).some((o) => o.id === c.id));
            for (const c of newCards) notes.push(`claimed ${c.name || 'a card'}`);
            if (a.drunk_level !== b.drunk_level) {
                notes.push(a.drunk_level > b.drunk_level ? `Drunk Level ${a.drunk_level} (+${a.drunk_level - b.drunk_level})` : `sobered up to Drunk Level ${a.drunk_level}`);
            }
            const fill = (a.bladder ?? []).length;
            const was = (b.bladder ?? []).length;
            if (fill !== was) notes.push(fill < was ? `bladder down to ${fill} of ${a.bladder_capacity}` : `bladder ${fill} of ${a.bladder_capacity} (+${fill - was})`);
            if (a.status !== b.status) {
                notes.push(a.status === 'hospitalised' ? 'went to hospital: out of the game'
                    : a.status === 'wet' ? 'wet themselves: out of the game'
                        : a.status === 'quit' ? 'left the game' : `now ${a.status}`);
            }
            if (notes.length) {
                mats[pid] = notes;
                changes.push(`${name}: ${notes.join(', ')}`);
            }
        }
        for (const [position, what] of [[2, 'orders'], [3, 'ability cards']]) {
            const row = (state) => (state.card_rows ?? []).find((r) => r.position === position)?.cards ?? [];
            const fresh = row(after).filter((c) => !row(before).some((o) => o.id === c.id));
            if (fresh.length) changes.push(`New ${what}: ${fresh.map((c) => c.name || 'a card').join(', ')}`);
        }
        if (!before.last_round && after.last_round) changes.push('The last round has started: everyone gets one more turn.');
    }
    return { turn, turns, changes, mats };
}

function recapSheet() {
    const r = recap;
    if (!r || !hasRecap()) return h('p.recap-lead', { text: 'Nothing new since your last turn.' });
    return h('section.recap', { 'aria-label': 'Since your last turn' },
        isCocktailFan() ? h('p.recap-note', { text: 'Note: you are allowed to make other things than cocktails!' }) : null,
        h('p.recap-lead', { text: 'Since your last turn:' }),
        r.turns.map((t) => h('section.recap-turn', { style: { '--seat': seatColour(t.pid) } },
            h('h3.recap-who', {}, h('span.pawn', { 'aria-hidden': 'true' }), h('span', { text: `${seatName(t.pid)}’s turn` })),
            h('ul.recap-lines', {}, t.lines.map((line) => h('li', { text: line }))))),
        r.changes.length ? h('section.recap-changes', {},
            h('h3', { text: 'What changed' }),
            h('ul', {}, r.changes.map((c) => h('li', { text: c })))) : null,
        h('button.btn.go.recap-go', { type: 'button', onclick: closeSheet, text: 'Back to the bar', 'data-k': 'recap-close' }));
}

function matRecap(pid) {
    if (pid === me.id || !recapMarks() || !recap.mats[pid]) return null;
    return h('p.mat-recap', { 'aria-label': `Since your last turn, ${seatName(pid)}: ${recap.mats[pid].join(', ')}` },
        h('span.mat-recap-tag', { text: 'Since your turn' }), ' ', recap.mats[pid].join(' · '));
}

// ─── The drinks menu and rules panel ────────────────────────────────────────

function toggleSheet(which) {
    const opening = ui.sheet !== which;
    ui.sheet = opening ? which : null;
    render({ force: true });
    if (opening) $('sheet').querySelector('.sheet-close')?.focus();
    else document.querySelector(`[data-k="open-${which}"]`)?.focus();
}

function closeSheet() {
    const was = ui.sheet;
    if (!was) return;
    ui.sheet = null;
    render({ force: true });
    document.querySelector(`[data-k="open-${was}"]`)?.focus();
}

// Everyone's glasses, kept in view at the top of the drinks menu: yours
// first (with what you've just placed), then the others in turn order.
function sheetGlasses() {
    if (game.status !== 'STARTED') return null;
    const seats = seatOrder();
    const start = Math.max(0, seats.indexOf(me.id));
    const order = [...seats.slice(start), ...seats.slice(0, start)];
    const glassToks = (pid, cup, i) => {
        const staged = pid === me.id && myTurn() ? stagedTo('cup', i) : [];
        const all = [...cup.ingredients, ...staged.map((it) => it.name)];
        return h('span.sheet-glass-toks', {
            role: 'img',
            'aria-label': `Glass ${i + 1}: ${all.length ? all.map((n) => ING[n]?.label ?? n).join(', ') : 'empty'}`,
        },
        all.length
            ? [...cup.ingredients.map((n) => token(n, { print: true })),
                ...staged.map((it) => token(it.name, { print: true, state: 'placed' }))]
            : h('span.sheet-glass-empty', { text: 'Empty' }));
    };
    return h('div.sheet-glasses', { role: 'group', 'aria-label': 'Everyone\'s glasses' },
        order.map((pid) => {
            const ps = gs().player_states[pid];
            return h('div.sheet-glass', { cls: pid === me.id ? 'is-mine' : '', style: { '--seat': seatColour(pid) } },
                h('span.sheet-glass-name', {},
                    h('span.pawn', { 'aria-hidden': 'true' }),
                    h('span', { text: pid === me.id ? 'You' : seatName(pid) })),
                h('span.sheet-glass-cups', {}, ps.cups.map((cup, i) => glassToks(pid, cup, i))));
        }));
}

// A strip of every player at a glance, in the header that scrolls away:
// points, Drunk Level, bladder, songs, and whose turn it is.
function renderOverview() {
    const box = $('overview');
    if (!box) return;
    if (!game || game.status === 'NEW' || !gs()?.player_states || !gs().turn_order?.length) {
        box.replaceChildren();
        return;
    }
    const target = gs().score_to_win ?? 40;
    box.replaceChildren(h('ol.overview-list', { 'aria-label': 'Players at a glance' },
        seatOrder().map((pid) => {
            const ps = gs().player_states[pid];
            const turn = gs().player_turn === pid && !gs().winner;
            const out = ps.status === 'hospitalised' ? 'Hospital' : ps.status === 'wet' ? 'Wet' : ps.status === 'quit' ? 'Left' : null;
            const songs = ps.cards.filter((c) => c.card_type === 'karaoke').length;
            const first = pid === seatOrder()[0];
            return h('li.overview-player', {
                cls: `${turn ? 'is-turn' : ''}${out ? ' is-out' : ''}${pid === me.id ? ' is-mine' : ''}`,
                style: { '--seat': seatColour(pid) },
                'aria-label': `${pid === me.id ? 'You' : seatName(pid)}: ${plural(ps.points, 'point')} of ${target}, `
                    + `${out ?? `Drunk Level ${ps.drunk_level}`}, bladder ${ps.bladder.length} of ${ps.bladder_capacity}`
                    + `${songs ? `, ${plural(songs, 'song')}` : ''}${first ? ', starting player' : ''}${turn ? ', playing now' : ''}`,
            },
            h('span.pawn', { 'aria-hidden': 'true' }),
            first ? h('span.ov-first', { text: '1st', title: 'Starting player', 'aria-hidden': 'true' }) : null,
            h('span.ov-name', { text: pid === me.id ? 'You' : seatName(pid), 'aria-hidden': 'true' }),
            h('span.ov-stats', { 'aria-hidden': 'true' },
                h('b', { text: `${ps.points}` }), ' pts',
                h('span.ov-sep', { text: ' · ' }),
                out ?? `Drunk Level ${ps.drunk_level}`,
                h('span.ov-sep', { text: ' · ' }),
                `bladder ${ps.bladder.length}/${ps.bladder_capacity}`,
                songs ? h('span', { text: ` · 🎤${songs}` }) : null));
        })));
}

function renderSheet() {
    const box = $('sheet');
    const open = !!ui.sheet && game.status !== 'NEW';
    document.body.classList.toggle('has-sheet', open);
    if (!open) {
        box.hidden = true;
        box.replaceChildren();
        return;
    }
    const isMenu = ui.sheet === 'menu';
    const isRecap = ui.sheet === 'recap';
    const scroll = box.querySelector('.sheet-body')?.scrollTop ?? 0;
    const [label, title, what] = isMenu ? ['Drinks menu', 'Drinks menu', 'drinks menu']
        : isRecap ? ['Since your last turn', 'Your turn', 'summary'] : ['Rules', 'How to play', 'rules'];
    box.hidden = false;
    box.setAttribute('aria-label', label);
    box.replaceChildren(...[
        h('div.sheet-head', {},
            h('h2.sheet-title', { text: title }),
            h('button.btn.tiny.sheet-close', {
                type: 'button', text: 'Close', onclick: closeSheet, 'data-k': 'sheet-close',
                'aria-label': `Close the ${what}`,
            })),
        isMenu ? sheetGlasses() : null,
        h('div.sheet-body', {}, isMenu ? menu() : isRecap ? recapSheet() : rulebook()),
    ].filter(Boolean));
    box.querySelector('.sheet-body').scrollTop = scroll;
}

const RECENT_MOVES = 8;

function chalkboard() {
    const all = moves.map((m, i) => ({ n: i + 1, text: describeMove(m, nameOf), mine: m.player_id === me.id })).reverse();
    const shown = ui.historyOpen ? all : all.slice(0, RECENT_MOVES);
    // The opening display sits at the very start, shown once the history reaches it
    if (openingDisplay && (ui.historyOpen || all.length <= RECENT_MOVES)) shown.push({ n: 0, text: openingDisplay, mine: false, opening: true });
    return h('section.chalk', { 'aria-label': 'What happened' },
        h('h2.chalk-title', { text: 'What happened' }),
        shown.length
            ? h('ol.chalk-list', { reversed: true, start: all.length }, shown.map((m) => h('li', { cls: m.opening ? 'is-opening' : m.mine ? 'is-mine' : '', value: m.opening ? undefined : m.n, text: m.text })))
            : h('p.chalk-empty', { text: 'Nothing yet. First round’s on the house.' }),
        all.length > RECENT_MOVES
            ? h('button.btn.tiny.chalk-more', {
                type: 'button',
                'aria-expanded': String(ui.historyOpen),
                onclick: () => { ui.historyOpen = !ui.historyOpen; render({ force: true }); },
                text: ui.historyOpen ? 'Show the latest only' : `Show all ${all.length} moves`,
                'data-k': 'history-toggle',
            })
            : null);
}

function rulebook() {
    return h('section.rulebook', { 'aria-label': 'Rules' },
        h('p.rulebook-intro', { text: RULES_INTRO }),
        h('div.rulebook-pages', {}, RULES.map((part) => h('section.rule-part', {},
            h('h3', { text: part.title }),
            part.lead ? h('p.rule-lead', { text: part.lead }) : null,
            h('ul', {}, part.items.map((t) => h('li', { text: t })))))));
}

function housekeeping() {
    const bits = [];
    const state = gs();
    if (game.status === 'STARTED' && !state.winner && isMember()) {
        const ps = mine();
        const undoOpen = game.pending_undo && game.pending_undo.status === 'pending';
        if (moves.length && !undoOpen && ps?.status === 'active') {
            bits.push(h('button.btn.tiny', { type: 'button', onclick: proposeUndo, text: 'Ask to take back the last move', 'aria-label': 'Ask everyone to take back the last move', 'data-k': 'undo' }));
        }
        if (ps?.status === 'active') {
            bits.push(h('button.btn.tiny.quiet', { type: 'button', onclick: () => askLeave('quit'), text: 'Leave the game', 'data-k': 'leave' }));
        }
        if (game.host === me.id) {
            bits.push(h('button.btn.tiny.quiet', { type: 'button', onclick: () => askLeave('cancel'), text: 'Call off the game', 'data-k': 'call-off' }));
        }
    }
    if (gameOver()) bits.push(rematchButton('btn.tiny', 'rematch-table'));
    if (!bits.some(Boolean) && !ui.leaving) return null;
    return h('nav.housekeeping', { 'aria-label': 'Game options' }, bits, leaveConfirm());
}

// ─── Game over ──────────────────────────────────────────────────────────────

const gameOver = () => game.status === 'ENDED' || !!gs()?.winner;

// The first to ask sets the rematch up; everyone else joins that one.
function rematchButton(spec, key) {
    const r = game.rematch;
    if (!isMember() || (r?.status === 'STARTED' && !r.joined)) return null;
    return h(`button.${spec}`, {
        type: 'button', 'data-k': key,
        text: !r ? 'Rematch' : r.joined ? 'Go to the rematch' : `Join ${seatName(r.host)}'s rematch`,
        'aria-label': r ? undefined : 'Play again with the same players',
        onclick: () => act(async () => {
            const { id } = await api.rematch(gameId);
            window.location.href = `/bar?id=${id}`;
            return null;
        }),
    });
}

// Kept up to date while the end screen is showing: someone may ask for a
// rematch while you're reading the scores.
function endingRematch() {
    const r = game.rematch;
    const news = !r || r.joined ? ''
        : r.status === 'STARTED' ? 'The rematch has started without you.' : `${seatName(r.host)} wants a rematch!`;
    const said = $('endingRematch');
    if (said.textContent !== news) said.textContent = news;
    const holder = $('endingRematchButton');
    const button = rematchButton('btn.go', 'rematch');
    if (holder.textContent === (button?.textContent ?? '')) return;
    const focused = holder.contains(document.activeElement);
    holder.replaceChildren(...[button].filter(Boolean));
    if (focused) button?.focus();
}

const songsSung = (ps) => ps.cards.filter((c) => c.card_type === 'karaoke').length;

// Why a player is out of the game, or null if they're still in it.
function outReason(ps) {
    if (ps.status === 'hospitalised') return 'Out: went to hospital';
    if (ps.status === 'wet') return 'Out: wet themselves';
    if (ps.status === 'quit') return 'Left the game';
    return null;
}

// How the game was won: three songs, last one standing, or on points.
function winReason(state) {
    if (!state.winner) return null;
    const w = state.player_states[state.winner];
    const you = state.winner === me.id;
    if ((w.karaoke_cards_claimed ?? songsSung(w)) >= 3) {
        return { kind: 'karaoke', text: `${you ? 'You' : seatName(state.winner)} sang three karaoke songs and won on the spot.` };
    }
    const others = Object.entries(state.player_states).filter(([pid]) => pid !== state.winner);
    if (others.length && others.every(([, ps]) => ps.status !== 'active')) {
        return { kind: 'standing', text: `Last one standing: ${you ? 'you were' : `${seatName(state.winner)} was`} the only bartender still in the game.` };
    }
    return { kind: 'points', text: 'Most points once the last round was played out.' };
}

// Where a player's points came from, as a nested list: selling cocktails,
// selling drinks (singles, doubles, doubler bonus, specialist boost, orders)
// and cards.
// Null for games begun before points were tracked by source.
function scoreBreakdown(ps) {
    const b = ps.score_breakdown;
    if (!b) return null;
    const n = (k) => b[k] ?? 0;
    const cocktails = n('cocktails') + n('cocktail_orders');
    const drinks = n('singles') + n('doubles') + n('cup_doubler') + n('drink_orders') + n('specialist');
    const group = (label, total, parts) => ({
        label, total, parts: parts.filter(([, v]) => v > 0).map(([l, v]) => ({ label: l, total: v })),
    });
    return {
        total: ps.points,
        groups: [
            group('Selling cocktails', cocktails, [['Cocktails', n('cocktails')], ['Orders bonus', n('cocktail_orders')]]),
            group('Selling drinks', drinks, [['Singles', n('singles')], ['Doubles', n('doubles')], ['Doubler bonus', n('cup_doubler')], ['Orders bonus', n('drink_orders')], ['Specialist bonus', n('specialist')]]),
            group('Cards', n('cards'), []),
        ],
    };
}

function breakdownView(ps) {
    const bd = scoreBreakdown(ps);
    if (!bd) return null;
    return h('details.breakdown', {},
        h('summary', { text: 'Points breakdown', 'aria-label': 'Show where this player\'s points came from' }),
        h('p.bd-total', { text: `Total points: ${bd.total}` }),
        h('ul.bd-groups', {}, bd.groups.filter((g) => g.total > 0).map((g) =>
            h('li', {},
                h('span.bd-line', {}, h('span', { text: g.label }), h('b', { text: String(g.total) })),
                g.parts.length ? h('ul.bd-parts', {}, g.parts.map((p) =>
                    h('li', {}, h('span.bd-line', {}, h('span', { text: p.label }), h('b', { text: String(p.total) }))))) : null))));
}

function standingNote(pid, ps, state, how) {
    const out = outReason(ps);
    if (out) return out;
    if (pid === state.winner && how?.kind === 'karaoke') return 'Sang 3 songs';
    if (pid === state.winner && how?.kind === 'standing') return 'Last one standing';
    return null;
}

function ending() {
    const box = $('ending');
    const state = gs();
    if (!gameOver()) {
        box.hidden = true;
        return;
    }
    if (endingShown) {
        endingRematch();
        return;
    }
    endingShown = true;
    const standings = seatOrder().map((pid) => ({ pid, ps: state.player_states[pid] }))
        .sort((a, b) => (b.pid === state.winner) - (a.pid === state.winner) || b.ps.points - a.ps.points);
    const how = winReason(state);
    box.replaceChildren(h('div.ending-card', { role: 'dialog', 'aria-modal': 'true', 'aria-labelledby': 'endingTitle', 'aria-describedby': how ? 'endingHow' : null },
        h('h2', { id: 'endingTitle', text: state.winner ? (state.winner === me.id ? 'You won!' : `${seatName(state.winner)} won`) : 'Game called off' }),
        how ? h('p.ending-how', { id: 'endingHow', cls: `how-${how.kind}`, text: how.text }) : null,
        h('ol.standings', {}, standings.map(({ pid, ps }) => {
            const note = standingNote(pid, ps, state, how);
            return h('li', { style: { '--seat': seatColour(pid) }, cls: [pid === state.winner ? 'is-winner' : '', outReason(ps) ? 'is-out' : ''].join(' ').trim() },
                h('span.pawn', { 'aria-hidden': 'true' }),
                h('span.standing-who', {},
                    h('span.standing-name', { text: pid === me.id ? `${seatName(pid)} (you)` : seatName(pid) }),
                    note ? h('span.standing-note', { text: note }) : null),
                h('b', { text: plural(ps.points, 'point') }),
                breakdownView(ps));
        })),
        h('p.ending-rematch', { id: 'endingRematch', role: 'status' }),
        h('div.ending-buttons', {},
            h('span', { id: 'endingRematchButton' }),
            h('a.btn', { href: '/', text: 'Back to the games' }),
            h('button.btn', { type: 'button', onclick: () => { box.hidden = true; }, text: 'Look at the table' }))));
    box.hidden = false;
    endingRematch();
    box.querySelector('.ending-buttons .btn')?.focus();
}

// ─── Lobby ──────────────────────────────────────────────────────────────────

let lobbyExtras = null;
let myAiBots = null; // your AI bots, for seating them (loaded once)

let invite = null; // built once so re-renders keep its state

function inviteLink() {
    invite ??= inviteBox(gameId, {
        classes: { button: 'btn' },
        onCopied: (ok) => toast(ok ? 'Invite link copied' : 'Press Ctrl+C (or Cmd+C) to copy the link', ok ? 'info' : 'error'),
    });
    return invite;
}

// How many the game is for. The host's choice starts it by itself once
// they're all seated; games without one hold up to four.
const seatCount = () => game.seats ?? 4;
const freeSeats = () => Math.max(0, seatCount() - game.players.length - (game.invited_count ?? 0));

let friends = null; // the people you've played with (loaded once, by the host)
let friendBox = null; // built once so a redraw keeps what you've typed

const TOLD = {
    push: (who) => `${who} has been sent a notification.`,
    email: (who) => `${who} has been sent an email.`,
    already: (who) => `${who} is invited again.`,
    none: (who) => `${who} is invited, but has no notifications on. Send them the link below too.`,
};

function inviteFriend(username) {
    return act(async () => {
        const { player, notified } = await api.invite(gameId, username);
        names[player.id] = player.username;
        await refresh();
        toast((TOLD[notified] ?? TOLD.none)(player.username));
        return { invited: true };
    });
}

function friendInviter() {
    if (!friendBox) {
        const input = h('input.invite-url', {
            id: 'friendName', type: 'text', autocomplete: 'off', autocapitalize: 'none', spellcheck: 'false',
            maxlength: '50', placeholder: 'Player name', 'data-k': 'friend-name',
        });
        const form = h('form.invite', {
            onsubmit: async (e) => {
                e.preventDefault();
                const name = input.value.trim();
                if (!name) return input.focus();
                if (await inviteFriend(name)) input.value = '';
            },
        },
        h('label.invite-label', { for: 'friendName', text: 'Invite a friend by name' }),
        h('div.invite-row', {}, input, h('button.btn.invite-send', { type: 'submit', text: 'Invite', 'data-k': 'friend-invite' })));
        friendBox = { form, picks: h('div.friend-picks', { role: 'group', 'aria-label': "People you've played with" }) };
    }
    const here = new Set([...game.players, ...(game.invites ?? []).map((i) => i.id)]);
    const picks = (friends ?? []).filter((f) => !here.has(f.id)).slice(0, 6);
    friendBox.picks.replaceChildren(...picks.map((f) => h('button.btn.tiny', {
        type: 'button', text: f.username, 'aria-label': `Invite ${f.username}`, 'data-k': `friend-${f.id}`,
        onclick: () => inviteFriend(f.username),
    })));
    return h('div.friend-inviter', {}, friendBox.form,
        picks.length ? h('p.invite-label', { text: "Or someone you've played with" }) : null,
        picks.length ? friendBox.picks : null);
}

function seatPicker() {
    const taken = game.players.length + (game.invited_count ?? 0);
    return h('fieldset.seat-picker', {},
        h('legend', { text: 'How many players?' }),
        [2, 3, 4].map((n) => {
            const input = h('input', { type: 'radio', name: 'seats', value: String(n), id: `seats-${n}`, 'data-k': `seats-${n}` });
            input.checked = game.seats === n;
            input.disabled = n < taken;
            input.addEventListener('change', () => act(async () => {
                await api.setSeats(gameId, n);
                await refresh();
                return null;
            }).then(() => render({ force: true })));
            return h('label', { for: `seats-${n}` }, input, h('span', { text: String(n) }));
        }));
}

// Offered while you wait: nobody hears the game start without it.
function lobbyNotifications() {
    const push = window.bocPush;
    if (!push?.supported || push.on || Notification.permission === 'denied') return null;
    return h('button.btn.tiny.quiet', {
        type: 'button', text: 'Notify me when the game starts', 'data-k': 'lobby-notify',
        onclick: async () => {
            const on = await push.turnOn();
            toast(on ? "Notifications are on. You can close this page: you'll hear when the game starts."
                : "Couldn't turn on notifications. Check your browser's settings for this site.", on ? 'info' : 'error');
            render({ force: true });
        },
    });
}

function lobbyStatus() {
    const seated = game.players.length;
    if (!game.seats) return `${plural(seated, 'bartender')} of 4 seated. Two or more can play.`;
    if (seated >= game.seats) return "Everyone's here.";
    return `${seated} of ${game.seats} seated. The game starts by itself when everyone's here.`;
}

async function renderLobby() {
    const host = game.host === me.id;
    if (host && friends === null) {
        try {
            friends = (await api.friends()).friends ?? [];
        } catch {
            friends = [];
        }
    }
    if (host && !lobbyExtras) {
        try {
            const [s, m] = await Promise.all([api.botStrategies(), api.gameModes()]);
            lobbyExtras = { strategies: s.strategies ?? [], modes: m.modes ?? [] };
        } catch {
            lobbyExtras = { strategies: [], modes: [] };
        }
    }
    if (isMember() && myAiBots === null) {
        try {
            myAiBots = (await api.myAiBots()).bots ?? [];
        } catch {
            myAiBots = [];
        }
    }
    const aiNote = (pid) => {
        const owner = owners[pid];
        if (!owner) return '';
        if (owner === me.id) return ', your AI bot';
        return names[owner] ? `, ${names[owner]}'s AI bot` : ', AI bot';
    };
    // The host first, then everyone else, then friends who haven't answered
    const seated = [...game.players].sort((a, b) => (b === game.host) - (a === game.host));
    const waiting = game.invites ?? Array.from({ length: game.invited_count ?? 0 }, () => null);
    const seats = Array.from({ length: seatCount() }, (_, i) => {
        const pid = seated[i];
        const asked = i - seated.length;
        if (!pid && asked < waiting.length) {
            const friend = waiting[asked];
            return h('li.seat.is-kept', { style: { '--seat': SEAT_COLOURS[i] } },
                h('span.pawn', { 'aria-hidden': 'true' }),
                h('span.seat-name', { text: friend ? `${friend.username}, invited` : 'Kept for an invited friend' }),
                host && friend ? h('button.btn.tiny.quiet', {
                    type: 'button', 'aria-label': `Take back ${friend.username}'s invitation`, text: 'Take back',
                    onclick: () => act(async () => { await api.closeInvite(gameId, friend.id); await refresh(); return null; }),
                }) : null);
        }
        return h('li.seat', { cls: pid ? 'is-taken' : 'is-open', style: { '--seat': SEAT_COLOURS[i] } },
            h('span.pawn', { 'aria-hidden': 'true' }),
            h('span.seat-name', { text: pid ? `${seatName(pid)}${pid === me.id ? ' (you)' : ''}${pid === game.host ? ', host' : ''}${aiNote(pid)}` : 'Empty stool' }),
            (host || owners[pid] === me.id) && pid && pid !== me.id
                ? h('button.btn.tiny.quiet', {
                    type: 'button', 'aria-label': `Remove ${seatName(pid)}`, text: 'Remove',
                    onclick: () => act(async () => { await api.removePlayer(gameId, pid); await refresh(); return null; }),
                }) : null);
    });

    const parts = [
        h('h2.lobby-title', { text: `${seatName(game.host)}'s table` }),
        h('p.lobby-sub', { text: lobbyStatus() }),
        host ? seatPicker() : null,
        h('ol.seats', {}, seats),
        host && freeSeats() ? friendInviter() : null,
        isMember() && game.players.length < seatCount() ? inviteLink() : null,
    ].filter(Boolean);
    if (!isMember() && (game.invited || freeSeats())) {
        if (game.invited) parts.push(h('p.lobby-invited', { text: `${seatName(game.host)} has kept you a seat.` }));
        parts.push(h('button.btn.go', {
            type: 'button', text: 'Take a seat',
            onclick: () => act(async () => { await api.join(gameId); await refresh(); return null; }),
        }));
        if (game.invited) {
            parts.push(h('button.btn.tiny.quiet', {
                type: 'button', text: "I can't make it", 'data-k': 'decline',
                onclick: () => act(async () => {
                    await api.closeInvite(gameId, me.id);
                    await refresh();
                    toast(`We've told ${seatName(game.host)}.`);
                    return null;
                }),
            }));
        }
    } else if (!isMember()) {
        parts.push(h('p.lobby-sub', { text: game.invited_count ? 'The free seats are kept for invited friends.' : 'This table is full.' }));
    }
    const unseated = (myAiBots ?? []).filter((b) => !game.players.includes(b.id));
    if (isMember() && freeSeats() && unseated.length) {
        const pick = h('select', { 'aria-label': 'Which of your AI bots', id: 'aiBotPick' },
            unseated.map((b) => h('option', { value: b.id, text: b.name })));
        parts.push(h('div.lobby-bot', {},
            h('label', { for: 'aiBotPick', text: 'Seat your AI bot' }),
            pick,
            h('button.btn', {
                type: 'button', text: 'Add AI bot', 'aria-label': 'Seat the chosen AI bot at this table',
                onclick: () => act(async () => { await api.addAiBot(gameId, pick.value); await refresh(); return null; }),
            })));
    }
    else if (isMember() && freeSeats()) {
        // No AI bot of yours to seat: say where to make one.
        parts.push(h('p.lobby-sub', {},
            (myAiBots ?? []).length ? 'Your AI bots are all seated. ' : 'Want an AI to play alongside you? ',
            h('a', { href: '/ai-bots', text: (myAiBots ?? []).length ? 'Manage your AI bots' : 'Make an AI bot', 'aria-label': 'Make or manage your AI bots (opens the AI bots page)' }),
            '.'));
    }
    if (host) {
        const select = h('select', { 'aria-label': 'Bot style', id: 'botStyle' },
            lobbyExtras.strategies.map((s) => h('option', { value: s, text: s })));
        if (freeSeats() && lobbyExtras.strategies.length) {
            parts.push(h('div.lobby-bot', {},
                h('label', { for: 'botStyle', text: 'Seat a bot' }),
                select,
                h('button.btn', {
                    type: 'button', text: 'Add bot',
                    onclick: () => act(async () => { await api.addBot(gameId, select.value); await refresh(); return null; }),
                })));
        }
        const on = new Set(gs()?.game_modes ?? []);
        if (lobbyExtras.modes.length) {
            parts.push(h('fieldset.house-rules', {},
                h('legend', { text: 'House rules' }),
                lobbyExtras.modes.map((mode) => {
                    const input = h('input', { type: 'checkbox', id: `mode-${mode}` });
                    input.checked = on.has(mode);
                    input.addEventListener('change', () => {
                        const next = lobbyExtras.modes.filter((m) => (m === mode ? input.checked : on.has(m)));
                        act(async () => { await api.setModes(gameId, next); await refresh(); return null; });
                    });
                    return h('label.rule', { for: `mode-${mode}` }, input,
                        h('span', {}, h('strong', { text: MODES[mode]?.label ?? mode }), ' ', MODES[mode]?.desc ?? ''));
                })));
        }
        parts.push(h('button.btn.go.big', {
            type: 'button', disabled: game.players.length < 2,
            text: game.players.length < 2 ? 'Needs a second player' : 'Open the bar',
            onclick: () => act(async () => { await api.start(gameId); await refresh(); return null; }),
        }));
        parts.push(ui.leaving ? leaveConfirm() : h('button.btn.tiny.quiet', {
            type: 'button', text: 'Call off this game', 'data-k': 'call-off', onclick: () => askLeave('cancel'),
        }));
    } else if (isMember()) {
        parts.push(h('p.lobby-sub', { text: game.seats && game.players.length < game.seats
            ? 'Waiting for the others to sit down.' : `Waiting for ${seatName(game.host)} to open the bar.` }));
    }
    if (isMember()) parts.push(lobbyNotifications());
    $('table').replaceChildren(h('section.lobby', { id: 'lobby', 'aria-label': 'Waiting to start' }, parts.filter(Boolean)));
}

// ─── Putting it all on the table ────────────────────────────────────────────

function render({ force = false } = {}) {
    if (!game) return;
    const signature = JSON.stringify([game.status, game.players, game.seats, game.invited, game.invited_count, game.invites, game.rematch, game.game_state, game.pending_undo, valid, moves.length,
        ui.picks, ui.specialPicks, ui.staged, ui.specialDraft, ui.selected, ui.historyOpen, !!ui.prompt, ui.sheet, ui.leaving, recap?.turn, recapMarks()]);
    if (!force && signature === lastSignature) return;
    lastSignature = signature;
    const focusKey = document.activeElement?.getAttribute?.('data-k');
    // Redrawing removes the piece you just touched, and with it the focus;
    // the browser then scrolls the page. Keep it where the player left it.
    const scrollY = window.scrollY;

    if (game.status === 'NEW') {
        turnbar();
        renderSheet();
        renderOverview();
        renderLobby().then(() => restoreFocus(focusKey));
        return;
    }
    if (game.status === 'ENDED' && !gs()?.turn_order?.length) {
        // Called off in the lobby, before anyone played
        turnbar();
        renderSheet();
        renderOverview();
        $('table').replaceChildren(h('section.lobby', { id: 'lobby' },
            h('h2.lobby-title', { text: 'This game was called off' }),
            h('p.lobby-sub', { text: `${seatName(game.host)} called it off before the bar opened.` }),
            h('a.btn.go', { href: '/', text: 'Back to the games' })));
        return;
    }
    reconcile();
    turnbar();
    document.body.classList.toggle('is-my-turn', myTurn());

    // Everyone else's mats go under yours, in turn order
    const others = seatOrder().filter((pid) => pid !== me.id);

    // Note where every piece is, so the redraw can move them.
    layout();
    const before = snapshot($('table'));
    $('table').replaceChildren(...[
        // The bag and display sit under the cards, right above your mat
        h('div.middle', {}, h('div.middle-main', {}, renderMarket(), renderSupply()), h('div.middle-side', {}, renderScoreTrack())),
        isMember() && gs().player_states[me.id] ? mat(me.id) : null,
        others.length ? h('div.across', { 'aria-label': 'Other players, in turn order' }, others.map(mat)) : null,
        h('div.extras', {}, chalkboard()),
        housekeeping(),
    ].filter(Boolean));
    standReservedOrders();
    renderSheet();
    renderOverview();
    ending();
    restoreFocus(focusKey);
    if (Math.abs(window.scrollY - scrollY) > 1) window.scrollTo({ top: scrollY, behavior: 'instant' });
    if (before?.tokens.length) play(before, $('table'), liveZoom());
}

function restoreFocus(key) {
    if (!key) return;
    const target = document.querySelector(`[data-k="${CSS.escape(key)}"]`);
    if (target && document.activeElement !== target) target.focus({ preventScroll: true });
}

boot();
