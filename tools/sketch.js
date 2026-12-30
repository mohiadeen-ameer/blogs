// Draws hand-drawn (Excalidraw-like) shapes for tools/post_images.py.
// Reads a JSON list of shapes on stdin and prints SVG markup for them.
// Shapes: {type: "rect"|"cylinder"|"arrow", ...} — see sketch_cover() in post_images.py.
const rough = require("roughjs/bundled/rough.cjs.js");
const gen = rough.generator();

let input = "";
process.stdin.on("data", (c) => (input += c));
process.stdin.on("end", () => {
  const { shapes, seed } = JSON.parse(input);
  const out = [];
  const paths = (drawable) =>
    gen.toPaths(drawable).map((p) =>
      `<path d="${p.d}" stroke="${p.stroke}" stroke-width="${p.strokeWidth}" fill="${p.fill || "none"}"` +
      (drawable.options.strokeLineDash && p.fill === "none" ? ` stroke-dasharray="${drawable.options.strokeLineDash.join(" ")}"` : "") +
      ` stroke-linecap="round" stroke-linejoin="round"/>`).join("");
  shapes.forEach((s, i) => {
    const o = {
      seed: seed + i, roughness: s.roughness ?? 1.3, bowing: 1.2,
      stroke: s.stroke || "#e6e8f5", strokeWidth: s.strokeWidth || 2.2,
      fill: s.fill, fillStyle: "solid",
    };
    if (s.dash) o.strokeLineDash = s.dash;
    if (s.type === "rect") {
      out.push(paths(gen.rectangle(s.x, s.y, s.w, s.h, o)));
    } else if (s.type === "cylinder") {
      const ry = s.ry || 14, { x, y, w, h } = s;
      const body = `M${x} ${y + ry} L${x} ${y + h - ry} A${w / 2} ${ry} 0 0 0 ${x + w} ${y + h - ry} L${x + w} ${y + ry}`;
      out.push(paths(gen.path(body + ` A${w / 2} ${ry} 0 0 0 ${x} ${y + ry} Z`, { ...o, stroke: "none" })));
      out.push(paths(gen.path(body, { ...o, fill: undefined })));
      out.push(paths(gen.ellipse(x + w / 2, y + ry, w, ry * 2, o)));
    } else if (s.type === "arrow") {
      const pts = s.points;
      out.push(paths(pts.length > 2 ? gen.curve(pts, { ...o, fill: undefined }) : gen.line(...pts[0], ...pts[1], { ...o, fill: undefined })));
      const [x1, y1] = pts[pts.length - 2], [x2, y2] = pts[pts.length - 1];
      const a = Math.atan2(y2 - y1, x2 - x1), L = 16, sp = 0.45;
      const h1 = [x2 - L * Math.cos(a - sp), y2 - L * Math.sin(a - sp)], h2 = [x2 - L * Math.cos(a + sp), y2 - L * Math.sin(a + sp)];
      const ho = { ...o, fill: undefined, strokeLineDash: undefined };
      out.push(paths(gen.line(...h1, x2, y2, ho)) + paths(gen.line(...h2, x2, y2, ho)));
    }
  });
  process.stdout.write(out.join("\n"));
});
