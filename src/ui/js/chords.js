// 吉他和弦圖
// 弦順序：6 弦(低 E) -> 1 弦(高 E)；-1 = 不彈
const OPEN = {
  "0:": [-1, 3, 2, 0, 1, 0], "0:7": [-1, 3, 2, 3, 1, 0], "0:maj7": [-1, 3, 2, 0, 0, 0],
  "2:": [-1, -1, 0, 2, 3, 2], "2:m": [-1, -1, 0, 2, 3, 1], "2:7": [-1, -1, 0, 2, 1, 2], "2:maj7": [-1, -1, 0, 2, 2, 2],
  "2:m7": [-1, -1, 0, 2, 1, 1], "2:sus4": [-1, -1, 0, 2, 3, 3],
  "4:": [0, 2, 2, 1, 0, 0], "4:m": [0, 2, 2, 0, 0, 0], "4:7": [0, 2, 0, 1, 0, 0], "4:m7": [0, 2, 0, 0, 0, 0],
  "4:maj7": [0, 2, 1, 1, 0, 0], "4:sus4": [0, 2, 2, 2, 0, 0],
  "7:": [3, 2, 0, 0, 0, 3], "7:7": [3, 2, 0, 0, 0, 1], "7:maj7": [3, 2, 0, 0, 0, 2],
  "9:": [-1, 0, 2, 2, 2, 0], "9:m": [-1, 0, 2, 2, 1, 0], "9:7": [-1, 0, 2, 0, 2, 0], "9:m7": [-1, 0, 2, 0, 1, 0],
  "9:maj7": [-1, 0, 2, 1, 2, 0], "9:sus4": [-1, 0, 2, 2, 3, 0],
  "5:maj7": [-1, -1, 3, 2, 1, 0], "11:7": [-1, 2, 1, 2, 0, 2],
};
const E_SHAPE = { "": [0, 2, 2, 1, 0, 0], m: [0, 2, 2, 0, 0, 0], 7: [0, 2, 0, 1, 0, 0], maj7: [0, -9, 1, 1, 0, -9],
  m7: [0, 2, 0, 0, 0, 0], sus4: [0, 2, 2, 2, 0, 0] };
const A_SHAPE = { "": [-9, 0, 2, 2, 2, 0], m: [-9, 0, 2, 2, 1, 0], 7: [-9, 0, 2, 0, 2, 0], maj7: [-9, 0, 2, 1, 2, 0],
  m7: [-9, 0, 2, 0, 1, 0], sus4: [-9, 0, 2, 2, 3, 0], dim: [-9, 0, 1, 2, 1, -9], m7b5: [-9, 0, 1, 0, 1, -9] };

export function shapeFor(root, q) {
  const key = `${root}:${q}`;
  if (OPEN[key]) return { frets: OPEN[key], barre: 0 };
  const cands = [];
  if (E_SHAPE[q] !== undefined) { const r = (root - 4 + 12) % 12 || 12; cands.push({ r, s: E_SHAPE[q] }); }
  if (A_SHAPE[q] !== undefined) { const r = (root - 9 + 12) % 12 || 12; cands.push({ r, s: A_SHAPE[q] }); }
  if (!cands.length) return null;
  cands.sort((a, b) => a.r - b.r);
  const { r, s } = cands[0];
  return { frets: s.map(x => x < -1 ? -1 : x + r), barre: r };
}

export function diagramSVG(shape, w = 54, h = 66) {
  if (!shape) return `<svg width="${w}" height="${h}"></svg>`;
  const fr = shape.frets.filter(x => x > 0);
  const lo = fr.length ? Math.min(...fr) : 1;
  const start = Math.max(...shape.frets) <= 4 ? 1 : lo;
  const x0 = 10, y0 = 12, dx = (w - 18) / 5, dy = (h - 18) / 4;
  let s = `<svg width="${w}" height="${h}" viewBox="0 0 ${w} ${h}">`;
  s += start === 1 ? `<rect x="${x0}" y="${y0 - 2}" width="${dx * 5}" height="3" fill="currentColor"/>`
                   : `<text x="${x0 + dx * 5 + 2}" y="${y0 + dy * 0.7}" font-size="8" fill="currentColor">${start}</text>`;
  for (let i = 0; i < 6; i++) s += `<line x1="${x0 + i * dx}" y1="${y0}" x2="${x0 + i * dx}" y2="${y0 + dy * 4}" stroke="currentColor" stroke-width=".8"/>`;
  for (let j = 0; j <= 4; j++) s += `<line x1="${x0}" y1="${y0 + j * dy}" x2="${x0 + dx * 5}" y2="${y0 + j * dy}" stroke="currentColor" stroke-width=".8"/>`;
  if (shape.barre && start > 1) {
    const y = y0 + (shape.barre - start + 0.5) * dy;
    const strs = shape.frets.map((f, i) => f === shape.barre ? i : -1).filter(i => i >= 0);
    if (strs.length > 1) s += `<rect x="${x0 + strs[0] * dx - 3}" y="${y - 3}" width="${(strs[strs.length - 1] - strs[0]) * dx + 6}" height="6" rx="3" fill="currentColor"/>`;
  }
  shape.frets.forEach((f, i) => {
    const x = x0 + i * dx;
    if (f < 0) s += `<text x="${x}" y="${y0 - 4}" font-size="8" text-anchor="middle" fill="currentColor">×</text>`;
    else if (f === 0) s += `<circle cx="${x}" cy="${y0 - 6}" r="2.3" fill="none" stroke="currentColor" stroke-width=".9"/>`;
    else s += `<circle cx="${x}" cy="${y0 + (f - start + 0.5) * dy}" r="3.2" fill="currentColor"/>`;
  });
  return s + `</svg>`;
}
