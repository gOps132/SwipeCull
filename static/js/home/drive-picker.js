const drivePicker = (() => {
    const get = id => document.getElementById(id);
    const root = { id: 'root', key: '', name: 'My Drive', folder: true };
    let path = [root];
    let pages = new Map();
    let branches = new Map();
    let active = false;
    let starting = null;

    async function post(url, fields) {
        const response = await fetch(url, {
            method: 'POST', headers: { 'X-CSRFToken': getCsrfToken() }, body: new URLSearchParams(fields),
        });
        if (!response.ok) throw new Error('Drive import request failed.');
        return response.json();
    }

    function summary() {
        const folder = path.at(-1);
        get('drive-confirm').hidden = true;
        get('drive-import-summary').textContent = get('drive-recursive').checked
            ? `${folder.name} and its subfolders · Up to 100 photos, loaded as they’re found`
            : `${folder.name} · Up to the 100 newest photos`;
    }

    function startStatus(busy, message = '') {
        get('drive-source-fields').classList.toggle('drive-starting', busy);
        for (const id of ['new-session-submit', 'tab-source-demo', 'tab-source-drive', 'drive-recursive']) {
            get(id).disabled = busy;
        }
        get('drive-start-status').textContent = message;
        for (const id of ['drive-path', 'drive-tree-toggle', 'drive-tree', 'drive-contents']) get(id).inert = busy;
    }

    function enterSession(url) {
        starting = null;
        window.location.assign(url);
    }

    async function start(confirmed = false) {
        if (starting) return;
        const folder = path.at(-1);
        const recursive = get('drive-recursive').checked;
        if (folder.id === 'root' && recursive && !confirmed) {
            get('drive-confirm').hidden = false;
            get('drive-confirm-start').focus();
            return;
        }
        get('drive-confirm').hidden = true;
        const attempt = { cancelled: false };
        starting = attempt;
        startStatus(true, 'Finding photos…');
        get('new-session-cancel').focus();
        try {
            const kickoff = await post(get('drive-source-fields').dataset.importUrl, {
                folder: folder.key, name: folder.name, recursive: recursive ? '1' : '0', confirm_root: confirmed ? '1' : '0',
            });
            attempt.url = kickoff.url;
            let version = kickoff.version;
            while (!attempt.cancelled) {
                const batch = await post(attempt.url, { action: 'step', version });
                if (attempt.cancelled) return;
                if (batch.session_url) return enterSession(batch.session_url);
                if (batch.state === 'closed') {
                    startStatus(false, 'No cullable photos were found. Choose another folder.');
                    return;
                }
                if (batch.state === 'failed') throw new Error('Discovery failed');
                version = batch.version;
            }
            await cancelAttempt(attempt);
        } catch {
            if (!attempt.cancelled) startStatus(false, 'Could not find photos. Try again or reconnect Google Drive.');
            else if (starting === attempt) startStatus(false, 'Could not start the import. Try again.');
        } finally {
            if (starting === attempt && !attempt.cancelled) starting = null;
            if (starting === attempt && attempt.cancelled && !attempt.url) starting = null;
        }
    }

    async function cancelAttempt(attempt) {
        if (!attempt.url || attempt.cancelling) return;
        attempt.cancelling = true;
        try {
            const result = await post(attempt.url, { action: 'cancel' });
            if (result.session_url) return enterSession(result.session_url);
            starting = null;
            startStatus(false);
            get('new-session-submit').focus();
        } catch {
            attempt.cancelling = false;
            startStatus(true, 'Could not cancel. Try Cancel again.');
        }
    }


    function button(label, action) {
        const el = document.createElement('button');
        el.type = 'button';
        el.textContent = label;
        el.addEventListener('click', action);
        return el;
    }

    async function load(folder, token, folders = false) {
        const query = new URLSearchParams({ folder: folder.key });
        if (token) query.set('page', token);
        if (folders) query.set('folders', '1');
        const response = await fetch(`${get('drive-source-fields').dataset.url}?${query}`);
        if (!response.ok) throw new Error('Could not load this folder.');
        return response.json();
    }

    function showFolders(show) {
        get('drive-tree').parentElement.classList.toggle('folders-open', show);
        get('drive-tree-toggle').setAttribute('aria-expanded', String(show));
    }

    const CHEVRON_SVG = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M9 6l6 6-6 6"/></svg>';
    const TREE_FOLDER_SVG = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 7a2 2 0 012-2h4.6a2 2 0 011.4.58l1.42 1.42a2 2 0 001.41.58H19a2 2 0 012 2v8a2 2 0 01-2 2H5a2 2 0 01-2-2V7z"/></svg>';
    const FINDER_FOLDER_SVG = `<svg viewBox="0 0 80 64" fill="none" aria-hidden="true">
        <defs>
            <linearGradient id="sc-folder-back" x1="0" y1="0" x2="0" y2="1">
                <stop offset="0%" stop-color="#8b8b91"/>
                <stop offset="100%" stop-color="#6b6b71"/>
            </linearGradient>
            <linearGradient id="sc-folder-front" x1="0" y1="0" x2="0" y2="1">
                <stop offset="0%" stop-color="#9e9ea4"/>
                <stop offset="100%" stop-color="#76767c"/>
            </linearGradient>
        </defs>
        <path d="M4 12C4 8.686 6.686 6 10 6h18.5c2.2 0 4.2 1.1 5.4 2.9L36 12h34c3.314 0 6 2.686 6 6v34c0 3.314-2.686 6-6 6H10c-3.314 0-6-2.686-6-6V12z" fill="url(#sc-folder-back)"/>
        <rect x="4" y="16" width="72" height="42" rx="7" fill="url(#sc-folder-front)"/>
        <rect x="4" y="16" width="72" height="1.2" rx="0.6" fill="rgba(255,255,255,0.28)"/>
    </svg>`;

    function renderTree() {
        const container = get('drive-tree');
        const focused = container.contains(document.activeElement) ? document.activeElement.dataset.node : null;
        function node(lineage) {
            const folder = lineage.at(-1);
            const branch = branches.get(folder.id);
            const li = document.createElement('li');
            const row = document.createElement('div');
            row.className = 'drive-tree-row';

            const expand = button('', () => toggle(lineage));
            expand.className = 'drive-tree-expand';
            expand.innerHTML = CHEVRON_SVG;
            expand.dataset.node = `expand:${folder.id}`;
            expand.setAttribute('aria-label', `${branch?.open ? 'Collapse' : 'Expand'} ${folder.name}`);
            expand.setAttribute('aria-expanded', String(!!branch?.open));

            const label = button('', () => {
                navigate(lineage);
                if (get('drive-tree').parentElement.classList.contains('folders-open')) {
                    showFolders(false);
                    get('drive-tree-toggle').focus();
                }
            });
            label.className = 'drive-tree-label';
            label.dataset.node = `folder:${folder.id}`;
            if (folder.id === path.at(-1).id) label.setAttribute('aria-current', 'location');
            label.innerHTML = TREE_FOLDER_SVG;
            const nameSpan = document.createElement('span');
            nameSpan.className = 'drive-tree-name';
            nameSpan.textContent = folder.name;
            label.append(nameSpan);

            row.append(expand, label);
            li.append(row);
            if (branch?.open) {
                const list = document.createElement('ul');
                for (const child of branch.items) list.append(node([...lineage, child]));
                li.append(list);
                if (branch.loading) {
                    const loading = document.createElement('p');
                    loading.className = 'drive-tree-more';
                    loading.textContent = 'Loading…';
                    li.append(loading);
                } else if (branch.error || branch.next) {
                    const more = button(branch.error ? 'Retry' : 'More folders', () => loadBranch(lineage, branch));
                    more.className = 'drive-tree-more';
                    more.dataset.node = `more:${folder.id}`;
                    li.append(more);
                }
            }
            return li;
        }
        const list = document.createElement('ul');
        list.append(node([root]));
        container.replaceChildren(list);
        if (focused) Array.from(container.querySelectorAll('button')).find(el => el.dataset.node === focused)?.focus();
    }

    async function loadBranch(lineage, branch) {
        if (branch.loading) return;
        const folder = lineage.at(-1);
        branch.loading = true;
        renderTree();
        try {
            const page = await load(folder, branch.next, true);
            for (const item of page.items) {
                if (!branch.items.some(existing => existing.id === item.id)) branch.items.push(item);
            }
            branch.next = page.next;
            branch.loaded = true;
            branch.error = false;
        } catch {
            branch.error = true;
        } finally {
            branch.loading = false;
            if (active && branches.get(folder.id) === branch) renderTree();
        }
    }

    function toggle(lineage) {
        const folder = lineage.at(-1);
        let branch = branches.get(folder.id);
        if (!branch) {
            branch = { items: [] };
            branches.set(folder.id, branch);
        }
        branch.open = !branch.open;
        if (branch.open && !branch.loaded) loadBranch(lineage, branch);
        else renderTree();
    }

    function tile(item) {
        const el = item.folder ? button('', () => {
            navigate([...path, item]);
            get('drive-contents').focus();
        }) : document.createElement('div');
        el.className = `drive-tile ${item.folder ? 'drive-tile--folder' : 'drive-tile--photo'}`;
        el.title = item.name;
        const preview = document.createElement('span');
        preview.className = 'drive-tile-preview';
        preview.setAttribute('aria-hidden', 'true');
        preview.innerHTML = item.folder
            ? FINDER_FOLDER_SVG
            : '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6"><rect x="3" y="3" width="18" height="18" rx="3"/><path d="m3 17 5-5 4 4 3-3 6 6"/></svg>';
        if (item.thumbnail) {
            const img = document.createElement('img');
            img.src = item.thumbnail;
            img.alt = '';
            img.loading = 'lazy';
            img.referrerPolicy = 'no-referrer';
            img.addEventListener('error', () => img.remove());
            preview.append(img);
        }
        const name = document.createElement('span');
        name.className = 'drive-tile-name';
        name.textContent = item.name;
        el.append(preview, name);
        return el;
    }

    function renderGrid(page) {
        const grid = get('drive-grid');
        const items = [...page.items].sort((a, b) => Number(b.folder) - Number(a.folder));
        grid.replaceChildren(...items.map(tile));
        get('drive-status-message').textContent = page.loading ? 'Loading folder…' : page.error
            ? 'Could not load this folder.' : items.length ? '' : 'No folders or cullable photos here.';
        const more = get('drive-next');
        more.hidden = page.loading || (!page.error && !page.next);
        more.textContent = page.error ? 'Retry' : 'Load more';
    }

    async function loadGrid(folder, page) {
        if (page.loading) return;
        page.loading = true;
        renderGrid(page);
        try {
            const data = await load(folder, page.next);
            for (const item of data.items) {
                if (!page.items.some(existing => existing.id === item.id)) page.items.push(item);
            }
            page.next = data.next;
            page.loaded = true;
            page.error = false;
        } catch {
            page.error = true;
        } finally {
            page.loading = false;
            if (active && path.at(-1).id === folder.id && pages.get(folder.id) === page) renderGrid(page);
        }
    }

    function navigate(lineage) {
        path = lineage;
        const folder = path.at(-1);
        const trail = get('drive-path');
        trail.replaceChildren();
        path.forEach((item, index) => {
            if (index) trail.append(' / ');
            const part = button(item.name, () => {
                navigate(path.slice(0, index + 1));
                trail.lastElementChild?.focus();
            });
            if (index === path.length - 1) part.setAttribute('aria-current', 'location');
            trail.append(part);
            if (index < path.length - 1) {
                const branch = branches.get(item.id) || { items: [] };
                const child = path[index + 1];
                if (!branch.items.some(existing => existing.id === child.id)) branch.items.push(child);
                branches.set(item.id, branch);
                branch.open = true;
                if (!branch.loaded && !branch.loading) loadBranch(path.slice(0, index + 1), branch);
            }
        });
        get('drive-folder-id').value = folder.id;
        get('drive-folder-name').value = folder.name;
        get('drive-folder-key').value = folder.key;
        summary();
        const page = pages.get(folder.id) || { items: [] };
        pages.set(folder.id, page);
        get('drive-contents').scrollTop = 0;
        renderGrid(page);
        renderTree();
        if (!page.loaded && !page.loading) loadGrid(folder, page);
    }

    function close() {
        active = false;
        get('new-session-modal').classList.remove('drive-open');
    }

    document.addEventListener('DOMContentLoaded', () => {
        if (!get('drive-source-fields')) return;
        get('new-session-modal').addEventListener('close', close);
        get('new-session-modal').addEventListener('cancel', event => {
            if (starting) { event.preventDefault(); drivePicker.cancelStart(); }
        });
        get('new-session-form').addEventListener('submit', event => {
            if (!active) return;
            event.preventDefault();
            start();
        });
        get('drive-recursive').addEventListener('change', summary);
        get('drive-confirm-start').addEventListener('click', () => start(true));
        get('drive-confirm-back').addEventListener('click', () => {
            get('drive-confirm').hidden = true;
            get('new-session-submit').focus();
        });
        get('drive-tree-toggle').addEventListener('click', () => {
            showFolders(get('drive-tree-toggle').getAttribute('aria-expanded') === 'false');
        });
        get('drive-next').addEventListener('click', () => {
            const folder = path.at(-1);
            loadGrid(folder, pages.get(folder.id));
            get('drive-contents').focus();
        });
    });

    return {
        close,
        post,
        cancelStart() {
            if (!starting) return false;
            starting.cancelled = true;
            startStatus(true, 'Cancelling…');
            cancelAttempt(starting);
            return true;
        },
        open() {
            if (active) return;
            active = true;
            pages = new Map();
            branches = new Map();
            get('new-session-modal').classList.add('drive-open');
            get('new-session-submit').textContent = 'Start cull session';
            get('drive-recursive').checked = false;
            startStatus(false);
            showFolders(false);
            navigate([root]);
            toggle([root]);
        },
    };
})();

