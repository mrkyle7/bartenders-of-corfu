let user;
let listGamesInProgress = false;

let initialLoadDone = false;
let myTurnCount = 0;
let inviteCount = 0;
let invitedGames = new Set(); // the ids of games you're invited to
let myGamesStatusFilter = 'NEW,STARTED';

const PAGE_SIZE = 20;
let myGamesPage = 1;
let myGamesTotal = 0;
let joinGamesPage = 1;
let joinGamesTotal = 0;

async function setUserHeader() {
    const response = await fetch('/userDetails')
    if (!response.ok) {
        showLogin()
    } else {
        user = await response.json()
        setUser(user)
    }
}

function showLogin() {
    document.getElementById('loginLink').classList.remove('hidden');
    document.getElementById('logoutLink').classList.add('hidden');
    document.getElementById('helloUser').classList.add('hidden');
    const adminLink = document.getElementById('adminLink');
    if (adminLink) adminLink.classList.add('hidden');
    const profileLink = document.getElementById('profileLink');
    if (profileLink) profileLink.classList.add('hidden');
    const aiBotsLink = document.getElementById('aiBotsLink');
    if (aiBotsLink) aiBotsLink.classList.add('hidden');
}

function setUser(u) {
    document.getElementById('loginLink').classList.add('hidden');
    const helloUser = document.getElementById('helloUser');
    helloUser.classList.remove("hidden");
    helloUser.innerText = `Hello ${u.username} | `;
    document.getElementById('logoutLink').classList.remove('hidden');
    const profileLink = document.getElementById('profileLink');
    if (profileLink) profileLink.classList.remove('hidden');
    const aiBotsLink = document.getElementById('aiBotsLink');
    if (aiBotsLink) aiBotsLink.classList.remove('hidden');
    const adminLink = document.getElementById('adminLink');
    if (adminLink) {
        if (u.is_admin) {
            adminLink.classList.remove('hidden');
        } else {
            adminLink.classList.add('hidden');
        }
    }
}

function showGameListError(msg) {
    const el = document.getElementById('gameListError');
    el.textContent = msg;
    el.classList.remove('hidden');
}

function clearGameListError() {
    const el = document.getElementById('gameListError');
    el.textContent = '';
    el.classList.add('hidden');
}

// How many the game is for: the host's choice, or up to four.
const seatsOf = (game) => game.seats || 4;

const STATUS_LABEL = { NEW: 'Not Started', STARTED: 'In Progress', ENDED: 'Ended' };

function getTurnUsername(game) {
    if (game.status !== 'STARTED' || !game.game_state) return null;
    const turnId = game.game_state.player_turn;
    if (!turnId || !game.players) return null;
    const idx = game.players.indexOf(turnId);
    if (idx === -1 || !game.player_usernames) return null;
    return game.player_usernames[idx];
}

function isMyTurn(game) {
    return user && game.status === 'STARTED' && game.game_state && game.game_state.player_turn === user.id;
}

