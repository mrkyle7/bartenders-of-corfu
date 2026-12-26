// The rule book, drawn from data.js: the bar top's Rules panel and the
// /rules page (static/rules.html) both show it.

import { BAG_COUNTS, RULES, RULES_INTRO } from './data.js';

function el(tag, { cls, text, ...attrs } = {}, ...children) {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined) node.textContent = text;
    for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, value);
    node.append(...children.filter(Boolean));
    return node;
}

function bagTable() {
    const { caption, head, rows } = BAG_COUNTS;
    return el('table', { cls: 'rule-table' },
        el('caption', { text: caption }),
        el('thead', {}, el('tr', {}, ...head.map((text) => el('th', { scope: 'col', text })))),
        el('tbody', {}, ...rows.map(([first, ...rest]) => el('tr', {},
            el('th', { scope: 'row', text: first }),
            ...rest.map((text) => el('td', { text }))))));
}

// heading: the level for each part's title, one below the page's or panel's.
export function rulebook(heading = 'h3') {
    return el('section', { cls: 'rulebook', 'aria-label': 'Rules' },
        el('p', { cls: 'rulebook-intro', text: RULES_INTRO }),
        el('div', { cls: 'rulebook-pages' }, ...RULES.map((part) => el('section', { cls: 'rule-part' },
            el(heading, { cls: 'rule-title', text: part.title }),
            part.lead && el('p', { cls: 'rule-lead', text: part.lead }),
            el('ul', {}, ...part.items.map((text) => el('li', { text }))),
            part.bag && bagTable()))));
}
