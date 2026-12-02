import { esc } from "./constants.js";

function sanitizeHref(rawUrl) {
  const url = (rawUrl || "").trim();
  if (/^(https?:\/\/|\/)/i.test(url)) {
    return esc(url);
  }
  return null;
}

function renderInline(raw) {
  let text = esc(raw);

  // 1. Protect inline code spans first
  const codeTokens = [];
  text = text.replace(/`([^`\n]+)`/g, (_, code) => {
    const idx = codeTokens.length;
    codeTokens.push(`<code class="md-code">${code}</code>`);
    return `\u0000C${idx}\u0000`;
  });

  // 2. Safe links [label](url)
  text = text.replace(/\[([^\]]+)\]\(([^)\s]+)\)/g, (match, label, href) => {
    const safe = sanitizeHref(href);
    if (!safe) return label;
    return `<a class="md-link" href="${safe}" target="_blank" rel="noopener noreferrer">${label}</a>`;
  });

  // 3. Bold + Italic, Bold, Italic (avoid italicizing snake_case identifiers like item_item / roc_auc)
  text = text.replace(/\*\*\*([^*\n]+)\*\*\*/g, "<strong><em>$1</em></strong>");
  text = text.replace(/\*\*([^*\n]+)\*\*/g, "<strong>$1</strong>");
  text = text.replace(/__([^_\n]+)__/g, "<strong>$1</strong>");
  text = text.replace(/~~([^~\n]+)~~/g, "<del>$1</del>");
  text = text.replace(/(^|[^*\w])\*([^*\n]+?)\*(?!\*)/g, "$1<em>$2</em>");
  text = text.replace(/(^|[^_\w])_([^_\n]+?)_(?![\w_])/g, "$1<em>$2</em>");

  // 4. Restore inline code spans
  text = text.replace(/\u0000C(\d+)\u0000/g, (_, i) => codeTokens[Number(i)]);
  return text;
}

function splitTableRow(line) {
  let trimmed = line.trim();
  if (trimmed.startsWith("|")) trimmed = trimmed.slice(1);
  if (trimmed.endsWith("|")) trimmed = trimmed.slice(0, -1);
  return trimmed.split("|").map((cell) => cell.trim());
}

function isTableSeparator(line) {
  const trimmed = line.trim();
  if (!trimmed.includes("|") && !trimmed.includes("-")) return false;
  const cells = splitTableRow(trimmed);
  return cells.length >= 2 && cells.every((c) => /^:?-{3,}:?$/.test(c));
}

function tableAlignments(sepLine) {
  return splitTableRow(sepLine).map((c) => {
    const left = c.startsWith(":");
    const right = c.endsWith(":");
    if (left && right) return "center";
    if (right) return "right";
    return "left";
  });
}

function isBlockStart(lines, idx) {
  const line = lines[idx];
  if (!line.trim()) return true;
  if (/^\u0000F\d+\u0000$/.test(line.trim())) return true;
  if (/^#{1,6}\s+/.test(line)) return true;
  if (/^\s*([-*_])\s*\1\s*\1[\s\-*_]*$/.test(line)) return true;
  if (/^\s*>\s?/.test(line)) return true;
  if (/^\s*[-*+•]\s+/.test(line)) return true;
  if (/^\s*\d+\.\s+/.test(line)) return true;
  if (idx + 1 < lines.length && line.includes("|") && isTableSeparator(lines[idx + 1])) return true;
  return false;
}

/**
 * Safe zero-dependency Markdown -> HTML renderer for chat messages.
 * Supports headings, bold/italic/strikethrough, inline code, fenced code blocks,
 * ordered/unordered lists, blockquotes, horizontal rules, GFM tables, and safe links.
 */
export function renderMarkdown(source) {
  const raw = String(source ?? "").replace(/\r\n?/g, "\n");
  if (!raw.trim()) return "";

  // Extract fenced code blocks before line splitting
  const fencedBlocks = [];
  const preprocessed = raw.replace(/```([a-zA-Z0-9_-]*)\n([\s\S]*?)```/g, (_, lang, body) => {
    const idx = fencedBlocks.length;
    const langAttr = lang ? ` data-lang="${esc(lang)}"` : "";
    const trimmedBody = body.replace(/\n$/, "");
    fencedBlocks.push(`<pre class="md-pre"${langAttr}><code>${esc(trimmedBody)}</code></pre>`);
    return `\n\u0000F${idx}\u0000\n`;
  });

  const lines = preprocessed.split("\n");
  const out = [];
  let i = 0;

  while (i < lines.length) {
    const line = lines[i];
    const trimmed = line.trim();

    if (!trimmed) {
      i++;
      continue;
    }

    // Fenced code placeholder
    const fenceMatch = trimmed.match(/^\u0000F(\d+)\u0000$/);
    if (fenceMatch) {
      out.push(fencedBlocks[Number(fenceMatch[1])]);
      i++;
      continue;
    }

    // Horizontal rule
    if (/^\s*([-*_])\s*\1\s*\1[\s\-*_]*$/.test(line)) {
      out.push('<hr class="md-hr">');
      i++;
      continue;
    }

    // Heading (# .. ######)
    const headingMatch = line.match(/^(#{1,6})\s+(.*)$/);
    if (headingMatch) {
      const level = Math.min(6, headingMatch[1].length + 2); // map # -> h3, ## -> h4 ...
      out.push(`<h${level} class="md-h md-h${headingMatch[1].length}">${renderInline(headingMatch[2].trim())}</h${level}>`);
      i++;
      continue;
    }

    // GFM Table
    if (i + 1 < lines.length && line.includes("|") && isTableSeparator(lines[i + 1])) {
      const headers = splitTableRow(line);
      const aligns = tableAlignments(lines[i + 1]);
      i += 2;
      const bodyRows = [];
      while (i < lines.length && lines[i].trim() && lines[i].includes("|")) {
        bodyRows.push(splitTableRow(lines[i]));
        i++;
      }
      const thHtml = headers
        .map((h, col) => `<th style="text-align:${aligns[col] || "left"}">${renderInline(h)}</th>`)
        .join("");
      const trHtml = bodyRows
        .map((row) => {
          const cells = headers
            .map((_, col) => {
              const align = aligns[col] || "left";
              const numCls = align === "right" ? ' class="num"' : "";
              return `<td${numCls} style="text-align:${align}">${renderInline(row[col] ?? "")}</td>`;
            })
            .join("");
          return `<tr>${cells}</tr>`;
        })
        .join("");
      out.push(`<div class="md-table-wrap"><table class="md-table"><thead><tr>${thHtml}</tr></thead><tbody>${trHtml}</tbody></table></div>`);
      continue;
    }

    // Blockquote
    if (/^\s*>\s?/.test(line)) {
      const quoteLines = [];
      while (i < lines.length && /^\s*>\s?/.test(lines[i])) {
        quoteLines.push(lines[i].replace(/^\s*>\s?/, ""));
        i++;
      }
      out.push(`<blockquote class="md-quote">${renderMarkdown(quoteLines.join("\n"))}</blockquote>`);
      continue;
    }

    // Unordered list
    if (/^\s*[-*+•]\s+/.test(line)) {
      const items = [];
      while (i < lines.length && /^\s*[-*+•]\s+/.test(lines[i])) {
        items.push(lines[i].replace(/^\s*[-*+•]\s+/, "").trim());
        i++;
      }
      out.push(`<ul class="md-list">${items.map((it) => `<li>${renderInline(it)}</li>`).join("")}</ul>`);
      continue;
    }

    // Ordered list
    if (/^\s*\d+\.\s+/.test(line)) {
      const items = [];
      while (i < lines.length && /^\s*\d+\.\s+/.test(lines[i])) {
        items.push(lines[i].replace(/^\s*\d+\.\s+/, "").trim());
        i++;
      }
      out.push(`<ol class="md-list">${items.map((it) => `<li>${renderInline(it)}</li>`).join("")}</ol>`);
      continue;
    }

    // Paragraph (group consecutive plain lines until blank or next block)
    const paraLines = [];
    while (i < lines.length && !isBlockStart(lines, i)) {
      paraLines.push(lines[i]);
      i++;
    }
    if (paraLines.length) {
      out.push(`<p class="md-p">${paraLines.map((l) => renderInline(l)).join("<br>")}</p>`);
    } else {
      out.push(`<p class="md-p">${renderInline(line)}</p>`);
      i++;
    }
  }

  return out.join("");
}