function buildGameItem(game) {
    const li = document.createElement('li');
    if (game.id) li.dataset.gameId = game.id;
    if (game.pending) li.dataset.pending = 'true';

    const info = document.createElement('div');
    info.className = 'game-info';

    const title = document.createElement('div');
    title.className = 'game-title';
    title.textContent = `${game.host_username}'s Game`;
    info.appendChild(title);

    const playersEl = document.createElement('div');
    playersEl.className = 'game-players';
    if (game.player_usernames && game.player_usernames.length) {
        playersEl.textContent = `Players: ${game.player_usernames.join(', ')}`;
    } else {
        playersEl.textContent = `${game.players ? game.players.length : 1} / ${seatsOf(game)} players`;
    }
    info.appendChild(playersEl);

    const statusEl = document.createElement('div');
    statusEl.className = 'game-status';
    const playerCount = game.players ? game.players.length : 1;
    statusEl.textContent = `${STATUS_LABEL[game.status] ?? game.status} \u00b7 ${playerCount}/${seatsOf(game)} players`;
    if (game.status === 'NEW' && game.invited_count) statusEl.textContent += ` \u00b7 ${game.invited_count} invited`;
    info.appendChild(statusEl);

    if (game.status === 'STARTED') {
        const turnEl = document.createElement('div');
        turnEl.className = 'game-turn';
        if (isMyTurn(game)) {
            turnEl.classList.add('my-turn');
            turnEl.textContent = 'Your turn!';
        } else {
            const turnName = getTurnUsername(game);
            if (turnName) turnEl.textContent = `${turnName}'s turn`;
        }
        if (turnEl.textContent) info.appendChild(turnEl);
    }

    li.appendChild(info);

    const action = document.createElement('div');
    action.className = 'game-action';

    if (game.pending) {
        const spinner = document.createElement('span');
        spinner.className = 'spinner';
        spinner.setAttribute('aria-hidden', 'true');
        action.appendChild(spinner);
    } else {
        const seated = game.players ? game.players.length : 0;
        const isFull = seated >= seatsOf(game);
        const isKept = seated + (game.invited_count || 0) >= seatsOf(game);
        if (user && game.players && game.players.some(p => p === user.id)) {
            const btn = document.createElement('button');
            btn.className = 'go';
            btn.textContent = 'Go to Game';
            btn.onclick = () => window.location.href = `/bar?id=${game.id}`;
            action.appendChild(btn);
            if (game.status === 'NEW' && game.host === user.id) {
                action.appendChild(cancelGameButton(game.id, action));
            }
        } else if (game.status !== 'NEW') {
            const label = document.createElement('span');
            label.className = 'game-full-label';
            label.textContent = STATUS_LABEL[game.status] ?? game.status;
            action.appendChild(label);
        } else if (isFull) {
            const label = document.createElement('span');
            label.className = 'game-full-label';
            label.textContent = 'Game Full';
            action.appendChild(label);
        } else if (isKept) {
            const label = document.createElement('span');
            label.className = 'game-full-label';
            label.textContent = 'Kept for friends';
            action.appendChild(label);
        } else if (!user) {
            const btn = document.createElement('button');
            btn.textContent = 'Login to Join';
            btn.onclick = () => window.location.href = '/login';
            action.appendChild(btn);
        } else {
            const btn = document.createElement('button');
            btn.className = 'go';
            btn.textContent = 'Join Game';
            btn.onclick = () => joinGame(game.id);
            action.appendChild(btn);
        }
    }

    li.appendChild(action);
    return li;
}

function _emptyPlaceholder(text) {
    const li = document.createElement('li');
    li.className = 'game-section-empty';
    li.textContent = text;
    return li;
}

function _loadMoreItem(onClick) {
    const li = document.createElement('li');
    li.className = 'load-more-item';
    const btn = document.createElement('button');
    btn.className = 'load-more-btn';
    btn.textContent = 'Load more';
    btn.onclick = () => {
        btn.disabled = true;
        btn.textContent = 'Loading\u2026';
        onClick();
    };
    li.appendChild(btn);
    return li;
}

function setMyGamesFilter(status) {
    myGamesStatusFilter = status;
    document.querySelectorAll('.status-filter .filter-tab').forEach(btn => {
        const isActive = btn.dataset.status === status;
        btn.classList.toggle('active', isActive);
        btn.setAttribute('aria-selected', isActive);
    });
    myGamesPage = 1;
    loadMyGames(1, false);
}

async function loadMyGames(page, append = false) {
    if (!user) return;
    const list = document.getElementById('myGameList');
    let url = `/v1/games?player_id=${encodeURIComponent(user.id)}&page=${page}&page_size=${PAGE_SIZE}`;
    if (myGamesStatusFilter) {
        url += `&status=${encodeURIComponent(myGamesStatusFilter)}`;
    }
    const resp = await fetch(url);
    if (!resp.ok) {
        showGameListError('Failed to load your games. Please refresh.');
        return;
    }
    const data = await resp.json();
    myGamesPage = page;
    myGamesTotal = data.total;

    if (!append) {
        list.innerHTML = '';
        myTurnCount = 0;
    }
    const existingMore = list.querySelector('.load-more-item');
    if (existingMore) existingMore.remove();

    if (data.games.length === 0 && !append) {
        list.appendChild(_emptyPlaceholder('You have no active games.'));
    } else {
        data.games.forEach(g => {
            if (isMyTurn(g)) myTurnCount++;
            list.appendChild(buildGameItem(g));
        });
    }

    if (page * PAGE_SIZE < myGamesTotal) {
        list.appendChild(_loadMoreItem(() => loadMyGames(page + 1, true)));
    }
    updateNotificationBell();
}

