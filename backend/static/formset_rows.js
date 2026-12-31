'use strict';
// A progressive helper for Django formsets. The server still owns all validation,
// including INITIAL_FORMS, DELETE, max_num, permissions and the saved version.
for (const section of document.querySelectorAll('[data-formset-prefix]')) {
  const prefix = section.dataset.formsetPrefix;
  const rows = section.querySelector('[data-formset-rows]');
  const template = section.querySelector('template[data-formset-empty]');
  const add = section.querySelector('[data-formset-add]');
  const status = section.querySelector('[data-formset-status]');
  const management = (suffix) => [...section.querySelectorAll('input[type="hidden"]')]
    .find(input => input.name === prefix + '-' + suffix);
  const total = management('TOTAL_FORMS'), maximum = management('MAX_NUM_FORMS');
  if (!prefix || !rows || !template || !add || !status || !total || !maximum) continue;

  function counts() {
    // Refuse to append if management data is already incomplete, malformed
    // or truncated by server validation. The normal server form stays intact.
    if (!/^\d+$/.test(total.value) || !/^\d+$/.test(maximum.value)) return null;
    const count = Number(total.value), max = Number(maximum.value);
    if (!Number.isSafeInteger(count) || !Number.isSafeInteger(max)
        || count !== rows.children.length || count > max) return null;
    return { count, max };
  }
  if (!counts()) continue;
  function refresh() {
    const state = counts();
    add.disabled = !state || state.count >= state.max;
    status.textContent = !state ? 'Zeilenanzahl bitte prüfen.'
      : state.count === state.max ? `${state.count} von ${state.max} Zeilen · Maximum erreicht`
      : `${state.count} von ${state.max} Zeilen`;
  }
  add.hidden = false;
  status.hidden = false;
  refresh();

  add.addEventListener('click', () => {
    const state = counts();
    if (!state || state.count >= state.max) return;
    const fragment = template.content.cloneNode(true);
    // Only the inert, server-generated empty template is cloned and indexed.
    // Previously entered values, error markup and DELETE controls are untouched.
    for (const element of fragment.querySelectorAll('*')) {
      for (const attr of element.getAttributeNames()) {
        const value = element.getAttribute(attr);
        if (value.includes('__prefix__')) {
          element.setAttribute(attr, value.replaceAll('__prefix__', String(state.count)));
        }
      }
    }
    const legend = fragment.querySelector('[data-formset-legend]');
    if (legend) legend.textContent = `${section.dataset.formsetRowLabel} ${state.count + 1}`;
    const first = fragment.querySelector('input:not([type="hidden"]):not([type="checkbox"]):not([disabled]), select:not([disabled]), textarea:not([disabled])');
    rows.append(fragment);
    total.value = String(state.count + 1);
    refresh();
    if (first) {
      first.focus({ preventScroll: true });
      const rect = first.getBoundingClientRect();
      if (rect.top < 0 || rect.bottom > window.innerHeight) {
        first.scrollIntoView({ block: 'nearest', inline: 'nearest', behavior: 'instant' });
      }
    }
  });
}
