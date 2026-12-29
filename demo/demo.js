const data = window.REPLAY;
const $ = (id) => document.getElementById(id);
const el = (tag, text, className) => {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    if (className) node.className = className;
    return node;
};
const c = data.counts;

const EXPLAIN = [
    `The feed holds ${c.raw_items} items. Several describe the same story.`,
    `${c.merged_duplicates} items match a story already listed, by URL (including redirects that resolve to the same page) or headline. Their publisher, link and date stay attached to it.`,
    `The limit of ${data.limit} counts unique stories. ${c.beyond_limit} more were not needed.`,
    `The first request downloaded ${c.urls_downloaded_first_run} URLs. The second downloaded ${c.urls_downloaded_second_run}: only the failed extraction was retried.`,
];

function story(title, meta, state, tag) {
    const li = el('li', undefined, state);
    li.append(el('strong', title), el('span', meta, 'meta'));
    if (tag) li.append(el('span', tag, 'tag'));
    return li;
}

function show(step) {
    document.querySelectorAll('[data-step]').forEach((b) =>
        b.setAttribute('aria-pressed', String(Number(b.dataset.step) === step)));
    $('explain').textContent = EXPLAIN[step];
    const list = $('stories');
    list.replaceChildren();

    if (step < 2) {
        data.items.forEach((item) => {
            const merged = step === 1 && item.state === 'merged';
            list.append(story(item.title, `${item.source} · ${item.link}`,
                merged ? 'merged' : '', merged ? `merged into story ${item.into}` : ''));
        });
        return;
    }
    data.results.forEach((result) => {
        const retried = data.retried_on_second_run.includes(result.link);
        const li = story(result.title, `${result.source} · ${result.pubDate} · ${result.link}`,
            '', step === 3 ? (retried ? 'retried' : 'from cache') : '');
        li.append(el('span', result.snippet, 'snippet'));
        result.also_reported_by.forEach((o) =>
            li.append(el('span', `Also: ${o.source} · ${o.pubDate} · ${o.link}`, 'meta also')));
        list.append(li);
    });
}

[
    ['Raw items', c.raw_items],
    ['Unique stories returned', c.returned],
    ['Duplicates merged', c.merged_duplicates],
    ['Beyond the limit', c.beyond_limit],
    ['Downloads, request 1', c.urls_downloaded_first_run],
    ['Downloads, request 2', c.urls_downloaded_second_run],
    ['Test functions in repo', c.test_functions],
].forEach(([label, value]) => {
    const box = el('div');
    box.append(el('dt', label), el('dd', String(value)));
    $('counts').append(box);
});

document.querySelectorAll('[data-step]').forEach((b) =>
    b.addEventListener('click', () => show(Number(b.dataset.step))));
show(0);