// Games friends have invited you to, with a seat kept for you.
async function loadInvites() {
    const section = document.getElementById('invitesSection');
    const list = document.getElementById('inviteList');
    let invites = [];
    if (user) {
        const resp = await fetch('/v1/invites').catch(() => null);
        if (!resp || !resp.ok) return; // keep what's shown; asked again soon
        invites = (await resp.json()).invites;
    }
    invitedGames = new Set(invites.map(i => i.game_id));
    inviteCount = invites.length;
    section.classList.toggle('hidden', !invites.length);
    list.replaceChildren(...invites.map(buildInviteItem));
    updateNotificationBell();
}

function buildInviteItem(invite) {
    const li = document.createElement('li');
    li.dataset.inviteId = invite.game_id;
    const info = document.createElement('div');
    info.className = 'game-info';
    const title = document.createElement('div');
    title.className = 'game-title';
    title.textContent = `${invite.host_username} has kept you a seat`;
    const players = document.createElement('div');
    players.className = 'game-players';
    players.textContent = `${invite.player_usernames.length} of ${seatsOf(invite)} seated: ${invite.player_usernames.join(', ')}`;
    info.append(title, players);
    const action = document.createElement('div');
    action.className = 'game-action';
    const yes = document.createElement('button');
    yes.className = 'go';
    yes.textContent = 'Take your seat';
    yes.setAttribute('aria-label', `Take your seat in ${invite.host_username}'s game`);
    const no = document.createElement('button');
    no.textContent = "Can't make it";
    no.setAttribute('aria-label', `Say you can't make ${invite.host_username}'s game`);
    const answer = async (url, method, onOk) => {
        clearGameListError();
        yes.disabled = no.disabled = true;
        const response = await fetch(url, { method }).catch(() => null);
        if (response && response.status === 401) {
            window.location.href = '/login';
        } else if (response && response.ok) {
            onOk();
        } else {
            const data = response ? await response.json().catch(() => ({})) : {};
            await listGames();
            showGameListError(data.error || 'That didn\u2019t work. Please try again.');
        }
    };
    yes.onclick = () => answer(`/v1/games/${invite.game_id}/join`, 'POST',
        () => { window.location.href = `/bar?id=${invite.game_id}`; });
    no.onclick = () => answer(`/v1/games/${invite.game_id}/invites/${user.id}`, 'DELETE', listGames);
    action.append(yes, no);
    li.append(info, action);
    return li;
}

async function loadJoinableGames(page, append = false) {
    const list = document.getElementById('joinGameList');
    const resp = await fetch(
        `/v1/games?status=NEW&page=${page}&page_size=${PAGE_SIZE}`
    );
    if (!resp.ok) {
        showGameListError('Failed to load joinable games. Please refresh.');
        return;
    }
    const data = await resp.json();
    joinGamesPage = page;
    joinGamesTotal = data.total;

    if (!append) list.innerHTML = '';
    const existingMore = list.querySelector('.load-more-item');
    if (existingMore) existingMore.remove();

    // Filter out games the user is already a member of, or invited to (listed above)
    const joinable = data.games.filter(
        g => !invitedGames.has(g.id) && (!user || !g.players || !g.players.some(p => p === user.id))
    );

    if (joinable.length === 0 && !append) {
        list.appendChild(_emptyPlaceholder('No games available to join right now.'));
    } else {
        joinable.forEach(g => list.appendChild(buildGameItem(g)));
    }

    if (page * PAGE_SIZE < joinGamesTotal) {
        list.appendChild(_loadMoreItem(() => loadJoinableGames(page + 1, true)));
    }
}

