// ── Demo photo dataset (fallback when no DB session exists) ──
const DEMO_PHOTOS = [
    { src: 'https://images.unsplash.com/photo-1506905925346-21bda4d32df4?w=600&auto=format&fit=crop&q=80', name: 'IMG_2024_001.jpg', size: '4.2 MB', dim: '4032 × 3024', date: 'Jun 12, 2024', bytes: 4.2 },
    { src: 'https://images.unsplash.com/photo-1501854140801-50d01698950b?w=600&auto=format&fit=crop&q=80', name: 'IMG_2024_002.jpg', size: '3.8 MB', dim: '4032 × 3024', date: 'Jun 13, 2024', bytes: 3.8 },
    { src: 'https://images.unsplash.com/photo-1470770903676-69b98201ea1c?w=600&auto=format&fit=crop&q=80', name: 'IMG_2024_003.jpg', size: '5.1 MB', dim: '4032 × 3024', date: 'Jun 14, 2024', bytes: 5.1 },
    { src: 'https://images.unsplash.com/photo-1441974231531-c6227db76b6e?w=600&auto=format&fit=crop&q=80', name: 'IMG_2024_004.jpg', size: '2.9 MB', dim: '3024 × 3024', date: 'Jun 15, 2024', bytes: 2.9 },
    { src: 'https://images.unsplash.com/photo-1518020382113-a7e8fc38eac9?w=600&auto=format&fit=crop&q=80', name: 'IMG_2024_005.jpg', size: '6.0 MB', dim: '4032 × 3024', date: 'Jun 16, 2024', bytes: 6.0 },
    { src: 'https://images.unsplash.com/photo-1475924156734-496f6cac6ec1?w=600&auto=format&fit=crop&q=80', name: 'IMG_2024_006.jpg', size: '3.3 MB', dim: '3024 × 3024', date: 'Jun 17, 2024', bytes: 3.3 },
    { src: 'https://images.unsplash.com/photo-1519681393784-d120267933ba?w=600&auto=format&fit=crop&q=80', name: 'IMG_2024_007.jpg', size: '4.7 MB', dim: '4032 × 3024', date: 'Jun 18, 2024', bytes: 4.7 },
    { src: 'https://images.unsplash.com/photo-1546587348-d12660c30c50?w=600&auto=format&fit=crop&q=80', name: 'IMG_2024_008.jpg', size: '2.2 MB', dim: '3024 × 3024', date: 'Jun 19, 2024', bytes: 2.2 },
];

// ── State ───────────────────────────────────────────────────
let PHOTOS = [...DEMO_PHOTOS];
let currentIndex = 0;
let keptCount = 0;
let trashedCount = 0;
let spaceClearedMB = 0;
let TOTAL = PHOTOS.length;
const history = [];  // { photo, action }
let decideUrl = null;
let undoUrl = null;
let finalizeUrl = null;
let importUrl = null;
let importState = 'closed';
let importVersion = 0;
let importAfter = 0;
let importBusy = false;
let importStopping = false;
let importEpoch = 0;
let importTimer;

let sessionFolderName = '';
let pendingRequest = false;
let isAnimating = false;
let zoomLevel = 1;
const MIN_ZOOM = 1;
const MAX_ZOOM = 3;

function getCsrfToken() {
    const meta = document.querySelector('meta[name="csrf-token"]');
    return meta ? meta.getAttribute('content') : '';
}

// ── DOM refs ────────────────────────────────────────────────
let card, img, imgName, imgMeta, imgDate, hintTrash, hintKeep, btnUndo;

document.addEventListener('DOMContentLoaded', () => {
    const sessionEl = document.getElementById('session-data');
    if (sessionEl) {
        const data = JSON.parse(sessionEl.textContent);
        PHOTOS = data.photos || [];
        TOTAL = data.total ?? PHOTOS.length;
        keptCount = data.kept_count ?? 0;
        trashedCount = data.trashed_count ?? 0;
        spaceClearedMB = data.space_cleared_mb ?? 0;
        decideUrl = data.decide_url || null;
        undoUrl = data.undo_url || null;
        finalizeUrl = data.finalize_url || null;
        sessionFolderName = data.folder_name || '';
        importUrl = data.import_url || null;
        importState = data.import_state || 'closed';
        importVersion = data.import_version || 0;
        if (importUrl) importAfter = Math.max(0, ...PHOTOS.map(photo => photo.id), ...((data.history || []).map(entry => entry.photo.id)));
        if (Array.isArray(data.history)) {
            history.push(...data.history);
        }
    }

    card = document.getElementById('triage-card');
    img = document.getElementById('triage-img');
    imgName = document.getElementById('img-name');
    imgMeta = document.getElementById('img-meta');
    imgDate = document.getElementById('img-date');
    hintTrash = document.getElementById('hint-trash');
    hintKeep = document.getElementById('hint-keep');
    btnUndo = document.getElementById('btn-undo');

    if (card) {
        initDragEvents();
    }
    if (btnUndo) {
        btnUndo.disabled = history.length === 0;
    }
    updateUI();
    loadPhoto(0);
    if (importUrl) {
        refreshImportControls();
        scheduleImport();
        document.addEventListener('visibilitychange', scheduleImport);
        window.addEventListener('pageshow', scheduleImport);
        window.addEventListener('pagehide', () => clearTimeout(importTimer));
    }
});