// ── Destination Folder Picker for "Move to Folder" in Finalize Modal ──
const moveFolderPicker = (() => {
    const get = id => document.getElementById(id);
    const root = { id: 'root', key: '', name: 'My Drive', folder: true };
    const CHEVRON_SVG = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M9 6l6 6-6 6"/></svg>';
    const TREE_FOLDER_SVG = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 7a2 2 0 012-2h4.6a2 2 0 011.4.58l1.42 1.42a2 2 0 001.41.58H19a2 2 0 012 2v8a2 2 0 01-2 2H5a2 2 0 01-2-2V7z"/></svg>';
    const FINDER_FOLDER_SVG = `<svg viewBox="0 0 80 64" fill="none" aria-hidden="true">
        <defs>
            <linearGradient id="sc-move-folder-back" x1="0" y1="0" x2="0" y2="1">
                <stop offset="0%" stop-color="#8b8b91"/>
                <stop offset="100%" stop-color="#6b6b71"/>
            </linearGradient>
            <linearGradient id="sc-move-folder-front" x1="0" y1="0" x2="0" y2="1">
                <stop offset="0%" stop-color="#9e9ea4"/>
                <stop offset="100%" stop-color="#76767c"/>
            </linearGradient>
        </defs>
        <path d="M4 12C4 8.686 6.686 6 10 6h18.5c2.2 0 4.2 1.1 5.4 2.9L36 12h34c3.314 0 6 2.686 6 6v34c0 3.314-2.686 6-6 6H10c-3.314 0-6-2.686-6-6V12z" fill="url(#sc-move-folder-back)"/>
        <rect x="4" y="16" width="72" height="42" rx="7" fill="url(#sc-move-folder-front)"/>
        <rect x="4" y="16" width="72" height="1.2" rx="0.6" fill="rgba(255,255,255,0.28)"/>
    </svg>`;

    let path = [root];
    let pages = new Map();
    let branches = new Map();
    let active = false;
    let creating = false;

    function button(label, action) {
        const el = document.createElement('button');
        el.type = 'button';
        el.textContent = label;
        el.addEventListener('click', action);
        return el;
    }

    async function loadFolders(folder, token) {
        const query = new URLSearchParams({ folder: folder.key, folders: '1' });
        if (token) query.set('page', token);
        const response = await fetch(`${get('move-folder-fields').dataset.url}?${query}`);
        if (!response.ok) throw new Error('Could not load folders.');
        return response.json();
    }

    function updateSummary() {
        const folder = path.at(-1);
        const summaryEl = get('move-destination-summary');
        if (summaryEl) summaryEl.textContent = `Destination: ${folder.name}`;
        if (typeof updateFinalizeButtonLabel === 'function') updateFinalizeButtonLabel();
    }

    function renderTree() {
        const container = get('move-tree');
        if (!container) return;
        const focused = container.contains(document.activeElement) ? document.activeElement.dataset.node : null;
        function node(lineage) {
            const folder = lineage.at(-1);
            const branch = branches.get(folder.id);
            const li = document.createElement('li');
            const row = document.createElement('div');
            row.className = 'drive-tree-row';

            const expand = button('', () => toggle(lineage));
            expand.className = 'drive-tree-expand';
            expand.innerHTML = CHEVRON_SVG;
            expand.dataset.node = `expand:${folder.id}`;
            expand.setAttribute('aria-label', `${branch?.open ? 'Collapse' : 'Expand'} ${folder.name}`);
            expand.setAttribute('aria-expanded', String(!!branch?.open));

            const label = button('', () => navigate(lineage));
            label.className = 'drive-tree-label';
            label.dataset.node = `folder:${folder.id}`;
            if (folder.id === path.at(-1).id) label.setAttribute('aria-current', 'location');
            label.innerHTML = TREE_FOLDER_SVG;
            const nameSpan = document.createElement('span');
            nameSpan.className = 'drive-tree-name';
            nameSpan.textContent = folder.name;
            label.append(nameSpan);

            row.append(expand, label);
            li.append(row);
            if (branch?.open) {
                const list = document.createElement('ul');
                for (const child of branch.items) list.append(node([...lineage, child]));
                li.append(list);
                if (branch.loading) {
                    const loading = document.createElement('p');
                    loading.className = 'drive-tree-more';
                    loading.textContent = 'Loading…';
                    li.append(loading);
                } else if (branch.error || branch.next) {
                    const more = button(branch.error ? 'Retry' : 'More folders', () => loadBranch(lineage, branch));
                    more.className = 'drive-tree-more';
                    more.dataset.node = `more:${folder.id}`;
                    li.append(more);
                }
            }
            return li;
        }
        const list = document.createElement('ul');
        list.append(node([root]));
        container.replaceChildren(list);
        if (focused) Array.from(container.querySelectorAll('button')).find(el => el.dataset.node === focused)?.focus();
    }

    async function loadBranch(lineage, branch) {
        if (branch.loading) return;
        const folder = lineage.at(-1);
        branch.loading = true;
        renderTree();
        try {
            const page = await loadFolders(folder, branch.next);
            for (const item of page.items) {
                if (item.folder && !branch.items.some(existing => existing.id === item.id)) branch.items.push(item);
            }
            branch.next = page.next;
            branch.loaded = true;
            branch.error = false;
        } catch {
            branch.error = true;
        } finally {
            branch.loading = false;
            if (active && branches.get(folder.id) === branch) renderTree();
        }
    }

    function toggle(lineage) {
        const folder = lineage.at(-1);
        let branch = branches.get(folder.id);
        if (!branch) {
            branch = { items: [] };
            branches.set(folder.id, branch);
        }
        branch.open = !branch.open;
        if (branch.open && !branch.loaded) loadBranch(lineage, branch);
        else renderTree();
    }

    function tile(item) {
        const el = button('', () => {
            navigate([...path, item]);
            get('move-contents').focus();
        });
        el.className = 'drive-tile drive-tile--folder';
        el.title = item.name;
        const preview = document.createElement('span');
        preview.className = 'drive-tile-preview';
        preview.setAttribute('aria-hidden', 'true');
        preview.innerHTML = FINDER_FOLDER_SVG;
        const name = document.createElement('span');
        name.className = 'drive-tile-name';
        name.textContent = item.name;
        el.append(preview, name);
        return el;
    }

    function renderGrid(page) {
        const grid = get('move-grid');
        if (!grid) return;
        const folders = page.items.filter(item => item.folder);
        grid.replaceChildren(...folders.map(tile));
        get('move-status-message').textContent = page.loading ? 'Loading folders…' : page.error
            ? 'Could not load this folder.' : folders.length ? '' : 'No subfolders here. You can create one or move files directly here.';
        const more = get('move-next');
        more.hidden = page.loading || (!page.error && !page.next);
        more.textContent = page.error ? 'Retry' : 'Load more';
    }

    async function loadGrid(folder, page) {
        if (page.loading) return;
        page.loading = true;
        renderGrid(page);
        try {
            const data = await loadFolders(folder, page.next);
            for (const item of data.items) {
                if (item.folder && !page.items.some(existing => existing.id === item.id)) page.items.push(item);
            }
            page.next = data.next;
            page.loaded = true;
            page.error = false;
        } catch {
            page.error = true;
        } finally {
            page.loading = false;
            if (active && path.at(-1).id === folder.id && pages.get(folder.id) === page) renderGrid(page);
        }
    }

    function navigate(lineage) {
        path = lineage;
        const folder = path.at(-1);
        const trail = get('move-path');
        trail.replaceChildren();
        path.forEach((item, index) => {
            if (index) trail.append(' / ');
            const part = button(item.name, () => {
                navigate(path.slice(0, index + 1));
                trail.lastElementChild?.focus();
            });
            if (index === path.length - 1) part.setAttribute('aria-current', 'location');
            trail.append(part);
            if (index < path.length - 1) {
                const branch = branches.get(item.id) || { items: [] };
                const child = path[index + 1];
                if (!branch.items.some(existing => existing.id === child.id)) branch.items.push(child);
                branches.set(item.id, branch);
                branch.open = true;
                if (!branch.loaded && !branch.loading) loadBranch(path.slice(0, index + 1), branch);
            }
        });
        updateSummary();
        const page = pages.get(folder.id) || { items: [] };
        pages.set(folder.id, page);
        get('move-contents').scrollTop = 0;
        renderGrid(page);
        renderTree();
        if (!page.loaded && !page.loading) loadGrid(folder, page);
    }

    function setNewFolderBarOpen(open) {
        const bar = get('move-new-folder-bar');
        const input = get('move-new-folder-input');
        const err = get('move-new-folder-error');
        if (!bar) return;
        bar.hidden = !open;
        if (err) { err.hidden = true; err.textContent = ''; }
        if (open && input) {
            input.value = '';
            input.focus();
        }
    }

    async function handleCreateFolder() {
        if (creating) return;
        const input = get('move-new-folder-input');
        const createBtn = get('move-new-folder-create');
        const err = get('move-new-folder-error');
        const name = (input?.value || '').trim();
        if (!name) {
            if (err) { err.textContent = 'Enter a folder name.'; err.hidden = false; }
            input?.focus();
            return;
        }
        const parent = path.at(-1);
        creating = true;
        if (createBtn) { createBtn.disabled = true; createBtn.textContent = 'Creating…'; }
        if (err) { err.hidden = true; err.textContent = ''; }
        try {
            const data = await drivePicker.post(get('move-folder-fields').dataset.createUrl, {
                name,
                parent: parent.key,
            });
            if (!data.ok || !data.folder) throw new Error(data.error || 'Could not create folder.');
            const created = data.folder;
            const page = pages.get(parent.id) || { items: [], loaded: true };
            if (!page.items.some(item => item.id === created.id)) page.items.unshift(created);
            pages.set(parent.id, page);
            const branch = branches.get(parent.id) || { items: [], open: true, loaded: true };
            if (!branch.items.some(item => item.id === created.id)) branch.items.unshift(created);
            branch.open = true;
            branches.set(parent.id, branch);
            setNewFolderBarOpen(false);
            // Jump right into the newly created folder so the user can confirm immediately
            navigate([...path, created]);
        } catch (error) {
            if (err) { err.textContent = error.message || 'Could not create folder.'; err.hidden = false; }
        } finally {
            creating = false;
            if (createBtn) { createBtn.disabled = false; createBtn.textContent = 'Create'; }
        }
    }

    document.addEventListener('DOMContentLoaded', () => {
        if (!get('move-folder-fields')) return;
        get('move-new-folder-btn')?.addEventListener('click', () => {
            const bar = get('move-new-folder-bar');
            setNewFolderBarOpen(bar ? bar.hidden : true);
        });
        get('move-new-folder-cancel')?.addEventListener('click', () => setNewFolderBarOpen(false));
        get('move-new-folder-create')?.addEventListener('click', handleCreateFolder);
        get('move-new-folder-input')?.addEventListener('keydown', e => {
            if (e.key === 'Enter') { e.preventDefault(); handleCreateFolder(); }
            if (e.key === 'Escape') { e.stopPropagation(); setNewFolderBarOpen(false); }
        });
        get('move-next')?.addEventListener('click', () => {
            const folder = path.at(-1);
            loadGrid(folder, pages.get(folder.id));
            get('move-contents').focus();
        });
        get('finalize-modal')?.addEventListener('close', () => {
            active = false;
            setNewFolderBarOpen(false);
        });
    });

    return {
        open() {
            if (!get('move-folder-fields')) return;
            active = true;
            pages = new Map();
            branches = new Map();
            setNewFolderBarOpen(false);
            navigate([root]);
            toggle([root]);
        },
        close() {
            active = false;
            setNewFolderBarOpen(false);
        },
        getDestination() {
            const folder = path.at(-1) || root;
            return { id: folder.id, key: folder.key, name: folder.name };
        },
    };
})();