async function createNewGame() {
    clearGameListError();
    const btn = document.querySelector("button[aria-label='Start new game']");
    if (btn) { btn.disabled = true; btn.textContent = 'Creating\u2026'; }

    const mySection = document.getElementById('myGamesSection');
    const myList = document.getElementById('myGameList');
    mySection.classList.remove('hidden');
    const emptyEl = myList.querySelector('.game-section-empty');
    if (emptyEl) emptyEl.remove();

    const seats = Number(document.querySelector('.seat-picker input:checked')?.value) || 4;
    const placeholder = buildGameItem({
        seats,
        host_username: user ? user.username : 'You',
        player_usernames: user ? [user.username] : [],
        players: user ? [user.id] : [],
        status: 'NEW',
        pending: true,
    });
    myList.prepend(placeholder);

    try {
        const response = await fetch('/v1/games', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ seats }),
        });
        if (response.status == 401) {
            placeholder.remove();
            window.location.href = '/login';
            return;
        }
        if (!response.ok) {
            placeholder.remove();
            const data = await response.json().catch(() => ({}));
            showGameListError(data.error || 'Failed to create game. Please try again.');
            return;
        }
        const data = await response.json();
        placeholder.dataset.gameId = data.id;
        delete placeholder.dataset.pending;
        const action = placeholder.querySelector('.game-action');
        action.innerHTML = '';
        const goBtn = document.createElement('button');
        goBtn.className = 'go';
        goBtn.textContent = 'Go to Game';
        goBtn.onclick = () => window.location.href = `/bar?id=${data.id}`;
        action.appendChild(goBtn);
        // Ensure the Active filter (NEW,STARTED) is selected so the new game is visible
        myGamesStatusFilter = 'NEW,STARTED';
        document.querySelectorAll('.status-filter .filter-tab').forEach(btn => {
            const isActive = btn.dataset.status === 'NEW,STARTED';
            btn.classList.toggle('active', isActive);
            btn.setAttribute('aria-selected', isActive);
        });
        listGames();
    } finally {
        if (btn) { btn.disabled = false; btn.textContent = 'Start Mixing Cocktails'; }
    }
}

async function listGames() {
    if (listGamesInProgress) return;
    listGamesInProgress = true;
    clearGameListError();

    myGamesPage = 1;
    joinGamesPage = 1;

    const mySection = document.getElementById('myGamesSection');
    const myList = document.getElementById('myGameList');
    const joinList = document.getElementById('joinGameList');

    if (!initialLoadDone) {
        const spinnerHtml =
            '<li class="loading-placeholder">' +
            '<span class="spinner" aria-hidden="true"></span>Loading games\u2026</li>';
        if (user) myList.innerHTML = spinnerHtml;
        joinList.innerHTML = spinnerHtml;
    }

    try {
        if (!user) {
            mySection.classList.add('hidden');
        } else {
            mySection.classList.remove('hidden');
            await loadMyGames(1, false);
        }
        await loadInvites();
        await loadJoinableGames(1, false);
        initialLoadDone = true;
    } catch (e) {
        console.error(e);
        showGameListError('Failed to load games. Please refresh the page.');
    } finally {
        listGamesInProgress = false;
    }
}

// Cancelling a game you host that hasn't started asks first, in place.
function cancelGameButton(gameId, actionEl) {
    const btn = document.createElement('button');
    btn.className = 'cancel-game';
    btn.textContent = 'Cancel game';
    btn.onclick = () => {
        const saved = [...actionEl.childNodes];
        const ask = document.createElement('span');
        ask.className = 'cancel-confirm';
        ask.textContent = 'Cancel this game? ';
        const yes = document.createElement('button');
        yes.className = 'cancel-game';
        yes.textContent = 'Yes, cancel it';
        yes.onclick = () => cancelGame(gameId);
        const no = document.createElement('button');
        no.textContent = 'Keep it';
        no.onclick = () => actionEl.replaceChildren(...saved);
        actionEl.replaceChildren(ask, yes, no);
        no.focus();
    };
    return btn;
}

async function cancelGame(gameId) {
    clearGameListError();
    const response = await fetch(`/v1/games/${gameId}/cancel`, { method: 'POST' });
    if (response.status == 401) {
        window.location.href = '/login';
        return;
    }
    if (response.ok) {
        listGames();
    } else {
        const data = await response.json().catch(() => ({}));
        showGameListError(data.error || 'Failed to cancel the game. Please try again.');
    }
}