function refreshImportControls() {
    const controls = document.getElementById('import-controls');
    if (!controls) return;
    controls.hidden = importState === 'closed';
    const retry = document.getElementById('import-retry');
    const stop = document.getElementById('import-stop');
    retry.hidden = importState !== 'failed';
    retry.disabled = importBusy || importStopping;
    stop.disabled = importStopping;
    stop.textContent = importState === 'failed' ? 'Continue with loaded photos' : 'Stop loading';
    document.getElementById('import-message').textContent = importState === 'failed'
        ? 'Couldn’t load more photos.' : currentIndex >= PHOTOS.length ? 'Finding more photos…' : '';
    document.querySelectorAll('[onclick="handleFinalize()"]').forEach(el => {
        el.disabled = importState !== 'closed';
    });
}

function scheduleImport() {
    clearTimeout(importTimer);
    if (importUrl && importState === 'loading' && !importBusy && !importStopping && !document.hidden) {
        importTimer = setTimeout(() => advanceImport('step'), 150);
    }
}

async function advanceImport(action) {
    if (!importUrl || importStopping || (importBusy && action !== 'stop')) return;
    clearTimeout(importTimer);
    const epoch = ++importEpoch;
    if (action === 'stop') importStopping = true;
    else importBusy = true;
    refreshImportControls();
    try {
        const data = await drivePicker.post(importUrl, { action, after: importAfter, version: importVersion });
        if (epoch !== importEpoch) return;
        const wasWaiting = currentIndex >= PHOTOS.length;
        for (const photo of data.photos) {
            if (!PHOTOS.some(existing => existing.id === photo.id) && !history.some(entry => entry.photo.id === photo.id)) {
                PHOTOS.push(photo);
            }
            importAfter = Math.max(importAfter, photo.id);
        }
        importVersion = data.version;
        importState = data.state;
        TOTAL = data.total;
        if (wasWaiting || card?.hidden) loadPhoto(currentIndex);
        updateUI();
    } catch {
        if (epoch === importEpoch) {
            importState = 'failed';
            updateUI();
        }
    } finally {
        if (epoch === importEpoch) {
            importBusy = false;
            importStopping = false;
            refreshImportControls();
            scheduleImport();
        }
    }
}


// ── Zoom controls ────────────────────────────────────────────
function updateZoomUI() {
    if (img) img.style.transform = `scale(${zoomLevel})`;
    const zoomLabel = document.getElementById('zoom-level');
    const btnOut = document.getElementById('btn-zoom-out');
    const btnIn = document.getElementById('btn-zoom-in');
    if (zoomLabel) zoomLabel.textContent = `${Math.round(zoomLevel * 100)}%`;
    if (btnOut) btnOut.disabled = zoomLevel <= MIN_ZOOM;
    if (btnIn) btnIn.disabled = zoomLevel >= MAX_ZOOM;
}

function adjustZoom(delta) {
    zoomLevel = Math.max(MIN_ZOOM, Math.min(MAX_ZOOM, Math.round((zoomLevel + delta) * 100) / 100));
    updateZoomUI();
}

// ── Load photo ──────────────────────────────────────────────
const preloadedUrls = new Set();

function getThumbSrc(photo) {
    if (!photo) return '';
    if (photo.thumb_src) return photo.thumb_src;
    const src = photo.src || '';
    if (src.includes('images.unsplash.com') && src.includes('w=600')) {
        return src.replace('w=600', 'w=160');
    }
    return src;
}

function preloadPhotoUrl(url) {
    if (!url || preloadedUrls.has(url) || typeof Image === 'undefined') return;
    preloadedUrls.add(url);
    const nextImg = new Image();
    nextImg.decoding = 'async';
    nextImg.src = url;
}

let activePhotoToken = 0;

function setPhotoLoading(loading) {
    const photoStage = document.getElementById('photo-stage');
    if (photoStage && photoStage.classList) {
        photoStage.classList.toggle('is-loading', loading);
    }
}

function loadPhoto(idx) {
    if (!img) return;
    if (card) card.hidden = idx >= PHOTOS.length && importState !== 'closed';
    for (const id of ['btn-keep', 'btn-trash']) {
        const control = document.getElementById(id);
        if (control) control.disabled = idx >= PHOTOS.length;
    }
    if (importUrl) refreshImportControls();
    if (idx >= PHOTOS.length) {
        setPhotoLoading(false);
        if (importState === 'closed' && !pendingRequest && !isAnimating) showDoneState();
        return;
    }
    zoomLevel = MIN_ZOOM;
    updateZoomUI();
    const p = PHOTOS[idx];
    const imgBg = document.getElementById('triage-img-bg');
    const token = ++activePhotoToken;

    if (typeof img.addEventListener === 'function') {
        const finishLoad = () => {
            if (token === activePhotoToken) setPhotoLoading(false);
        };
        if (img.src === p.src && img.complete && img.naturalWidth > 0) {
            setPhotoLoading(false);
        } else {
            setPhotoLoading(true);
            img.onload = finishLoad;
            img.onerror = finishLoad;
        }
    }

    img.src = p.src;
    if (imgBg) imgBg.src = getThumbSrc(p);
    if (img.complete && img.naturalWidth > 0) setPhotoLoading(false);

    imgName.textContent = p.name;
    imgMeta.textContent = `${p.size} · ${p.dim}`;
    imgDate.textContent = p.date;

    // Preload the next 2 photos so rapid swiping feels instant.
    for (let offset = 1; offset <= 2; offset++) {
        const upcoming = PHOTOS[idx + offset];
        if (upcoming && upcoming.src) preloadPhotoUrl(upcoming.src);
    }
}

// ── Handle decision ─────────────────────────────────────────
async function saveDecision(photo, action) {
    try {
        const response = await fetch(decideUrl, {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
                'X-CSRFToken': getCsrfToken(),
            },
            body: JSON.stringify({ media_file_id: photo.id, decision: action }),
        });
        if (!response.ok) return null;
        const result = await response.json();
        return result.ok ? result : null;
    } catch {
        return null;
    }
}

