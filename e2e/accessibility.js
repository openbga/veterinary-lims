// Run after the application's controls have replaced their native counterparts.
// Chromium supplies role and name separately. Never include a form's value in a failure.
() => {
  const problems = [];
  const visible = el => !el.closest('[inert], [hidden], [aria-hidden=true]')
    && el.getClientRects().length && getComputedStyle(el).visibility === 'visible';
  const label = el => el.localName + (el.id ? '#' + el.id : '');
  const elements = selector => [...document.querySelectorAll(selector)].filter(visible);
  const counts = new Map();
  for (const el of document.querySelectorAll('[id]')) counts.set(el.id, (counts.get(el.id) || 0) + 1);
  const text = id => document.getElementById(id)?.textContent.trim();
  const ids = (el, attr) => (el.getAttribute(attr) || '').split(/\s+/).filter(Boolean);
  if (!document.documentElement.lang.trim()) problems.push('No document language');
  if (!document.title.trim()) problems.push('No document title');
  if (document.documentElement.scrollWidth > innerWidth) problems.push('Page scrolls sideways');
  for (const box of elements('.modal-body, .offcanvas-body, .vr-documentation-content')) {
    if (box.scrollWidth > box.clientWidth + 1) problems.push(box.classList[0] + ' scrolls sideways');
  }
  for (const image of elements('img:not([alt])')) problems.push(label(image) + ' missing alt');
  for (const el of elements('input:not([type=hidden],[type=button],[type=submit],[type=reset]), select, textarea, [role=combobox]')) {
    if (!el.getAttribute('aria-label')?.trim() && !ids(el, 'aria-labelledby').some(text)
      && !el.labels?.length) {
      problems.push(label(el) + ' needs a label');
    }
    if (el.matches('[aria-invalid=true]') && !ids(el, 'aria-describedby').some(text)) {
      problems.push(label(el) + ' has no error description');
    }
    const bounds = el.getBoundingClientRect();
    if (bounds.left < -1 || bounds.right > innerWidth + 1) {
      problems.push(label(el) + ' outside the viewport');
    }
  }
  for (const el of elements('[aria-labelledby], [aria-describedby]')) {
    for (const attr of ['aria-labelledby', 'aria-describedby']) {
      for (const id of ids(el, attr)) {
        if (!counts.has(id)) problems.push(label(el) + ' missing ' + attr + ' ' + id);
        else if (counts.get(id) > 1) problems.push(label(el) + ' ambiguous ' + attr + ' ' + id);
      }
    }
  }
  for (const el of elements('[tabindex]')) {
    if (el.tabIndex > 0) problems.push(label(el) + ' has a positive tabindex');
  }
  return [...new Set(problems)];
}
