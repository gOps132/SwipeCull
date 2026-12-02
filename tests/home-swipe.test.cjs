const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

const script = fs.readFileSync(path.join(__dirname, '../static/js/home/home.js'), 'utf8');
const photo = id => ({ id, name: `Photo ${id}`, bytes: id, src: `/photo/${id}` });
const response = data => ({ ok: true, json: async () => data });

function fixture({ photos = [photo(1), photo(2)], saved = [], fetch }) {
    const timers = [];
    const classes = new Set();
    const elements = {
        'img-name': {}, 'btn-undo': {}, 'files-remaining': {}, 'trash-count-text': {}, 'keep-count-text': {},
        'finalize-modal': { classList: { add() {} } },
    };
    const listeners = {};
    const ctx = vm.createContext({
        document: {
            addEventListener(event, fn) { (listeners[event] ||= []).push(fn); },
            querySelector() { return null; },
            getElementById: id => elements[id] || null,
        },
        Image: class {},
        setTimeout: callback => timers.push(callback),
        fetch, photos, saved, elements, classes,
    });
    vm.runInContext(script, ctx);
    const run = code => vm.runInContext(code, ctx);
    run(`
        PHOTOS = photos; TOTAL = photos.length + saved.length;
        history.push(...saved); trashedCount = saved.length;
        spaceClearedMB = saved.reduce((sum, entry) => sum + entry.photo.bytes, 0);
        decideUrl = '/decide'; undoUrl = '/undo'; finalizeUrl = '/finalize';
        card = { classList: { add: name => classes.add(name), remove: (...names) => names.forEach(name => classes.delete(name)) } };
        img = { style: {} }; imgName = elements['img-name']; imgMeta = {}; imgDate = {};
        btnUndo = elements['btn-undo']; showToast = () => {};
        loadPhoto(0); updateUI();
    `);
    const dispatchKey = (key, extra = {}) => {
        let prevented = false;
        const event = { key, preventDefault() { prevented = true; }, target: { tagName: 'BODY' }, ...extra };
        (listeners.keydown || []).forEach(fn => fn(event));
        return prevented;
    };
    return { run, elements, classes, dispatchKey, animate: () => timers.shift()() };
}

for (const failure of ['HTTP', 'network']) {
    test(`${failure} rejection restores optimistic swipe without a reload`, async () => {
        let fail;
        const request = new Promise((resolve, reject) => {
            fail = failure === 'HTTP' ? () => resolve({ ok: false }) : () => reject(new Error('offline'));
        });
        const ui = fixture({ fetch: () => request });
        const swipe = ui.run("handleDecision('trash')");
        assert.ok(ui.classes.has('swipe-left'), 'animate immediately');
        ui.animate();
        await Promise.resolve(); // Flush the continuation of the animation timer.
        assert.equal(ui.elements['img-name'].textContent, 'Photo 2', 'advance before acknowledgment');
        fail();
        await swipe;
        assert.equal(ui.elements['img-name'].textContent, 'Photo 1');
        assert.equal(ui.elements['trash-count-text'].textContent, '✗ 0 trashed');
        assert.equal(ui.elements['files-remaining'].textContent, 2);
        assert.equal(ui.run('history.length'), 0);
        assert.equal(ui.elements['btn-undo'].disabled, true);
    });
}

test('a delayed swipe blocks overlapping mutations until acknowledgment', async () => {
    let confirm;
    const calls = [];
    const ui = fixture({ fetch: url => {
        calls.push(url);
        return url === '/decide' ? new Promise(resolve => { confirm = resolve; }) : Promise.resolve({ ok: false });
    } });
    const swipe = ui.run("handleDecision('keep')");
    ui.animate();
    await ui.run('handleUndo()');
    await ui.run('confirmFinalize()');
    ui.run("handleDecision('trash')");
    assert.deepEqual(calls, ['/decide']);
    confirm(response({ ok: true, kept_count: 1, trashed_count: 0, space_cleared_mb: 0, total: 2 }));
    await swipe;
    await ui.run('handleUndo()');
    assert.deepEqual(calls, ['/decide', '/undo']);
    assert.equal(ui.elements['keep-count-text'].textContent, '✓ 1 kept');
});

test('partial cleanup removes only confirmed entries from history', async () => {
    const ui = fixture({ photos: [photo(3)], saved: [1, 2].map(id => ({ photo: photo(id), action: 'trash' })),
        fetch: async () => response({ ok: true, total: 2, kept_count: 0, trashed_count: 1, space_cleared_mb: 2,
            deleted_count: 1, deleted_file_ids: [1], remaining: 1, drive_errors: ['Not confirmed'] }),
    });
    await ui.run('confirmFinalize()');
    assert.equal(ui.run('JSON.stringify(history.map(entry => entry.photo.id))'), '[2]');
    assert.equal(ui.elements['trash-count-text'].textContent, '✗ 1 trashed');
    assert.equal(ui.elements['files-remaining'].textContent, 1);
    assert.equal(ui.elements['btn-undo'].disabled, false);
});