const prefersReducedMotion = () =>
    typeof window !== 'undefined' &&
    window.matchMedia &&
    window.matchMedia('(prefers-reduced-motion: reduce)').matches;

function triggerBump(el) {
    if (!el || !el.classList || prefersReducedMotion()) return;
    el.classList.remove('nudge-bump');
    void el.offsetWidth;
    el.classList.add('nudge-bump');
}

function spawnSwipeBurst(action) {
    if (prefersReducedMotion() || !card || typeof card.getBoundingClientRect !== 'function' || !document.body) return;
    const rect = card.getBoundingClientRect();
    const originX = action === 'keep' ? rect.right - rect.width * 0.2 : rect.left + rect.width * 0.2;
    const originY = rect.top + rect.height * 0.45;
    const palette = action === 'keep'
        ? ['#09b56a', '#6ab011', '#06b098', '#00a3fe']
        : ['#fe6770', '#fb6f30', '#df8604', '#e46dce'];

    for (let i = 0; i < 8; i++) {
        const dot = document.createElement('span');
        dot.className = 'nudge-burst-dot';
        const angle = (Math.PI * 2 * i) / 8 + (Math.random() - 0.5) * 0.4;
        const dist = 36 + Math.random() * 44;
        dot.style.left = `${originX}px`;
        dot.style.top = `${originY}px`;
        dot.style.backgroundColor = palette[i % palette.length];
        dot.style.setProperty('--bx', `${Math.cos(angle) * dist}px`);
        dot.style.setProperty('--by', `${Math.sin(angle) * dist}px`);
        document.body.appendChild(dot);
        setTimeout(() => dot.remove(), 580);
    }
}

function jumpToPhoto(index) {
    if (pendingRequest || isAnimating || !PHOTOS.length) return;
    if (index < 0 || index >= PHOTOS.length || index === currentIndex) return;
    currentIndex = index;
    loadPhoto(currentIndex);
    if (card && !prefersReducedMotion()) {
        card.classList.remove('card-enter');
        void card.offsetWidth;
        card.classList.add('card-enter');
    }
    updateFilmstrip();
}

function skipPhoto(delta = 1) {
    if (pendingRequest || isAnimating || PHOTOS.length <= 1) return;
    const nextIndex = (currentIndex + delta + PHOTOS.length) % PHOTOS.length;
    jumpToPhoto(nextIndex);
}

async function handleDecision(action) {
    if (pendingRequest || isAnimating || currentIndex >= PHOTOS.length) return;
    isAnimating = true;
    const decisionIndex = currentIndex;
    const photo = PHOTOS[decisionIndex];
    const shouldSave = Boolean(decideUrl && photo.id);
    const previous = { keptCount, trashedCount, spaceClearedMB };
    pendingRequest = shouldSave;
    if (btnUndo) btnUndo.disabled = true;

    const stage = document.getElementById('triage-stage');
    const wrapper = document.getElementById('card-wrapper');

    // Advance after the animation, even on a slow connection.
    if (action === 'trash') {
        trashedCount++;
        spaceClearedMB += photo.bytes;
    } else {
        keptCount++;
    }
    if (stage) stage.dataset.intent = action;
    if (wrapper) wrapper.classList.add('is-swiping');
    card.classList.add(action === 'trash' ? 'swipe-left' : 'swipe-right');
    spawnSwipeBurst(action);
    const saved = shouldSave ? saveDecision(photo, action) : Promise.resolve(null);
    await new Promise(resolve => setTimeout(resolve, 230));
    card.classList.remove('swipe-left', 'swipe-right');
    if (wrapper) wrapper.classList.remove('is-swiping');
    if (stage) delete stage.dataset.intent;
    PHOTOS.splice(decisionIndex, 1);
    history.push({ photo, action, index: decisionIndex });
    if (currentIndex >= PHOTOS.length) currentIndex = 0;
    // The completion summary replaces the card DOM, so wait for confirmation on the last card.
    if (PHOTOS.length > 0) {
        loadPhoto(currentIndex);
        if (!prefersReducedMotion()) {
            card.classList.remove('card-enter');
            void card.offsetWidth;
            card.classList.add('card-enter');
        }
    }
    updateUI();
    triggerBump(document.getElementById(action === 'keep' ? 'keep-count-text' : 'trash-count-text'));
    triggerBump(document.getElementById('files-remaining'));

    const result = await saved;
    if (shouldSave && !result) {
        history.pop();
        PHOTOS.splice(decisionIndex, 0, photo);
        currentIndex = decisionIndex;
        ({ keptCount, trashedCount, spaceClearedMB } = previous);
        showToast('Swipe could not be confirmed. Please retry.');
    } else if (result) {
        keptCount = result.kept_count;
        trashedCount = result.trashed_count;
        spaceClearedMB = result.space_cleared_mb;
        TOTAL = importUrl ? Math.max(TOTAL, result.total) : result.total;
    }
    pendingRequest = false;
    isAnimating = false;
    if ((shouldSave && !result) || PHOTOS.length === 0) loadPhoto(currentIndex);
    if (btnUndo) btnUndo.disabled = history.length === 0;
    updateUI();
}

