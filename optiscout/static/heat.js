"use strict";
/* 代码热场：把整个项目按行铺开，建议所在的位置发热，影响越大越烫。
   地形来自扫描时记录的行轮廓（只有缩进和长度，没有代码内容）。这里只负责画，不读写任何数据。 */
window.optiscoutHeat = (field, { reduced }) => {
  const canvas = field.querySelector("canvas");
  const ctx = canvas.getContext("2d");
  const CELL = 6; // 热量在粗网格上计算，再放大成柔和的辉光
  const layer = () => { const c = document.createElement("canvas"); return { c, g: c.getContext("2d") }; };
  const mask = layer(); const tint = layer(); const glow = layer(); const body = layer();
  const LEVEL = { high: 1, med: .74, low: .5 };
  // 色带依次是冷、温、热、最热。每个颜色后面是辉光的不透明度。
  const RAMPS = {
    dark: [[0, 58, 54, 104, 0], [.18, 84, 48, 142, .3], [.38, 162, 38, 128, .55], [.58, 232, 66, 82, .68], [.78, 255, 138, 46, .78], [1, 255, 232, 150, .9]],
    light: [[0, 182, 178, 202, 0], [.18, 166, 140, 206, .3], [.38, 190, 92, 164, .42], [.58, 224, 78, 92, .5], [.78, 238, 96, 30, .66], [1, 196, 40, 6, .8]],
  };
  const COOL = { dark: [84, 220, 206], light: [10, 132, 124] };

  let W = 0, H = 0, dpr = 1, cols = 0, rows = 0;
  let data = { outline: null, spots: [], theme: "dark", progress: null, idle: false };
  let bars = [], names = [], spots = [], trail = new Float32Array(0);
  const byFile = new Map(), columns = [];
  let glowPixels, bodyPixels;
  let wander = [], raf = 0, sweep = 0, last = 0, lut = null, hovering = false;

  const ramp = (theme) => {
    const stops = RAMPS[theme]; const out = new Uint8ClampedArray(256 * 4);
    for (let i = 0; i < 256; i++) {
      const t = i / 255; let k = 1;
      while (k < stops.length - 1 && stops[k][0] < t) k++;
      const a = stops[k - 1]; const b = stops[k]; const f = Math.min(1, Math.max(0, (t - a[0]) / (b[0] - a[0])));
      for (let c = 0; c < 4; c++) out[i * 4 + c] = (a[c + 1] + (b[c + 1] - a[c + 1]) * f) * (c === 3 ? 255 : 1);
    }
    return out;
  };

  // ---------- 地形 ----------
  function terrain() {
    bars = []; names = [];
    byFile.clear(); columns.length = 0;
    const files = Array.isArray(data.outline?.files) ? data.outline.files.filter((f) =>
      Array.isArray(f) && typeof f[0] === "string" && Number.isSafeInteger(f[1]) && typeof f[2] === "string") : [];
    if (!files.length || !W || !H) return;
    const slim = H < 130; const top = slim ? 12 : 32, bottom = slim ? 10 : 16, side = W < 820 ? 16 : W < 1180 ? 28 : 40, gap = 16;
    const height = H - top - bottom; const width = W - side * 2;
    const total = files.reduce((n, f) => n + f[2].length + 1, 0);
    // 行高从大到小试，取第一个放得下的。文件少时每个文件单独起一列。
    let row = 1.5, own = false, count = 1;
    for (const h of [11, 9, 7, 6, 5, 4, 3, 2.5, 2, 1.5]) {
      const per = Math.max(1, Math.floor(height / h));
      const alone = files.reduce((n, f) => n + Math.ceil(Math.max(1, f[2].length) / per), 0);
      const limit = Math.max(3, Math.floor(width / (h > 5 ? 150 : h > 3 ? 90 : 46)));
      row = h;
      if (alone <= limit) { own = true; count = alone; break; }
      if (Math.ceil(total / per) <= limit) { own = false; count = Math.ceil(total / per); break; }
      count = Math.ceil(total / per);
    }
    const per = Math.max(1, Math.floor(height / row));
    // 列之间留缝，大项目列多，缝也跟着变窄，地形始终铺满整个宽度。
    const pitch = Math.min(476, (width + gap) / count); const colW = Math.max(1, pitch - Math.min(gap, pitch * .18));
    let col = 0, line = 0;
    const step = data.outline.step || 1;
    for (const [path, lines, shape] of files) {
      const key = norm(path);
      if (!byFile.has(key)) byFile.set(key, []);
      const fileBars = byFile.get(key);
      if (own && line) { col++; line = 0; }
      if (own || (colW > 60 && line === 0)) names.push({ x: side + col * pitch, w: colW, text: path });
      for (let i = 0; i < Math.max(1, shape.length); i++) {
        if (line >= per) { col++; line = 0; }
        const code = shape.length ? shape.charCodeAt(i) - 35 : 0;
        const indent = code % 6; const len = Math.floor(code / 6);
        const unit = colW / 20;
        bars.push({ x: side + col * pitch + (len ? indent * unit : 0), y: top + line * row, w: len ? Math.max(2, Math.min(colW - indent * unit, len * unit * 1.25)) : 0, h: Math.max(1, row * .56), cx: side + col * pitch, cw: colW, path, from: i * step + 1, to: Math.min(lines, (i + 1) * step) });
        const bar = bars.at(-1);
        fileBars.push(bar);
        if (!columns[col]) columns[col] = [];
        columns[col].push(bar);
        line++;
      }
      line++;
    }
  }

  const norm = (p) => String(p).replaceAll("\\", "/").replace(/^\.\//, "");
  function place() {
    const old = new Map(spots.map((s) => [s.id, s]));
    spots = data.spots.map((s, i) => {
      const m = String(s.loc || "").match(/^(.*?)(?::(\d+)(?:-(\d+))?)?$/);
      if (!m) return { ...s, x: W / 2, y: H / 2, reach: 0, target: 0, heat: 0 };
      const path = norm(m[1]); const from = Number(m[2] || 1); const to = Math.max(from, Number(m[3] || from));
      const hit = (byFile.get(path) || []).filter((b) => b.to >= from && b.from <= to);
      const row = bars[0]?.h || 6;
      const pos = hit.length
        ? { x: hit[0].cx + Math.min(hit[0].cw * .36, 90), y: (hit[0].y + hit.filter((b) => b.cx === hit[0].cx).at(-1).y + row) / 2, reach: hit.filter((b) => b.cx === hit[0].cx).length * row }
        : { x: W * (i + 1) / (data.spots.length + 1), y: H * (.42 + .16 * (i % 2)), reach: 0, lost: bars.length > 0 };
      // 代码已经改动、位置对不上时只留标签，不乱指地方发热。
      const target = pos.lost ? 0 : (s.cool ? .12 : (LEVEL[s.level] || .5) * (s.active ? 1 : .78)) * (s.busy ? .9 : 1);
      return { ...s, ...pos, target, heat: reduced() ? target : old.get(s.id)?.heat ?? 0 };
    });
  }

  // ---------- 绘制 ----------
  function size() {
    const r = field.getBoundingClientRect();
    const w = Math.round(r.width), h = Math.round(r.height), d = Math.min(2, window.devicePixelRatio || 1);
    if (w === W && h === H && d === dpr) return false;
    W = w; H = h; dpr = d;
    for (const c of [canvas, mask.c, tint.c]) { c.width = Math.max(1, W * dpr); c.height = Math.max(1, H * dpr); }
    cols = Math.ceil(W / CELL) + 1; rows = Math.ceil(H / CELL) + 1;
    for (const l of [glow, body]) { l.c.width = cols; l.c.height = rows; }
    glowPixels = glow.g.createImageData(cols, rows);
    bodyPixels = body.g.createImageData(cols, rows);
    trail = new Float32Array(cols * rows);
    return true;
  }

  function stencil() {
    const g = mask.g;
    g.setTransform(dpr, 0, 0, dpr, 0, 0); g.clearRect(0, 0, W, H);
    g.fillStyle = "#fff";
    if (bars.length) for (const b of bars) { if (b.w) g.fillRect(b.x, b.y, b.w, b.h); }
    else for (let y = 13; y < H; y += 22) for (let x = 14; x < W; x += 22) g.fillRect(x, y, 2, 2);
  }

  function heatmaps(time) {
    const a = glowPixels, b = bodyPixels;
    const src = spots.map((s) => {
      const r = 22 + 46 * s.heat + Math.min(40, s.reach * .5); const pulse = s.busy && !reduced() ? .82 + .18 * Math.sin(time / 260) : 1;
      return { x: s.x, y: s.y, r2: 1 / (r * r), h: s.heat * pulse };
    });
    for (const w of wander) src.push({ x: w.x, y: w.y, r2: 1 / (w.r * w.r), h: w.h });
    for (let j = 0, i = 0; j < rows; j++) for (let k = 0; k < cols; k++, i++) {
      let t = trail[i];
      const x = k * CELL, y = j * CELL;
      for (const s of src) { const dx = (x - s.x) * .72, dy = y - s.y; const q = (dx * dx + dy * dy) * s.r2; if (q < 6) t = 1 - (1 - t) * (1 - Math.min(.97, s.h * Math.exp(-q * 1.5))); }
      const c = Math.min(255, Math.max(0, t * 255)) | 0; const p = i * 4;
      a.data[p] = b.data[p] = lut[c * 4]; a.data[p + 1] = b.data[p + 1] = lut[c * 4 + 1]; a.data[p + 2] = b.data[p + 2] = lut[c * 4 + 2];
      a.data[p + 3] = lut[c * 4 + 3]; b.data[p + 3] = 255;
    }
    glow.g.putImageData(a, 0, 0); body.g.putImageData(b, 0, 0);
  }

  function draw(time) {
    // 首页待机时，几团余热在空网格上慢慢游走。
    if (data.idle && !reduced()) {
      const u = time / 1000;
      wander = [[.8, .3, .5, .13, .17], [.66, .74, .42, .11, .09], [.93, .68, .36, .07, .15]].map(([x, y, h, a, b], i) => ({ x: W * (x + .07 * Math.sin(u * a * 2 + i)), y: H * (y + .13 * Math.cos(u * b * 2 + i * 2)), h: h + .12 * Math.sin(u * .5 + i * 1.7), r: Math.min(W, H) * .3 }));
    } else wander = [];
    heatmaps(time);
    const spread = [0, 0, cols * CELL, rows * CELL];
    tint.g.setTransform(dpr, 0, 0, dpr, 0, 0); tint.g.globalCompositeOperation = "copy"; tint.g.imageSmoothingQuality = "high";
    tint.g.drawImage(mask.c, 0, 0, W, H);
    tint.g.globalCompositeOperation = "source-in"; tint.g.drawImage(body.c, ...spread);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0); ctx.clearRect(0, 0, W, H); ctx.imageSmoothingQuality = "high";
    ctx.globalAlpha = data.theme === "dark" ? .5 : .42; ctx.drawImage(glow.c, ...spread); ctx.globalAlpha = 1;
    if (data.progress == null) ctx.drawImage(tint.c, 0, 0, W, H);
    else {
      // 检查进行中：地形随真实进度从左到右显影，前方保持暗淡。
      const edge = W * Math.min(1, Math.max(.02, data.progress / 100));
      ctx.globalAlpha = .3; ctx.drawImage(tint.c, 0, 0, W, H); ctx.globalAlpha = 1;
      ctx.save(); ctx.beginPath(); ctx.rect(0, 0, edge, H); ctx.clip(); ctx.drawImage(tint.c, 0, 0, W, H); ctx.restore();
      const line = reduced() ? edge : edge * ((sweep % 2600) / 2600);
      const g = ctx.createLinearGradient(line - 90, 0, line, 0);
      const hot = data.theme === "dark" ? "255,138,46" : "214,72,16";
      g.addColorStop(0, `rgba(${hot},0)`); g.addColorStop(1, `rgba(${hot},.2)`);
      ctx.fillStyle = g; ctx.fillRect(Math.max(0, line - 90), 0, Math.min(90, line), H);
      ctx.fillStyle = `rgba(${hot},.95)`; ctx.fillRect(line, 0, 1.5, H);
      ctx.fillStyle = `rgba(${hot},.4)`; ctx.fillRect(edge, 0, 1, H);
    }
    for (const s of spots) if (s.cool) {
      const c = COOL[data.theme].join(","); const g = ctx.createRadialGradient(s.x, s.y, 0, s.x, s.y, 70);
      g.addColorStop(0, `rgba(${c},${.6 * (1 - s.heat * .7)})`); g.addColorStop(1, `rgba(${c},0)`);
      ctx.fillStyle = g; ctx.fillRect(s.x - 70, s.y - 70, 140, 140);
    }
    if (names.length && H > 130) {
      ctx.font = '11px "Cascadia Mono", Consolas, "Microsoft YaHei UI", monospace'; ctx.textBaseline = "alphabetic";
      ctx.fillStyle = data.theme === "dark" ? "rgba(196,190,220,.62)" : "rgba(60,54,86,.72)";
      let end = -1;
      for (const n of names) {
        if (n.x < end) continue;
        let text = n.text; const room = Math.max(n.w - 6, 40);
        if (ctx.measureText(text).width > room) text = text.split("/").pop();
        while (text.length > 3 && ctx.measureText(text + "…").width > room) text = text.slice(0, -1);
        if (text !== n.text && !n.text.endsWith(text)) text += "…";
        ctx.fillText(text, n.x, 20); end = n.x + ctx.measureText(text).width + 6;
      }
    }
  }

  function frame(time) {
    raf = 0;
    if (!W || !H || !lut || document.hidden) return;
    const dt = Math.min(50, time - last || 16); last = time;
    let moving = (data.progress != null || data.idle) && !reduced();
    for (const s of spots) {
      const d = s.target - s.heat;
      if (Math.abs(d) > .004) { s.heat += d * Math.min(1, dt / (s.cool ? 420 : 170)); moving = true; } else s.heat = s.target;
      if (s.busy && !reduced()) moving = true;
    }
    let warm = 0;
    const fade = Math.pow(.955, dt / 16);
    for (let i = 0; i < trail.length; i++) if (trail[i]) { trail[i] = trail[i] < .006 ? 0 : trail[i] * fade; warm = 1; }
    sweep += dt;
    draw(time);
    if ((moving || warm) && !document.hidden) ask();
  }
  const ask = () => { if (!raf) raf = requestAnimationFrame(frame); };

  function layout(rebuild) {
    if (rebuild) { terrain(); stencil(); }
    place(); marks(); ask();
  }

  // 编号标签放在热点旁边。互相挤住时往下让，仍留在画面内。
  function marks() {
    // 先把瞄准框的位置占住，其他标签不能盖住它。
    const aim = spots.find((s) => s.active);
    const used = aim ? [{ x: aim.x - 26, y: aim.y - 26, w: 40, h: 52 }] : [];
    for (const s of [...spots].sort((a, b) => Number(!!b.active) - Number(!!a.active))) {
      const el = field.querySelector(`[data-spot="${CSS.escape(s.id)}"]`);
      if (!el) continue;
      const w = el.offsetWidth || 60, h = el.offsetHeight || 26;
      const fit = (v) => Math.min(W - w - 10, Math.max(10, v));
      let x = fit(s.x + 16);
      let y = Math.min(H - h - 8, Math.max(26, s.y - h / 2));
      const clash = (px, py) => used.find((u) => px < u.x + u.w + 4 && u.x < px + w + 4 && py < u.y + u.h + 3 && u.y < py + h + 3);
      if (clash(x, y) && !clash(fit(s.x - w - 16), y)) x = fit(s.x - w - 16);
      for (let n = 0; n < 12; n++) {
        const hit = clash(x, y);
        if (!hit) break;
        y = hit.y + hit.h + 3; if (y > H - h - 4) y = Math.max(4, used.reduce((m, u) => Math.min(m, u.y), H) - h - 3);
      }
      used.push({ x, y, w, h });
      el.style.transform = `translate(${Math.round(x)}px, ${Math.round(y)}px)`;
    }
    const on = spots.find((s) => s.active); const sight = field.querySelector(".sight");
    if (sight) { sight.hidden = !on; if (on) sight.style.transform = `translate(${Math.round(Math.max(32, on.x))}px, ${Math.round(Math.min(H - 32, Math.max(32, on.y)))}px)`; }
  }

  // 指针经过会留下余温，几秒后散去。只是手感，不代表任何数据。
  function touch(e) {
    const r = field.getBoundingClientRect(); const x = e.clientX - r.left, y = e.clientY - r.top;
    if (x < 0 || y < 0 || x > W || y > H) return;
    if (!reduced()) {
      const power = data.idle ? .5 : .16; const reach = data.idle ? 9 : 5;
      const cx = Math.round(x / CELL), cy = Math.round(y / CELL);
      for (let j = -reach; j <= reach; j++) for (let k = -reach; k <= reach; k++) {
        const px = cx + k, py = cy + j; if (px < 0 || py < 0 || px >= cols || py >= rows) continue;
        const i = py * cols + px; trail[i] = Math.max(trail[i], power * Math.exp(-(k * k + j * j) / (reach * 1.9)));
      }
      ask();
    }
    // 只在指针所在列找行，不为每次移动扫描整个项目。
    let b;
    for (const column of columns) {
      const first = column[0];
      if (x < first.cx) break;
      if (x > first.cx + first.cw) continue;
      b = column.find(q => y >= q.y && y < q.y + q.h * 1.8);
      if (b) break;
    }
    const tip = field.querySelector(".readout");
    if (tip) { tip.textContent = b ? `${b.path}:${b.from}` : ""; hovering = !!b; }
  }
  field.addEventListener("pointermove", touch, { passive: true });
  field.addEventListener("pointerleave", () => { const tip = field.querySelector(".readout"); if (tip && hovering) tip.textContent = ""; hovering = false; });
  new ResizeObserver(() => { if (size()) layout(true); }).observe(field);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) ask(); });

  return {
    set(next) {
      const theme = next.theme !== data.theme || !lut;
      const before = data.outline;
      data = { ...data, ...next };
      if (theme) lut = ramp(data.theme);
      layout(size() || before !== data.outline);
    },
  };
};
