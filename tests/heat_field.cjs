// 只用 Node 自带模块模拟画布，核对热场定位、复用和窗口尺寸切换。
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

let width = 940, height = 340, nextFrame, resize, fills = 0, allocations = 0;
const ctx = {
  setTransform() {}, clearRect() {}, drawImage() {}, putImageData() {}, fillText() {},
  fillRect() { fills++; },
  measureText(text) { return { width: text.length * 6 }; },
  createImageData(w, h) {
    assert(w > 0 && h > 0);
    allocations++;
    return { data: new Uint8ClampedArray(w * h * 4) };
  },
};
const canvas = { getContext: () => ctx };
const sight = { style: {} }, tip = {}, listeners = {};
const field = {
  getBoundingClientRect: () => ({ width, height, left: 0, top: 0 }),
  querySelector: s => ({ canvas, ".sight": sight, ".readout": tip })[s],
  addEventListener: (name, fn) => { listeners[name] = fn; },
};
const sandbox = {
  window: {}, document: { createElement: () => canvas, addEventListener() {} },
  CSS: { escape: x => x },
  ResizeObserver: class { constructor(cb) { resize = cb; } observe() {} },
  requestAnimationFrame(fn) { nextFrame = fn; return 1; },
};
vm.runInNewContext(fs.readFileSync(path.join(__dirname, "../optiscout/static/heat.js"), "utf8"), sandbox);
const heat = sandbox.window.optiscoutHeat(field, { reduced: () => true });
const outline = { step: 2, files: [["src/a.py", 8, "aaaa"], ["src/b.py", 8, "aaaa"]] };
const show = (loc, shape = outline) => {
  heat.set({ outline: shape, theme: "dark", spots: [{ id: "C01", loc, level: "high", active: true }] });
  assert(nextFrame);
  const frame = nextFrame;
  nextFrame = null;
  frame(100);
  return sight.style.transform;
};

const first = show("src/a.py:3");
const initial = fills;
const second = show("src\\b.py:3-4");
assert.notEqual(first, second);
assert.equal(fills, initial, "仅更换建议时，不应重画地形");
assert.equal(allocations, 2, "画布尺寸不变时应复用像素缓冲");
assert.equal(nextFrame, null, "减弱动画模式不应在后台继续排帧");
assert.equal(show("./src/a.py:4"), first);
listeners.pointermove({ clientX: 35, clientY: 44 });
assert.equal(tip.textContent, "src/a.py:3");
listeners.pointermove({ clientX: 800, clientY: 300 });
assert.equal(tip.textContent, "");
const moved = show("src/a.py:3", { step: 2, files: outline.files.slice().reverse() });
assert.equal(moved, second, "更新轮廓后应按新顺序定位");
assert.equal(fills, initial * 2);
width = 0; height = 0; resize();
if (nextFrame) { const frame = nextFrame; nextFrame = null; frame(150); }
assert.equal(nextFrame, null);
width = 720; height = 340; resize();
assert.notEqual(sight.style.transform, moved);
assert(fills > initial * 2);
console.log("HEAT_OK");