// ── Undo ─────────────────────────────────────────────────────
async function handleUndo() {
    if (pendingRequest || isAnimating || !history.length) return;

    if (undoUrl) {
        pendingRequest = true;
        try {
            const resp = await fetch(undoUrl, {
                method: 'POST',
                headers: { 'X-CSRFToken': getCsrfToken() },
            });
            if (!resp.ok) return;
            const res = await resp.json();
            history.pop();
            keptCount = res.kept_count;
            trashedCount = res.trashed_count;
            spaceClearedMB = res.space_cleared_mb;

            // If we were on the done state, reload to restore the card DOM cleanly.
            if (!document.getElementById('triage-card')) {
                window.location.reload();
                return;
            }
            PHOTOS.splice(currentIndex, 0, res.restored_photo);
            loadPhoto(currentIndex);
            updateUI();
            if (!history.length && btnUndo) btnUndo.disabled = true;
        } finally {
            pendingRequest = false;
        }
        return;
    }

    const last = history.pop();
    if (last.action === 'trash') {
        trashedCount--;
        spaceClearedMB -= last.photo.bytes;
    } else {
        keptCount--;
    }
    const insertAt = Math.min(typeof last.index === 'number' ? last.index : currentIndex, PHOTOS.length);
    PHOTOS.splice(insertAt, 0, last.photo);
    currentIndex = insertAt;
    loadPhoto(currentIndex);
    updateUI();

    if (!history.length && btnUndo) btnUndo.disabled = true;
}

// ── Update all UI counters ───────────────────────────────────
function updateUI() {
    const done = keptCount + trashedCount;
    const remaining = TOTAL - done;
    const discovering = importState !== 'closed';
    for (const id of ['progress-track', 'remaining-stat']) {
        const element = document.getElementById(id);
        if (element) element.hidden = discovering;
    }

    // Stats sidebar
    const filesRemainingEl = document.getElementById('files-remaining');
    const progressTextEl = document.getElementById('progress-text');
    const keepCountEl = document.getElementById('keep-count-text');
    const trashCountEl = document.getElementById('trash-count-text');
    if (filesRemainingEl) filesRemainingEl.textContent = remaining;
    if (progressTextEl) progressTextEl.textContent = discovering ? `${done} reviewed` : `${done} / ${TOTAL}`;
    if (keepCountEl) keepCountEl.textContent = `✓ ${keptCount} kept`;
    if (trashCountEl) trashCountEl.textContent = `✗ ${trashedCount} trashed`;

    // Progress bar
    const pct = TOTAL ? (done / TOTAL) * 100 : 0;
    const progressBar = document.getElementById('progress-bar');
    if (progressBar) progressBar.style.width = `${pct}%`;

    const size = spaceClearedMB;
    const spaceClearedEl = document.getElementById('space-cleared');
    if (spaceClearedEl) spaceClearedEl.textContent = size >= 1024 ? `${(size / 1024).toFixed(1)} GB` : `${size.toFixed(1)} MB`;
    const reviewTrash = document.getElementById('review-trash');
    if (reviewTrash) reviewTrash.disabled = discovering || trashedCount === 0;

    // Mobile remaining
    const mobileRem = document.getElementById('mobile-remaining');
    if (mobileRem) mobileRem.textContent = discovering ? `${done} reviewed` : `${remaining} remaining`;

    // History list & live thumbnail filmstrip
    updateHistory();
    updateFilmstrip();

    // Finalize modal values
    const modalTrashCount = document.getElementById('modal-trash-count');
    if (modalTrashCount) modalTrashCount.textContent = `${trashedCount} file${trashedCount !== 1 ? 's' : ''}`;
}

