function showAdminError(msg) {
    const el = document.getElementById('adminError');
    el.textContent = msg;
    el.classList.remove('hidden');
}

function clearAdminError() {
    const el = document.getElementById('adminError');
    el.textContent = '';
    el.classList.add('hidden');
}

async function loadUsers() {
    clearAdminError();
    const response = await fetch('/v1/admin/users');
    if (response.status === 401) {
        window.location.href = '/login';
        return;
    }
    if (response.status === 403) {
        const data = await response.json().catch(() => ({}));
        if (data.admin_locked) {
            showLocked();
            return;
        }
        showAdminError('Access denied. Admin privileges required.');
        return;
    }
    if (!response.ok) {
        showAdminError('Failed to load users. Please refresh the page.');
        return;
    }
    const data = await response.json();
    document.getElementById('adminLocked').classList.add('hidden');
    document.getElementById('userTableContainer').classList.remove('hidden');
    document.getElementById('trustedDevices').classList.remove('hidden');
    renderUsers(data.users);
}

function renderUsers(users) {
    const tbody = document.getElementById('userTableBody');
    tbody.innerHTML = '';
    for (const u of users) {
        const tr = document.createElement('tr');
        tr.dataset.userId = u.id;

        const nameTd = document.createElement('td');
        nameTd.textContent = u.username;
        tr.appendChild(nameTd);

        const statusTd = document.createElement('td');
        statusTd.textContent = u.status;
        statusTd.className = `status-${u.status}`;
        tr.appendChild(statusTd);

        const deactivatedTd = document.createElement('td');
        deactivatedTd.textContent = u.deactivated_at
            ? new Date(u.deactivated_at).toLocaleString()
            : '—';
        tr.appendChild(deactivatedTd);

        const blockedTd = document.createElement('td');
        blockedTd.textContent = u.blocked_at
            ? `Blocked ${new Date(u.blocked_at).toLocaleString()}`
            : '—';
        tr.appendChild(blockedTd);

        const actionTd = document.createElement('td');
        if (u.status === 'active') {
            const btn = document.createElement('button');
            btn.textContent = 'Deactivate';
            btn.className = 'deactivate-btn';
            btn.onclick = () => deactivateUser(u.id);
            actionTd.appendChild(btn);
        } else if (u.status === 'deactivated') {
            const btn = document.createElement('button');
            btn.textContent = 'Reactivate';
            btn.className = 'reactivate-btn';
            btn.onclick = () => reactivateUser(u.id);
            actionTd.appendChild(btn);
        }
        if (u.status === 'active') {
            const blockBtn = document.createElement('button');
            blockBtn.textContent = u.blocked ? 'Unblock' : 'Block';
            blockBtn.className = u.blocked ? 'unblock-btn' : 'block-btn';
            blockBtn.setAttribute(
                'aria-label',
                `${u.blocked ? 'Unblock' : 'Block'} ${u.username}`
            );
            blockBtn.onclick = () => changeBlock(u.id, u.blocked ? 'unblock' : 'block');
            actionTd.appendChild(blockBtn);
        }
        tr.appendChild(actionTd);

        tbody.appendChild(tr);
    }
}

async function deactivateUser(userId) {
    clearAdminError();
    const response = await fetch(`/v1/users/${userId}/deactivate`, { method: 'POST' });
    if (response.status === 401) {
        window.location.href = '/login';
        return;
    }
    if (!response.ok) {
        const data = await response.json().catch(() => ({}));
        showAdminError(data.error || 'Failed to deactivate user.');
        return;
    }
    await loadUsers();
}

async function reactivateUser(userId) {
    clearAdminError();
    const response = await fetch(`/v1/users/${userId}/reactivate`, { method: 'POST' });
    if (response.status === 401) {
        window.location.href = '/login';
        return;
    }
    if (!response.ok) {
        const data = await response.json().catch(() => ({}));
        showAdminError(data.error || 'Failed to reactivate user.');
        return;
    }
    await loadUsers();
}

async function changeBlock(userId, action) {
    clearAdminError();
    const response = await fetch(`/v1/users/${userId}/${action}`, { method: 'POST' });
    if (response.status === 401) {
        window.location.href = '/login';
        return;
    }
    if (!response.ok) {
        const data = await response.json().catch(() => ({}));
        showAdminError(data.error || `Failed to ${action} user.`);
        return;
    }
    await loadUsers();
}

/** Admin powers need a link from the admin's email (app/admin_unlock.py). */
function showLocked() {
    document.getElementById('userTableContainer').classList.add('hidden');
    document.getElementById('trustedDevices').classList.add('hidden');
    document.getElementById('adminLocked').classList.remove('hidden');
    const btn = document.getElementById('adminUnlockBtn');
    btn.onclick = async () => {
        clearAdminError();
        btn.disabled = true;
        const response = await fetch('/v1/admin/unlock', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ trust: document.getElementById('adminTrust').checked }),
        }).catch(() => null);
        btn.disabled = false;
        if (response && response.ok) {
            document.getElementById('adminLockedText').textContent =
                "We've emailed you a link. Open it in this browser within an hour.";
            btn.textContent = 'Send it again';
            return;
        }
        const data = response ? await response.json().catch(() => ({})) : {};
        showAdminError(data.error || "Couldn't send the email. Please try again.");
    };
}

/** Locks every browser again, trusted ones and this one included. */
async function forgetDevices() {
    clearAdminError();
    const btn = document.getElementById('adminForgetBtn');
    btn.disabled = true;
    const response = await fetch('/v1/admin/lock', { method: 'POST' }).catch(() => null);
    btn.disabled = false;
    if (!response || !response.ok) {
        showAdminError("Couldn't forget your devices. Please try again.");
        return;
    }
    document.getElementById('adminLockedText').textContent =
        "Every device is locked. To use this page again, we'll email you a new link.";
    showLocked();
    document.getElementById('adminUnlockBtn').focus();
}

/** Opened from the emailed link: /admin#unlock=<token>, and &trust=1 if they
 * chose to trust the device. */
async function useUnlockLink() {
    const link = new URLSearchParams(window.location.hash.slice(1));
    const token = link.get('unlock');
    if (!token) return null;
    history.replaceState(null, '', window.location.pathname);
    const response = await fetch('/v1/admin/unlock/confirm', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ token, trust: link.get('trust') === '1' }),
    }).catch(() => null);
    if (response && response.ok) return null;
    const data = response ? await response.json().catch(() => ({})) : {};
    return data.error || "Couldn't unlock the page. Please try again.";
}

async function adminInit() {
    document.getElementById('adminForgetBtn').onclick = forgetDevices;
    const problem = await useUnlockLink();
    await setUserHeader();
    await loadUsers();
    if (problem) showAdminError(problem);
}
