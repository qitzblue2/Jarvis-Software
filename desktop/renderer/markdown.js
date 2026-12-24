// Minimal, safe markdown: everything is HTML-escaped first, then a few patterns are formatted.
'use strict';

function esc(s) {
  return String(s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

function inline(s) {
  return s
    .replace(/`([^`\n]+)`/g, '<code>$1</code>')
    .replace(/\*\*([^*\n]+)\*\*/g, '<b>$1</b>')
    .replace(/(^|[\s(])\*([^*\n]+)\*(?=[\s).,!?]|$)/g, '$1<i>$2</i>');
}

function renderMarkdown(src) {
  const parts = String(src).split(/```[\w-]*\n?/);
  let html = '';
  parts.forEach((part, i) => {
    if (i % 2 === 1) { html += `<pre><code>${esc(part.replace(/\n$/, ''))}</code></pre>`; return; }
    const blocks = esc(part).split(/\n{2,}/);
    for (const b of blocks) {
      if (!b.trim()) continue;
      const lines = b.split('\n');
      if (lines.every((l) => /^\s*[-*•]\s+/.test(l) || !l.trim())) {
        html += '<ul>' + lines.filter((l) => l.trim()).map((l) => `<li>${inline(l.replace(/^\s*[-*•]\s+/, ''))}</li>`).join('') + '</ul>';
      } else if (lines.every((l) => /^\s*\d+[.)]\s+/.test(l) || !l.trim())) {
        html += '<ol>' + lines.filter((l) => l.trim()).map((l) => `<li>${inline(l.replace(/^\s*\d+[.)]\s+/, ''))}</li>`).join('') + '</ol>';
      } else if (/^#{1,4}\s/.test(lines[0])) {
        html += `<p><b>${inline(lines[0].replace(/^#{1,4}\s/, ''))}</b></p>` +
          (lines.length > 1 ? `<p>${inline(lines.slice(1).join('<br>'))}</p>` : '');
      } else {
        html += `<p>${inline(lines.join('<br>'))}</p>`;
      }
    }
  });
  return html;
}

window.renderMarkdown = renderMarkdown;
window.esc = esc;