function escapeMarkup(value) {
    return String(value ?? '').replace(/&/g, '&amp;').replace(/"/g, '&quot;')
        .replace(/</g, '&lt;').replace(/>/g, '&gt;');
}

// ── Live Thumbnail Filmstrip (DOM reuse + sliding window) ────
const FILMSTRIP_WINDOW = 24;
const filmstripUndecidedNodes = new Map();
const filmstripDoneNodes = new Map();
let lastFilmstripSignature = '';

function photoCacheKey(photo, fallbackIdx = 0) {
    if (!photo) return `empty-${fallbackIdx}`;
    return photo.id != null ? `id:${photo.id}` : `src:${photo.src || photo.name || fallbackIdx}`;
}

function bindThumbLoader(container) {
    const thumbImg = container && typeof container.querySelector === 'function' ? container.querySelector('img') : null;
    if (!thumbImg || !container.classList) return;
    if (thumbImg.complete && thumbImg.naturalWidth > 0) {
        container.classList.remove('is-loading');
        return;
    }
    container.classList.add('is-loading');
    const clear = () => container.classList.remove('is-loading');
    thumbImg.addEventListener('load', clear, { once: true });
    thumbImg.addEventListener('error', clear, { once: true });
}

function getOrCreateDoneNode(photo, action) {
    const key = `${photoCacheKey(photo)}:${action}`;
    let div = filmstripDoneNodes.get(key);
    if (!div) {
        div = document.createElement('div');
        div.className = 'filmstrip-item filmstrip-item--done';
        div.title = `${photo.name || 'Photo'} (${action === 'trash' ? 'Trashed' : 'Kept'})`;
        const badge = `<span class="filmstrip-badge filmstrip-badge--${action === 'trash' ? 'trash' : 'keep'}" aria-label="${action === 'trash' ? 'Trashed' : 'Kept'}">${action === 'trash' ? '✗' : '✓'}</span>`;
        div.innerHTML = `<img src="${escapeMarkup(getThumbSrc(photo))}" alt="" loading="lazy" decoding="async">${badge}`;
        bindThumbLoader(div);
        filmstripDoneNodes.set(key, div);
    }
    return div;
}

function getOrCreateUndecidedNode(photo, idx) {
    const key = photoCacheKey(photo, idx);
    let btn = filmstripUndecidedNodes.get(key);
    const isNew = !btn;
    if (isNew) {
        btn = document.createElement('button');
        btn.type = 'button';
        btn.innerHTML = `<img src="${escapeMarkup(getThumbSrc(photo))}" alt="" loading="lazy" decoding="async"><span class="filmstrip-badge filmstrip-badge--skipped" aria-hidden="true" hidden>•</span>`;
        btn.addEventListener('click', () => jumpToPhoto(Number(btn.dataset.photoIndex)));
        filmstripUndecidedNodes.set(key, btn);
    }
    const stillLoading = !isNew && btn.classList && btn.classList.contains('is-loading');
    btn.dataset.photoIndex = String(idx);
    const isCurrent = idx === currentIndex;
    const isSkipped = idx < currentIndex;
    const state = isCurrent ? 'active' : (isSkipped ? 'skipped' : 'upcoming');
    btn.className = `filmstrip-item filmstrip-item--interactive filmstrip-item--${state}${stillLoading ? ' is-loading' : ''}`;
    if (isNew) bindThumbLoader(btn);
    btn.title = isSkipped ? `Return to skipped: ${photo.name || 'Photo'}` : (photo.name || 'Photo');
    btn.setAttribute('aria-label', isCurrent ? `Current photo: ${photo.name || 'Photo'}` : `Jump to ${photo.name || 'Photo'}`);
    if (isCurrent) btn.setAttribute('aria-current', 'true');
    else btn.removeAttribute('aria-current');
    const skippedBadge = btn.lastElementChild;
    if (skippedBadge) skippedBadge.hidden = !isSkipped;
    return btn;
}

function createFilmstripOverflowPill(label, targetIndex, ariaLabel) {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'filmstrip-overflow-pill';
    btn.textContent = label;
    btn.setAttribute('aria-label', ariaLabel);
    btn.addEventListener('click', () => jumpToPhoto(targetIndex));
    return btn;
}

function updateFilmstrip() {
    const track = document.getElementById('filmstrip-track');
    const bar = document.getElementById('filmstrip-bar');
    if (!track || !bar) return;

    const pastItems = history.slice(-4);
    const sig = `${currentIndex}|${PHOTOS.length}|${history.length}|${pastItems.map(h => photoCacheKey(h.photo) + h.action).join(',')}|${PHOTOS[currentIndex] ? photoCacheKey(PHOTOS[currentIndex]) : ''}`;
    if (sig === lastFilmstripSignature) return;
    lastFilmstripSignature = sig;

    if (!pastItems.length && !PHOTOS.length) {
        bar.hidden = true;
        return;
    }
    bar.hidden = false;

    const desiredNodes = [];
    pastItems.forEach(({ photo, action }) => {
        desiredNodes.push(getOrCreateDoneNode(photo, action));
    });

    if (pastItems.length && PHOTOS.length) {
        const divider = document.createElement('span');
        divider.className = 'filmstrip-divider';
        divider.setAttribute('aria-hidden', 'true');
        desiredNodes.push(divider);
    }

    const totalUndecided = PHOTOS.length;
    const windowStart = totalUndecided > FILMSTRIP_WINDOW
        ? Math.max(0, Math.min(currentIndex - Math.floor(FILMSTRIP_WINDOW / 2), totalUndecided - FILMSTRIP_WINDOW))
        : 0;
    const windowEnd = Math.min(totalUndecided, windowStart + FILMSTRIP_WINDOW);

    if (windowStart > 0) {
        desiredNodes.push(createFilmstripOverflowPill(`← ${windowStart}`, windowStart - 1, `Jump to ${windowStart} earlier photos`));
    }

    let activeEl = null;
    for (let idx = windowStart; idx < windowEnd; idx++) {
        const btn = getOrCreateUndecidedNode(PHOTOS[idx], idx);
        if (idx === currentIndex) activeEl = btn;
        desiredNodes.push(btn);
    }

    if (windowEnd < totalUndecided) {
        const moreCount = totalUndecided - windowEnd;
        desiredNodes.push(createFilmstripOverflowPill(`+${moreCount} →`, windowEnd, `Jump to ${moreCount} more photos`));
    }

    if (typeof track.replaceChildren === 'function') {
        track.replaceChildren(...desiredNodes);
    } else {
        track.innerHTML = '';
        desiredNodes.forEach(node => track.appendChild(node));
    }

    if (activeEl && typeof activeEl.scrollIntoView === 'function') {
        activeEl.scrollIntoView({ inline: 'center', block: 'nearest', behavior: prefersReducedMotion() ? 'auto' : 'smooth' });
    }
}

// ── Sessions Popover ─────────────────────────────────────────
(() => {
    const trigger = document.getElementById('sessions-menu-trigger');
    const menu = document.getElementById('sessions-menu');
    const root = document.getElementById('sessions-menu-root');
    if (!trigger || !menu || !root) return;

    function setOpen(open) {
        menu.classList.toggle('hidden', !open);
        trigger.setAttribute('aria-expanded', String(open));
    }

    trigger.addEventListener('click', () => {
        setOpen(menu.classList.contains('hidden'));
    });

    document.addEventListener('click', e => {
        if (!root.contains(e.target)) setOpen(false);
    });

    document.addEventListener('keydown', e => {
        if (e.key === 'Escape' && !menu.classList.contains('hidden')) {
            setOpen(false);
            trigger.focus();
        }
    });
})();

// ── History list ─────────────────────────────────────────────
function updateHistory() {
    const list = document.getElementById('history-list');
    if (!list) return;
    list.innerHTML = '';

    if (!history.length) {
        list.innerHTML = `<li class="px-4 py-3 flex items-center gap-3 text-slate-400 text-xs italic">No decisions yet…</li>`;
        return;
    }

    // Show last 5 in reverse
    [...history].reverse().slice(0, 5).forEach(({ photo, action }) => {
        const isTrash = action === 'trash';
        const li = document.createElement('li');
        li.className = 'px-4 py-2.5 flex items-center gap-3';
        li.innerHTML = `
    <img src="${escapeMarkup(photo.src)}" alt="${escapeMarkup(photo.name)}" class="w-9 h-9 rounded-lg object-cover flex-shrink-0 border border-slate-100">
    <div class="flex-1 min-w-0">
        <p class="text-xs font-medium text-slate-700 truncate">${escapeMarkup(photo.name)}</p>
        <p class="text-[10px] text-slate-400">${photo.size}</p>
    </div>
    <div class="flex-shrink-0 w-5 h-5 rounded-full flex items-center justify-center ${isTrash ? 'bg-red-100' : 'bg-emerald-100'}">
        ${isTrash
                ? `<svg class="w-3 h-3 text-red-500" fill="none" stroke="currentColor" stroke-width="2.5" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M6 18L18 6M6 6l12 12"/></svg>`
                : `<svg class="w-3 h-3 text-emerald-600" fill="none" stroke="currentColor" stroke-width="2.5" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M5 13l4 4L19 7"/></svg>`
            }
    </div>
`;
        list.appendChild(li);
    });
}

// ── Done state (Session Summary) ─────────────────────────────
function showDoneState() {
    const cardWrapper = document.getElementById('card-wrapper');
    if (cardWrapper) {
        const spaceLabel = spaceClearedMB >= 1024
            ? `${(spaceClearedMB / 1024).toFixed(1)} GB`
            : `${spaceClearedMB.toFixed(1)} MB`;
        const subtitle = sessionFolderName
            ? `Finished triaging <span class="font-semibold text-slate-700">${escapeMarkup(sessionFolderName)}</span> (${TOTAL} files).`
            : `You've triaged all ${TOTAL} photos.`;
        cardWrapper.innerHTML = `
    <div class="w-full max-w-md flex flex-col items-center justify-center text-center rounded-2xl border border-slate-200 bg-white shadow-xl shadow-slate-200/80 p-8 space-y-5">
        <div class="w-14 h-14 rounded-full bg-emerald-50 border border-emerald-200 flex items-center justify-center">
            <svg class="w-7 h-7 text-emerald-600" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24">
                <path stroke-linecap="round" stroke-linejoin="round" d="M5 13l4 4L19 7"/>
            </svg>
        </div>
        <div>
            <p class="text-lg font-bold text-slate-900">Session Complete</p>
            <p class="text-xs text-slate-500 mt-1">${subtitle}</p>
        </div>
        <div class="w-full grid grid-cols-3 gap-2 pt-1">
            <div class="p-3 rounded-xl bg-slate-50 border border-slate-100">
                <p class="text-base font-bold text-emerald-600">${keptCount}</p>
                <p class="text-[10px] font-medium text-slate-400 uppercase tracking-wider mt-0.5">Kept</p>
            </div>
            <div class="p-3 rounded-xl bg-slate-50 border border-slate-100">
                <p class="text-base font-bold text-red-600">${trashedCount}</p>
                <p class="text-[10px] font-medium text-slate-400 uppercase tracking-wider mt-0.5">Trashed</p>
            </div>
            <div class="p-3 rounded-xl bg-slate-50 border border-slate-100">
                <p class="text-base font-bold text-slate-900">${spaceLabel}</p>
                <p class="text-[10px] font-medium text-slate-400 uppercase tracking-wider mt-0.5">Marked size</p>
            </div>
        </div>
        <button type="button" onclick="openNewSessionModal()"
            class="w-full py-2.5 px-4 rounded-xl bg-slate-900 hover:bg-slate-800 text-white text-xs font-semibold transition">
            + Start New Session
        </button>
    </div>
`;
    }

    const btnTrash = document.getElementById('btn-trash');
    const btnKeep = document.getElementById('btn-keep');
    if (btnTrash) {
        btnTrash.disabled = true;
        btnTrash.classList.add('opacity-40', 'cursor-not-allowed');
    }
    if (btnKeep) {
        btnKeep.disabled = true;
        btnKeep.classList.add('opacity-40', 'cursor-not-allowed');
    }
}

// ── Finalize modal ───────────────────────────────────────────
let finalizeMode = 'trash';

function updateFinalizeButtonLabel() {
    const confirmBtn = document.getElementById('finalize-confirm-btn');
    const helpEl = document.getElementById('finalize-mode-help');
    if (!confirmBtn) return;
    if (finalizeMode === 'move' && typeof moveFolderPicker !== 'undefined') {
        const dest = moveFolderPicker.getDestination();
        confirmBtn.textContent = `Move to "${dest.name}"`;
        confirmBtn.className = 'nudge-pill flex-1 min-h-11 bg-[#09B56A] hover:bg-[#07C773] px-4 text-xs font-extrabold text-[#0E0E0E]';
        if (helpEl) helpEl.textContent = `Drive files will be moved into "${dest.name}" instead of Trash.`;
    } else {
        confirmBtn.textContent = 'Apply trash changes';
        confirmBtn.className = 'nudge-pill flex-1 min-h-11 bg-[#FE6770] hover:bg-[#FF7981] px-4 text-xs font-extrabold text-[#0E0E0E]';
        if (helpEl) helpEl.textContent = 'Drive files move to Google Drive Trash. Demo files are removed from the session only.';
    }
}

function setFinalizeMode(mode) {
    finalizeMode = mode === 'move' ? 'move' : 'trash';
    const modal = document.getElementById('finalize-modal');
    const moveFields = document.getElementById('move-folder-fields');
    const tabTrash = document.getElementById('tab-finalize-trash');
    const tabMove = document.getElementById('tab-finalize-move');
    const isMove = finalizeMode === 'move' && Boolean(moveFields);

    if (modal) modal.classList.toggle('move-open', isMove);
    if (moveFields) moveFields.hidden = !isMove;
    if (tabTrash) {
        tabTrash.setAttribute('aria-selected', String(!isMove));
        tabTrash.className = !isMove
            ? 'nudge-pill flex-1 py-2 text-xs font-bold bg-slate-900 text-white'
            : 'nudge-pill flex-1 py-2 text-xs font-semibold text-slate-600 hover:bg-slate-200/60';
    }
    if (tabMove) {
        tabMove.setAttribute('aria-selected', String(isMove));
        tabMove.className = isMove
            ? 'nudge-pill flex-1 py-2 text-xs font-bold bg-slate-900 text-white'
            : 'nudge-pill flex-1 py-2 text-xs font-semibold text-slate-600 hover:bg-slate-200/60';
    }
    if (isMove && typeof moveFolderPicker !== 'undefined') {
        moveFolderPicker.open();
    } else if (typeof moveFolderPicker !== 'undefined') {
        moveFolderPicker.close();
    }
    updateFinalizeButtonLabel();
}

function handleFinalize() {
    if (importState !== 'closed' || pendingRequest || isAnimating || !trashedCount) return;
    setFinalizeMode('trash');
    document.getElementById('finalize-modal').showModal();
}
function closeModal() {
    const dialog = document.getElementById('finalize-modal');
    if (dialog?.classList?.remove) dialog.classList.remove('move-open');
    if (typeof moveFolderPicker !== 'undefined') moveFolderPicker.close();
    if (dialog?.open) dialog.close();
}

// ── New session modal ────────────────────────────────────────


function setNewSessionSource(source) {
    const sourceInput = document.getElementById('new-session-source');
    const driveFields = document.getElementById('drive-source-fields');
    const demoFields = document.getElementById('demo-source-fields');
    const tabDrive = document.getElementById('tab-source-drive');
    const tabDemo = document.getElementById('tab-source-demo');
    const folderNameInput = document.getElementById('new-folder-name');

    if (sourceInput) sourceInput.value = source;
    if (source === 'google_drive') {
        if (driveFields) driveFields.classList.remove('hidden');
        if (demoFields) demoFields.classList.add('hidden');
        if (tabDrive) tabDrive.className = 'nudge-pill flex-1 py-2 text-xs font-bold bg-slate-900 text-white';
        if (tabDemo) tabDemo.className = 'nudge-pill flex-1 py-2 text-xs font-semibold text-slate-600 hover:bg-slate-200/60';
        if (folderNameInput) folderNameInput.required = false;
        drivePicker.open();
    } else {
        if (driveFields) driveFields.classList.add('hidden');
        if (demoFields) demoFields.classList.remove('hidden');
        if (tabDemo) tabDemo.className = 'nudge-pill flex-1 py-2 text-xs font-bold bg-slate-900 text-white';
        if (tabDrive) tabDrive.className = 'nudge-pill flex-1 py-2 text-xs font-semibold text-slate-600 hover:bg-slate-200/60';
        if (folderNameInput) folderNameInput.required = true;
        drivePicker.close();
        document.getElementById('new-session-submit').textContent = 'Create Session';
        document.getElementById('new-session-submit').disabled = false;
    }
}

function openNewSessionModal() {
    const modal = document.getElementById('new-session-modal');
    if (!modal || modal.open) return;
    modal.showModal();
    setNewSessionSource(document.getElementById('drive-source-fields') ? 'google_drive' : 'demo');
}

function closeNewSessionModal() {
    if (drivePicker.cancelStart()) return;
    const modal = document.getElementById('new-session-modal');
    if (modal?.open) modal.close();
}

function showToast(message) {
    const existing = document.getElementById('cull-toast');
    if (existing) existing.remove();
    const toast = document.createElement('div');
    toast.id = 'cull-toast';
    toast.className = 'fixed bottom-5 right-5 z-50 bg-slate-900 text-white text-xs font-medium px-4 py-3 rounded-xl shadow-lg border border-slate-700 flex items-center gap-2 transition-opacity duration-300';
    toast.innerHTML = `<span class="w-2 h-2 rounded-full bg-emerald-400 flex-shrink-0"></span><span>${message}</span>`;
    document.body.appendChild(toast);
    setTimeout(() => {
        toast.style.opacity = '0';
        setTimeout(() => toast.remove(), 300);
    }, 3500);
}

async function confirmFinalize() {
    if (importState !== 'closed' || pendingRequest || isAnimating) return;
    const isMove = finalizeMode === 'move' && typeof moveFolderPicker !== 'undefined';
    const dest = isMove ? moveFolderPicker.getDestination() : null;
    closeModal();

    if (finalizeUrl) {
        pendingRequest = true;
        try {
            const body = isMove
                ? JSON.stringify({
                    action: 'move',
                    destination_folder_key: dest.key,
                    destination_folder_name: dest.name,
                })
                : JSON.stringify({ action: 'trash' });
            const resp = await fetch(finalizeUrl, {
                method: 'POST',
                headers: {
                    'X-CSRFToken': getCsrfToken(),
                    'Content-Type': 'application/json',
                },
                body,
            });
            if (!resp.ok) return;
            const res = await resp.json();
            TOTAL = res.total;
            keptCount = res.kept_count;
            trashedCount = res.trashed_count;
            spaceClearedMB = res.space_cleared_mb;
            const removed = new Set(res.deleted_file_ids);
            for (let i = history.length - 1; i >= 0; i--) {
                if (removed.has(history[i].photo.id)) history.splice(i, 1);
            }
            if (btnUndo) btnUndo.disabled = history.length === 0;
            updateUI();
            if (res.remaining === 0) showDoneState();
            const targetLabel = res.action === 'move'
                ? `moved to "${res.destination_name || 'My Drive'}"`
                : (res.drive_synced ? 'moved to Google Drive Trash' : 'removed');
            if (res.drive_errors && res.drive_errors.length > 0) {
                showToast(`Processed ${res.deleted_count} file(s), but ${res.drive_errors.length} Drive error(s) occurred.`);
            } else {
                showToast(`Cleanup complete: ${res.deleted_count} file${res.deleted_count !== 1 ? 's' : ''} ${targetLabel}.`);
            }
        } finally {
            pendingRequest = false;
        }
        return;
    }

    setTimeout(() => {
        showToast(`Cleanup complete: ${trashedCount} file${trashedCount !== 1 ? 's' : ''} removed (${spaceClearedMB.toFixed(1)} MB freed).`);
        trashedCount = 0;
        spaceClearedMB = 0;
        updateUI();
    }, 100);
}

// ── Keyboard shortcuts ───────────────────────────────────────
function toggleShortcutsModal() {
    const modal = document.getElementById('shortcuts-modal');
    if (modal) modal.classList.toggle('hidden');
}

function closeShortcutsModal() {
    const modal = document.getElementById('shortcuts-modal');
    if (modal) modal.classList.add('hidden');
}

function hasOpenOverlayMenu() {
    for (const id of ['shortcuts-modal', 'account-menu', 'sessions-menu', 'mobile-nav-panel']) {
        const el = document.getElementById(id);
        if (el && el.classList && !el.classList.contains('hidden')) return true;
    }
    return false;
}

document.addEventListener('keydown', e => {
    if (document.querySelector('dialog[open]')) return;
    const tag = e.target && e.target.tagName;
    if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return;
    if (e.key === '?') { e.preventDefault(); toggleShortcutsModal(); return; }
    if (e.key === 'Escape') { closeShortcutsModal(); return; }
    if (hasOpenOverlayMenu()) return;
    if (e.key === 'Tab' && PHOTOS.length > 1) {
        e.preventDefault();
        skipPhoto(e.shiftKey ? -1 : 1);
        return;
    }
    if (e.key === 'ArrowLeft') handleDecision('trash');
    if (e.key === 'ArrowRight') handleDecision('keep');
    if ((e.key === 'z' || e.key === 'Z') && (e.metaKey || e.ctrlKey)) { e.preventDefault(); handleUndo(); }
});

// ── Drag-to-swipe on card (rAF-batched, zero layout reflows) ─
function initDragEvents() {
    let startX = 0, dragging = false, pendingDx = 0, rafId = 0;
    const stage = document.getElementById('triage-stage');
    const wrapper = document.getElementById('card-wrapper');

    function applyDragFeedback() {
        rafId = 0;
        if (!dragging) return;
        const dx = pendingDx;
        const progress = Math.min(Math.abs(dx) / 110, 1);
        const lift = -Math.min(Math.abs(dx) * 0.06, 10);
        card.style.transform = `translate3d(${dx * 0.42}px, ${lift}px, 0) rotate(${dx * 0.032}deg)`;
        const stampScale = (0.85 + progress * 0.22).toFixed(3);
        if (dx < -20) {
            hintTrash.style.opacity = String(progress);
            hintTrash.style.setProperty('--stamp-scale', stampScale);
            hintKeep.style.opacity = '0';
            if (stage) stage.dataset.intent = 'trash';
            if (wrapper) wrapper.classList.add('is-swiping');
        } else if (dx > 20) {
            hintKeep.style.opacity = String(progress);
            hintKeep.style.setProperty('--stamp-scale', stampScale);
            hintTrash.style.opacity = '0';
            if (stage) stage.dataset.intent = 'keep';
            if (wrapper) wrapper.classList.add('is-swiping');
        } else {
            hintTrash.style.opacity = '0';
            hintKeep.style.opacity = '0';
            if (stage) delete stage.dataset.intent;
            if (wrapper) wrapper.classList.remove('is-swiping');
        }
    }

    function updateDragFeedback(dx) {
        pendingDx = dx;
        if (!rafId) rafId = requestAnimationFrame(applyDragFeedback);
    }

    function clearDragFeedback() {
        if (rafId) { cancelAnimationFrame(rafId); rafId = 0; }
        card.style.transform = '';
        if (hintTrash) hintTrash.style.opacity = '0';
        if (hintKeep) hintKeep.style.opacity = '0';
        if (stage) delete stage.dataset.intent;
        if (wrapper) wrapper.classList.remove('is-swiping');
    }

    card.addEventListener('mousedown', e => {
        if (pendingRequest || isAnimating || e.target.closest('.photo-footer')) return;
        startX = e.clientX;
        dragging = true;
        card.classList.add('is-dragging');
    });
    document.addEventListener('mousemove', e => {
        if (!dragging) return;
        updateDragFeedback(e.clientX - startX);
    });
    document.addEventListener('mouseup', e => {
        if (!dragging) return;
        dragging = false;
        card.classList.remove('is-dragging');
        const dx = e.clientX - startX;
        clearDragFeedback();

        if (dx < -60) handleDecision('trash');
        else if (dx > 60) handleDecision('keep');
    });

    // Touch support
    card.addEventListener('touchstart', e => {
        if (pendingRequest || isAnimating || e.target.closest('.photo-footer')) return;
        startX = e.touches[0].clientX;
        dragging = true;
        card.classList.add('is-dragging');
    }, { passive: true });
    card.addEventListener('touchmove', e => {
        if (!dragging) return;
        updateDragFeedback(e.touches[0].clientX - startX);
    }, { passive: true });
    card.addEventListener('touchend', e => {
        if (!dragging) return;
        dragging = false;
        card.classList.remove('is-dragging');
        const dx = e.changedTouches[0].clientX - startX;
        clearDragFeedback();
        if (dx < -60) handleDecision('trash');
        else if (dx > 60) handleDecision('keep');
    });
}