test('Tab skips forward and Shift+Tab returns to skipped photos without deciding them', () => {
    const ui = fixture({ photos: [photo(1), photo(2), photo(3)], fetch: async () => response({ ok: true }) });
    assert.equal(ui.elements['img-name'].textContent, 'Photo 1');

    assert.equal(ui.dispatchKey('Tab'), true);
    assert.equal(ui.elements['img-name'].textContent, 'Photo 2');
    assert.equal(ui.run('history.length'), 0);

    assert.equal(ui.dispatchKey('Tab'), true);
    assert.equal(ui.elements['img-name'].textContent, 'Photo 3');

    // Wraps cleanly back to Photo 1
    assert.equal(ui.dispatchKey('Tab'), true);
    assert.equal(ui.elements['img-name'].textContent, 'Photo 1');

    // Shift+Tab steps backward to Photo 3, then Photo 2
    assert.equal(ui.dispatchKey('Tab', { shiftKey: true }), true);
    assert.equal(ui.elements['img-name'].textContent, 'Photo 3');
    assert.equal(ui.dispatchKey('Tab', { shiftKey: true }), true);
    assert.equal(ui.elements['img-name'].textContent, 'Photo 2');
});

test('jumping via filmstrip and deciding preserves skipped photos and wraps back to them', async () => {
    const ui = fixture({
        photos: [photo(1), photo(2), photo(3)],
        fetch: async () => response({ ok: true, kept_count: 1, trashed_count: 0, space_cleared_mb: 0, total: 3 }),
    });
    // Jump directly to Photo 3 (index 2)
    ui.run('jumpToPhoto(2)');
    assert.equal(ui.elements['img-name'].textContent, 'Photo 3');

    // Decide Keep on Photo 3 -> should remove Photo 3 and wrap back to skipped Photo 1
    const swipe = ui.run("handleDecision('keep')");
    ui.animate();
    await swipe;
    assert.equal(ui.run('JSON.stringify(PHOTOS.map(p => p.id))'), '[1,2]');
    assert.equal(ui.elements['img-name'].textContent, 'Photo 1');
    assert.equal(ui.elements['keep-count-text'].textContent, '✓ 1 kept');
    assert.equal(ui.elements['files-remaining'].textContent, 2);
});

test('filmstrip windows large decks and reuses thumbnail DOM nodes across Tab skips', () => {
    const makeEl = tag => {
        const el = {
            tagName: tag.toUpperCase(),
            dataset: {},
            attrs: {},
            children: [],
            lastElementChild: { hidden: true },
            setAttribute(k, v) { this.attrs[k] = v; },
            removeAttribute(k) { delete this.attrs[k]; },
            addEventListener() {},
            appendChild(child) { this.children.push(child); },
            replaceChildren(...nodes) { this.children = nodes; },
        };
        return el;
    };
    const track = makeEl('div');
    const bar = makeEl('div');
    const imgBg = {};
    const manyPhotos = Array.from({ length: 40 }, (_, i) => ({
        id: i + 1, name: `Photo ${i + 1}`, bytes: 1,
        src: `/drive/file/${i + 1}/`, thumb_src: `/drive/file/${i + 1}/?size=thumb`,
    }));
    const listeners = {};
    const elements = {
        'img-name': {}, 'btn-undo': {}, 'files-remaining': {}, 'trash-count-text': {}, 'keep-count-text': {},
        'filmstrip-track': track, 'filmstrip-bar': bar, 'triage-img-bg': imgBg,
    };
    const ctx = vm.createContext({
        document: {
            addEventListener(event, fn) { (listeners[event] ||= []).push(fn); },
            querySelector() { return null; },
            getElementById: id => elements[id] || null,
            createElement: makeEl,
        },
        Image: class {},
        setTimeout: () => {},
        fetch: async () => response({ ok: true }),
        photos: manyPhotos, elements,
    });
    vm.runInContext(script, ctx);
    vm.runInContext(`
        PHOTOS = photos; TOTAL = photos.length;
        card = { classList: { add() {}, remove() {} } };
        img = { style: {} }; imgName = elements['img-name']; imgMeta = {}; imgDate = {};
        btnUndo = elements['btn-undo']; showToast = () => {};
        loadPhoto(0); updateUI();
    `, ctx);

    // Ambient backdrop uses lightweight thumb_src
    assert.equal(imgBg.src, '/drive/file/1/?size=thumb');
    // Filmstrip is windowed to 24 thumbnails + 1 overflow pill (+16 →)
    assert.equal(track.children.length, 25);
    const secondThumbNode = track.children[1];
    assert.match(track.children[24].textContent, /\+16/);

    // Pressing Tab reuses the exact same DOM node reference for Photo 2
    const event = { key: 'Tab', preventDefault() {}, target: { tagName: 'BODY' } };
    (listeners.keydown || []).forEach(fn => fn(event));
    assert.equal(track.children[1], secondThumbNode, 'thumbnail node must be reused, not recreated');
    assert.equal(imgBg.src, '/drive/file/2/?size=thumb');
});