async function joinGame(gameId) {
    clearGameListError();

    const li = document.querySelector(`li[data-game-id="${gameId}"]`);
    let actionEl = null;
    let originalHTML = null;
    if (li) {
        actionEl = li.querySelector('.game-action');
        originalHTML = actionEl.innerHTML;
        actionEl.innerHTML = '';
        const btn = document.createElement('button');
        btn.className = 'go';
        btn.textContent = 'Go to Game';
        btn.onclick = () => window.location.href = `/bar?id=${gameId}`;
        actionEl.appendChild(btn);
    }

    const response = await fetch(`/v1/games/${gameId}/join`, { method: 'POST' });
    if (response.status == 401) {
        window.location.href = '/login';
        return;
    }
    if (response.ok) {
        listGames();
    } else {
        if (actionEl !== null) actionEl.innerHTML = originalHTML;
        const data = await response.json().catch(() => ({}));
        showGameListError(data.error || 'Failed to join game. Please try again.');
    }
}

// The button that turns notifications on and off. The browser only asks for
// permission when it's clicked, never on page load.
async function setUpNotifications() {
    const button = document.getElementById('notifyToggle');
    const push = window.bocPush;
    if (!button || !user || !push || !push.supported || Notification.permission === 'denied') return;
    if (!(await push.publicKey())) return;
    const show = () => {
        const label = push.on ? 'Turn off notifications' : 'Turn on notifications';
        button.textContent = label;
        button.setAttribute('aria-label', push.on
            ? 'Turn off notifications on this device'
            : "Turn on notifications on this device for invitations, your turns and finished games");
        button.classList.remove('hidden');
    };
    button.addEventListener('click', async () => {
        button.disabled = true;
        const status = document.getElementById('notifyStatus');
        if (push.on) {
            await push.turnOff();
            status.textContent = 'Notifications are off on this device.';
        } else if (await push.turnOn()) {
            status.textContent = "Notifications are on. You'll hear when a friend invites you or it's your turn.";
        } else if (Notification.permission === 'denied') {
            status.textContent = 'Notifications are blocked. Allow them for this site in your browser settings.';
        } else {
            status.textContent = "Couldn't turn on notifications. Please try again.";
        }
        button.disabled = false;
        show();
    });
    show();
    // Already allowed: make sure the server still has this device.
    push.sync().then(show);
}

function updateNotificationBell() {
    const bell = document.getElementById('notificationBell');
    if (!bell) return;
    const badge = bell.querySelector('.notif-badge');
    if (window.bocPush) window.bocPush.setBadge(myTurnCount + inviteCount);
    if (myTurnCount + inviteCount > 0) {
        bell.classList.remove('hidden');
        badge.textContent = myTurnCount + inviteCount;
        bell.href = inviteCount ? '#invitesSection' : '#myGamesSection';
        const waiting = [];
        if (inviteCount) waiting.push(`${inviteCount} invitation${inviteCount === 1 ? '' : 's'}`);
        if (myTurnCount) waiting.push(`${myTurnCount} game${myTurnCount === 1 ? '' : 's'} waiting for your turn`);
        bell.setAttribute('aria-label', waiting.join(' and '));
    } else {
        bell.classList.add('hidden');
    }
}

async function setLogOutLink() {
    document.getElementById('logoutLink').addEventListener('click', async (e) => {
        e.preventDefault();
        try {
            const response = await fetch('/logout', { method: 'POST' });
            if (response.ok) {
                user = null;
                await setUserHeader();
                await listGames();
            }
        } catch (error) {
            console.error('Logout failed:', error);
        }
    });
}

async function init() {
    await setUserHeader();
    await listGames();
    setInterval(listGames, 30000);

    setUpNotifications();
}

// The running version in the footer (/version).
async function showVersion() {
    try {
        const resp = await fetch('/version');
        if (!resp.ok) return;
        const { version } = await resp.json();
        const el = document.getElementById('appVersion');
        if (el && version) el.textContent = `Version ${version}`;
    } catch {
        // No version shown: nothing else depends on it.
    }
}
window.addEventListener('DOMContentLoaded', showVersion);
