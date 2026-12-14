/* 3D 구 보기. 보이는 노드를 단위 구 표면에 고르게 펴 놓고 드래그로 돌리고 휠로 확대해
   고른다. 엣지는 구 안을 가로지르는 직선(현)으로 그린다. 무엇을 어떤 색으로 보일지는
   2D 보기와 같은 상태(필터·선택·강조)를 host 에서 받는다.

   배치: 2D 레이아웃 중심에서 본 방향은 경도로, 중심에서 가까운 순위는 위도로 옮긴다
   (면적 보존: 순위 u 의 노드는 cos θ = 1 − 2u). 2D 에서 가까운 노드는 구에서도 가깝고,
   빽빽한 중심부는 앞쪽 반구에 넓게 펼진다. 그다음 서로 겹친 노드만 밀어 띄운다.

   입체감: 왼쪽 위에서 빛을 받는 연한 구의 음영 위에, 뒤쪽 노드와 구 안의 엣지를 그리고
   유리 같은 앞쪽 표면(반사광·가장자리 음영)을 덮은 뒤 앞쪽 노드를 올린다. 노드와 엣지는
   화면에서 멀수록(뒤쪽일수록) 흐리다. 엣지는 앞뒤로 길게 걸친 것을 도막으로 나눠 도막마다
   깊이만큼 흐리게 한다. */
(() => {
  'use strict';

  const D = 4;                // camera distance in sphere radii (mild perspective)
  const HORIZON = 1 / D;      // view-space z above which a point of the sphere faces the camera
  const SIZE_ANGLE = 0.0018;  // node size → angle on the sphere, for spacing
  const NODE_SCALE = 0.6;     // node size → rendered radius (px) at zoom 1
  const LABEL_MIN = 5;        // rendered radius (px) from which a node is labelled unprompted
  const MAX_LABELS = 300;
  const MAX_EDGE_LABELS = 80;
  const ZOOM = [0.5, 40];
  const FONT = '"Noto Sans KR", "Apple SD Gothic Neo", system-ui, sans-serif';
  const EDGE_ALPHA = 0.45;    // an edge at the very front; deeper ones fade from there
  const FAR_SIDE = 0.6;       // nodes behind the surface, seen through it
  const LEVELS = 12;          // opacity steps edges are batched by
  const SPIN_SPEED = 2 * Math.PI / 120000;  // one revolution every two minutes

  const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));
  // Depth cue: 0.08 at the back of the sphere (view-space z = −1), 1 at its front (z = 1).
  const fade = (z) => 0.08 + 0.92 * ((clamp(z, -1, 1) + 1) / 2) ** 1.2;
  const ease = (p) => 1 - (1 - p) ** 3;

  /** Rotation by `angle` about the unit axis (x, y, z), row-major 3×3. */
  function rotation(x, y, z, angle) {
    const c = Math.cos(angle), s = Math.sin(angle), C = 1 - c;
    return [c + x * x * C, x * y * C - z * s, x * z * C + y * s,
      y * x * C + z * s, c + y * y * C, y * z * C - x * s,
      z * x * C - y * s, z * y * C + x * s, c + z * z * C];
  }

  function multiply(a, b) {
    const m = new Array(9);
    for (let r = 0; r < 3; r++) {
      for (let c = 0; c < 3; c++) m[3 * r + c] = a[3 * r] * b[c] + a[3 * r + 1] * b[3 + c] + a[3 * r + 2] * b[6 + c];
    }
    return m;
  }

  // Rounding drift of many small turns, removed (Gram–Schmidt on the rows).
  function orthonormalize(m) {
    const n0 = Math.hypot(m[0], m[1], m[2]);
    const r0 = [m[0] / n0, m[1] / n0, m[2] / n0];
    const d = m[3] * r0[0] + m[4] * r0[1] + m[5] * r0[2];
    let r1 = [m[3] - d * r0[0], m[4] - d * r0[1], m[5] - d * r0[2]];
    const n1 = Math.hypot(...r1);
    r1 = r1.map((v) => v / n1);
    const r2 = [r0[1] * r1[2] - r0[2] * r1[1], r0[2] * r1[0] - r0[0] * r1[2], r0[0] * r1[1] - r0[1] * r1[0]];
    return [...r0, ...r1, ...r2];
  }

  const apply = (m, p) => [m[0] * p[0] + m[1] * p[1] + m[2] * p[2],
    m[3] * p[0] + m[4] * p[1] + m[5] * p[2], m[6] * p[0] + m[7] * p[1] + m[8] * p[2]];

  /** Push apart nodes closer than their share of the surface (or than their sizes). */
  function relax(points, sizes) {
    const n = points.length;
    if (n < 2) return;
    const gap = 0.55 * Math.sqrt((4 * Math.PI) / n);
    const maxSize = Math.max(...sizes);
    const cell = Math.max(gap, 2 * maxSize * SIZE_ANGLE);
    const disp = new Float64Array(3 * n);
    for (let round = 0; round < 40; round++) {
      const grid = new Map();
      const keys = new Array(n);
      for (let i = 0; i < n; i++) {
        const p = points[i];
        const k = [Math.floor(p[0] / cell), Math.floor(p[1] / cell), Math.floor(p[2] / cell)];
        keys[i] = k;
        const key = k.join(',');
        if (!grid.has(key)) grid.set(key, []);
        grid.get(key).push(i);
      }
      disp.fill(0);
      let close = 0;
      for (let i = 0; i < n; i++) {
        const p = points[i], k = keys[i];
        for (let dx = -1; dx <= 1; dx++) for (let dy = -1; dy <= 1; dy++) for (let dz = -1; dz <= 1; dz++) {
          const bucket = grid.get(`${k[0] + dx},${k[1] + dy},${k[2] + dz}`);
          if (!bucket) continue;
          for (const j of bucket) {
            if (j <= i) continue;
            const q = points[j];
            let vx = p[0] - q[0], vy = p[1] - q[1], vz = p[2] - q[2];
            let d = Math.hypot(vx, vy, vz);
            const need = Math.max(gap, (sizes[i] + sizes[j]) * SIZE_ANGLE);
            if (d >= need) continue;
            close++;
            if (d < 1e-9) {  // the same spot: part them in a fixed direction
              vx = Math.sin(i * 12.9898); vy = Math.cos(i * 78.233); vz = Math.sin(j * 37.719); d = Math.hypot(vx, vy, vz);
            }
            const f = (need - d) / d / 2;
            disp[3 * i] += vx * f; disp[3 * i + 1] += vy * f; disp[3 * i + 2] += vz * f;
            disp[3 * j] -= vx * f; disp[3 * j + 1] -= vy * f; disp[3 * j + 2] -= vz * f;
          }
        }
      }
      if (!close) break;
      for (let i = 0; i < n; i++) {
        const p = points[i];
        p[0] += disp[3 * i]; p[1] += disp[3 * i + 1]; p[2] += disp[3 * i + 2];
        const len = Math.hypot(p[0], p[1], p[2]);
        p[0] /= len; p[1] /= len; p[2] /= len;
      }
    }
  }

  /**
   * host: graph(), visible(), edges(), base() — the node set spread over the
   * sphere —, layoutVersion(), node(id) / edge(id) — display data as the 2D
   * reducers give it —, hover(id | null), click(id | null), dblclick(id),
   * spinChanged(playing).
   */
  window.createSphereView = (canvas, host) => {
    const ctx = canvas.getContext('2d');
    let width = 0, height = 0, dpr = 1;
    let rot = [1, 0, 0, 0, 1, 0, 0, 0, 1];
    let zoom = 1;
    const off = { x: 0, y: 0 };
    let shown = false;
    let inViewport = true;
    let spinning = false, lastSpinFrame = null;

    // placement
    let pos = new Map();          // node → unit vector, for the spread set
    let place = null;             // 2D attributes → unit vector, for nodes outside it
    let spreadOf = { base: null, version: -1 };

    // display, rebuilt on refresh()
    let nodes = [];               // { id, color, size, label, forceLabel, highlighted, z }
    let index = new Map();        // node → position in `nodes`
    let edges = [];               // { s, t, color, size, label, active }
    // projection, rebuilt every frame
    let X = new Float64Array(0), Y = X, Z = X, VX = X, VY = X, Rn = X;
    const widths = new Map();     // font + label → measured width

    let raf = 0;
    let motion = null;            // (now) → keep going?
    let hovered = null;
    let lastClick = { id: null, t: 0 };

    /* ── placement ── */

    function spread() {
      const g = host.graph();
      const base = [...host.base()].filter((id) => g.hasNode(id));
      let cx = 0, cy = 0;
      for (const id of base) { const a = g.getNodeAttributes(id); cx += a.x; cy += a.y; }
      cx /= base.length || 1; cy /= base.length || 1;
      const dist = (a) => Math.hypot(a.x - cx, a.y - cy);
      const radii = base.map((id) => dist(g.getNodeAttributes(id))).sort((a, b) => a - b);
      const n = radii.length;
      const onSphere = (a, u) => {
        const ct = 1 - 2 * u, st = Math.sqrt(Math.max(0, 1 - ct * ct));
        const phi = Math.atan2(a.y - cy, a.x - cx);
        return [st * Math.cos(phi), st * Math.sin(phi), ct];
      };
      // A node outside the set lies where its distance ranks among the set's.
      place = (a) => {
        const r = dist(a);
        let lo = 0, hi = n;
        while (lo < hi) { const mid = (lo + hi) >> 1; if (radii[mid] < r) lo = mid + 1; else hi = mid; }
        return onSphere(a, n ? clamp((lo + 0.5) / n, 0, 1) : 0);
      };
      const order = base.map((id) => [id, dist(g.getNodeAttributes(id))]).sort((a, b) => a[1] - b[1]);
      const points = order.map(([id], i) => onSphere(g.getNodeAttributes(id), (i + 0.5) / n));
      relax(points, order.map(([id]) => g.getNodeAttribute(id, 'size') || 3));
      pos = new Map(order.map(([id], i) => [id, points[i]]));
    }

    function posOf(id) {
      let p = pos.get(id);
      if (!p) {
        const g = host.graph();
        if (!g.hasNode(id) || !place) return null;
        p = place(g.getNodeAttributes(id));
        pos.set(id, p);
      }
      return p;
    }

    function sameSet(a, b) {
      if (a === b) return true;
      if (!a || !b || a.size !== b.size) return false;
      for (const x of a) if (!b.has(x)) return false;
      return true;
    }

    /* ── display ── */

    // Choose an initial camera angle that separates the cited nodes. Never move
    // the nodes or change the camera again while the user rotates this layout.
    function frameReferences() {
      const refs=nodes.filter(n=>n.reference).map(n=>posOf(n.id));
      if (!refs.length) return;
      let best=-Infinity;
      for(let i=0;i<48;i++) {
        const camera=multiply(rotation(1,0,0,(Math.floor(i/8)-2.5)*.5),rotation(0,1,0,i*Math.PI/4));
        const points=[];
        let score=0;
        for(const ref of refs) {
          const [x,y,z]=apply(camera,ref), f=D/(D-z);
          for(const [px,py] of points) {
            const distance=Math.hypot(x*f-px,y*f-py);
            score-=Math.max(0,.35-distance)**2*100;
          }
          score+=z*.08;
          points.push([x*f,y*f]);
        }
        if(score>best) {best=score;rot=camera;}
      }
      zoom=1;off.x=off.y=0;
    }
    function refresh() {
      if (!shown) return;
      const base = host.base(), version = host.layoutVersion();
      const changed = version !== spreadOf.version || !sameSet(base, spreadOf.base);
      if (changed) {
        spread();
        spreadOf = { base, version };
      }
      const g = host.graph();
      nodes = [];
      index = new Map();
      for (const id of host.visible()) {
        const d = host.node(id);
        if (d.hidden) continue;
        index.set(id, nodes.length);
        nodes.push({ id, color: d.color, size: d.size, label: d.label || '', forceLabel: !!d.forceLabel,
          highlighted: !!d.highlighted, reference:d.reference, z: d.zIndex || 0 });
      }
      edges = [];
      for (const e of host.edges()) {
        const d = host.edge(e);
        if (d.hidden) continue;
        const [s, t] = g.extremities(e);
        const si = index.get(s), ti = index.get(t);
        if (si === undefined || ti === undefined || si === ti) continue;
        edges.push({ id:e, s: si, t: ti, color: d.color, size: d.size || 0.6, label: d.label || '', active: (d.zIndex || 0) > 0 });
      }
      if (changed) frameReferences();
      if (hovered !== null && !index.has(hovered)) hovered = null;
      requestDraw();
    }

    function resize() {
      dpr = window.devicePixelRatio || 1;
      width = canvas.clientWidth;
      height = canvas.clientHeight;
      canvas.width = Math.round(width * dpr);
      canvas.height = Math.round(height * dpr);
      if (!width || !height) stopMotion();
      requestDraw();
    }

    const radius = () => 0.42 * Math.min(width, height) * zoom;

    function project() {
      const n = nodes.length;
      if (X.length < n) {
        [X, Y, Z, VX, VY, Rn] = Array.from({ length: 6 }, () => new Float64Array(n));
      }
      const R = radius(), cx = width / 2 + off.x, cy = height / 2 + off.y;
      const grow = Math.sqrt(zoom) * NODE_SCALE;
      for (let i = 0; i < n; i++) {
        const v = apply(rot, posOf(nodes[i].id));
        const f = D / (D - v[2]);
        X[i] = cx + v[0] * R * f;
        Y[i] = cy - v[1] * R * f;
        [VX[i], VY[i], Z[i]] = v;
        Rn[i] = Math.max(1.2, nodes[i].size * grow * f);
      }
    }

    function circle(x, y, r) {
      ctx.moveTo(x + r, y);
      ctx.arc(x, y, r, 0, 2 * Math.PI);
    }

    function draw() {
      if (!shown || !width || !height) return;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, width, height);
      project();
      const n = nodes.length;
      const front = [], back = [];
      for (let i = 0; i < n; i++) (Z[i] > HORIZON ? front : back).push(i);
      const byDepth = (a, b) => (nodes[a].z - nodes[b].z) || (Z[a] - Z[b]);

      const R = radius(), cx = width / 2 + off.x, cy = height / 2 + off.y;
      const rim = R * Math.sqrt(1 - HORIZON * HORIZON) * D / (D - HORIZON);
      const lx = cx - 0.38 * rim, ly = cy - 0.42 * rim;  // where the light falls
      const disk = (fill) => { ctx.beginPath(); ctx.arc(cx, cy, rim, 0, 2 * Math.PI); ctx.fillStyle = fill; ctx.fill(); };

      // the body of the sphere, lit from the upper left
      const body = ctx.createRadialGradient(lx, ly, 0, lx, ly, 1.45 * rim);
      body.addColorStop(0, '#ffffff');
      body.addColorStop(0.45, '#f2f5f9');
      body.addColorStop(0.8, '#e2e8f0');
      body.addColorStop(1, '#d3dbe5');
      disk(body);

      // far side, seen through the sphere
      back.sort(byDepth);
      for (const i of back) {
        ctx.globalAlpha = FAR_SIDE * fade(Z[i]);
        ctx.beginPath(); circle(X[i], Y[i], Rn[i] * 0.85);
        ctx.fillStyle = nodes[i].color; ctx.fill();
      }
      ctx.globalAlpha = 1;

      // chords through the inside, each cut into pieces as deep as they run
      const plain = new Map(), lit = new Map();
      const active = [];
      for (const e of edges) {
        const a = e.s, b = e.t;
        if (e.active) active.push(e);
        const batches = e.active ? lit : plain;
        const lineWidth = e.active ? Math.max(1, Math.round(e.size * 1.4) / 2) : Math.max(0.5, Math.round(e.size) / 2);
        const pieces = clamp(Math.ceil(Math.abs(Z[a] - Z[b]) / 0.3), 1, 6);
        let px = X[a], py = Y[a];
        for (let k = 1; k <= pieces; k++) {
          let qx = X[b], qy = Y[b];
          if (k < pieces) {
            const t = k / pieces, z = Z[a] + (Z[b] - Z[a]) * t, f = D / (D - z);
            qx = cx + (VX[a] + (VX[b] - VX[a]) * t) * R * f;
            qy = cy - (VY[a] + (VY[b] - VY[a]) * t) * R * f;
          }
          const depth = fade(Z[a] + (Z[b] - Z[a]) * ((k - 0.5) / pieces));
          const level = Math.round((e.active ? 0.2 + 0.75 * depth : EDGE_ALPHA * depth) * LEVELS);
          if (level) {
            const key = `${e.color}|${lineWidth}|${level}`;
            let list = batches.get(key);
            if (!list) batches.set(key, list = []);
            list.push(px, py, qx, qy);
          }
          px = qx; py = qy;
        }
      }
      for (const batches of [plain, lit]) {
        for (const [key, list] of batches) {
          const [color, lineWidth, level] = key.split('|');
          ctx.globalAlpha = Number(level) / LEVELS;
          ctx.strokeStyle = color; ctx.lineWidth = Number(lineWidth);
          ctx.beginPath();
          for (let j = 0; j < list.length; j += 4) { ctx.moveTo(list[j], list[j + 1]); ctx.lineTo(list[j + 2], list[j + 3]); }
          ctx.stroke();
        }
      }
      ctx.globalAlpha = 1;

      // the near surface: a soft highlight where the light falls, shade towards the rim
      const gloss = ctx.createRadialGradient(lx, ly, 0, lx, ly, 0.8 * rim);
      gloss.addColorStop(0, 'rgba(255, 255, 255, 0.42)');
      gloss.addColorStop(1, 'rgba(255, 255, 255, 0)');
      disk(gloss);
      const limb = ctx.createRadialGradient(cx, cy, 0.72 * rim, cx, cy, rim);
      limb.addColorStop(0, 'rgba(71, 85, 105, 0)');
      limb.addColorStop(1, 'rgba(71, 85, 105, 0.13)');
      disk(limb);
      ctx.beginPath(); ctx.arc(cx, cy, rim, 0, 2 * Math.PI);
      ctx.strokeStyle = 'rgba(148, 163, 184, 0.6)'; ctx.lineWidth = 1; ctx.stroke();

      // near side
      front.sort(byDepth);
      ctx.strokeStyle = '#ffffff'; ctx.lineWidth = 0.8;
      for (const i of front) {
        ctx.globalAlpha = fade(Z[i]);
        ctx.beginPath(); circle(X[i], Y[i], Rn[i]);
        ctx.fillStyle = nodes[i].color; ctx.fill();
        if (Rn[i] > 2.5) ctx.stroke();
      }
      ctx.globalAlpha = 1;
      for (const i of front) {
        if (!nodes[i].highlighted && nodes[i].id !== hovered) continue;
        ctx.beginPath(); circle(X[i], Y[i], Rn[i] + 2.5);
        ctx.strokeStyle = '#0f172a'; ctx.lineWidth = 2; ctx.stroke();
      }
      drawLabels(front, active);
      // A cited node remains visible and selectable on either hemisphere.
      for (let i=0; i<n; i++) {
        const node=nodes[i];
        if (node.reference) window.KGPreviews.marker(ctx,X[i],Y[i],Rn[i],node.reference,node.color);
      }
    }

    function textWidth(s) {
      const key = `${ctx.font}\n${s}`;
      let w = widths.get(key);
      if (w === undefined) { w = ctx.measureText(s).width; widths.set(key, w); }
      return w;
    }

    function halo(text, x, y) {
      ctx.strokeText(text, x, y);
      ctx.fillText(text, x, y);
    }

    // Node labels first (the hovered and selected one always), then the predicates
    // of the edges around the node in focus; a label that would overlap one
    // already drawn is left out.
    function drawLabels(front, active) {
      ctx.lineJoin = 'round';
      ctx.strokeStyle = 'rgba(255, 255, 255, 0.9)'; ctx.lineWidth = 3;
      ctx.font = `500 12px ${FONT}`;
      const want = front.filter((i) => nodes[i].label
        && (nodes[i].forceLabel || nodes[i].highlighted || nodes[i].id === hovered || Rn[i] >= LABEL_MIN));
      const rank = (i) => (nodes[i].highlighted || nodes[i].id === hovered ? 2 : nodes[i].forceLabel ? 1 : 0);
      want.sort((a, b) => (rank(b) - rank(a)) || (Rn[b] - Rn[a]));
      const placed = [];
      const free = (box) => placed.every((b) => box[0] > b[0] + b[2] || box[0] + box[2] < b[0]
        || box[1] > b[1] + b[3] || box[1] + box[3] < b[1]);
      ctx.fillStyle = '#0f172a';
      for (const i of want) {
        if (placed.length >= MAX_LABELS) break;
        const text = nodes[i].label;
        const box = [X[i] + Rn[i] + 3, Y[i] - 8, textWidth(text), 16];
        if (!free(box) && rank(i) < 2) continue;
        placed.push(box);
        ctx.globalAlpha = rank(i) === 2 ? 1 : fade(Z[i]);
        halo(text, box[0], Y[i] + 4);
      }
      ctx.font = `11px ${FONT}`;
      ctx.fillStyle = '#475569';
      let edgeLabels = 0;
      for (const e of active) {
        if (!e.label || edgeLabels >= MAX_EDGE_LABELS) continue;
        const w = textWidth(e.label);
        const box = [(X[e.s] + X[e.t]) / 2 - w / 2, (Y[e.s] + Y[e.t]) / 2 - 7, w, 14];
        if (!free(box)) continue;
        placed.push(box);
        edgeLabels++;
        ctx.globalAlpha = Math.max(0.45, fade((Z[e.s] + Z[e.t]) / 2));
        halo(e.label, box[0], box[1] + 11);
      }
      ctx.globalAlpha = 1;
    }

    function requestDraw() {
      if (shown && inViewport && !document.hidden && width && height && !raf) raf = requestAnimationFrame(frame);
    }

    function frame(now) {
      raf = 0;
      if (!shown || !inViewport || document.hidden) { stopMotion(); return; }
      if (motion && !motion(now)) motion = null;
      if (spinning && !motion && !drag) {
        if (lastSpinFrame !== null) turn(rotation(0, 1, 0, Math.min(now - lastSpinFrame, 100) * SPIN_SPEED));
        lastSpinFrame = now;
      } else lastSpinFrame = null;
      draw();
      if (motion || spinning) requestDraw();
    }

    /* ── movement ── */

    function setSpinning(playing) {
      playing = !!playing && shown && inViewport && !document.hidden && width > 0 && height > 0;
      if (spinning === playing) return;
      spinning = playing;
      lastSpinFrame = null;
      if (playing) { motion = null; setHover(null); requestDraw(); }
      host.spinChanged?.(playing);
    }

    function stopMotion() {
      setSpinning(false);
      motion = null;
      if (raf) cancelAnimationFrame(raf);
      raf = 0;
    }

    function turn(m) { rot = orthonormalize(multiply(m, rot)); }

    // Dragging by the sphere's on-screen radius turns it by about a radian.
    function rotateBy(dx, dy) {
      const k = 1 / (radius() * D / (D - 1));
      const a = Math.hypot(dx, dy) * k;
      if (a > 0) turn(rotation(dy / Math.hypot(dx, dy), dx / Math.hypot(dx, dy), 0, a));
    }

    function animate(ms, step) {
      const t0 = performance.now();
      let prev = 0;
      motion = (now) => {
        const p = clamp((now - t0) / ms, 0, 1), e = ease(p);
        step(e, e - prev);
        prev = e;
        return p < 1;
      };
      requestDraw();
    }

    /** Turn `id` (if given) to the front, centre it, and zoom to `to` (if given). */
    function moveTo(id, to) {
      setSpinning(false);
      let axis = null, angle = 0;
      const p = id ? posOf(id) : null;
      if (p) {
        const v = apply(rot, p);
        angle = Math.acos(clamp(v[2], -1, 1));
        const s = Math.hypot(v[0], v[1]);
        axis = s > 1e-9 ? [v[1] / s, -v[0] / s] : [0, 1];
      }
      const z0 = zoom, z1 = to ?? zoom, o0 = { ...off };
      const keepOffset = !p && to === undefined;
      animate(450, (e, de) => {
        if (axis && angle > 1e-9) turn(rotation(axis[0], axis[1], 0, angle * de));
        zoom = z0 * (z1 / z0) ** e;
        if (!keepOffset) { off.x = o0.x * (1 - e); off.y = o0.y * (1 - e); }
      });
    }

    function zoomAt(x, y, factor) {
      const k = clamp(zoom * factor, ...ZOOM) / zoom;
      const cx = width / 2, cy = height / 2;
      off.x = (x - cx) - (x - cx - off.x) * k;
      off.y = (y - cy) - (y - cy - off.y) * k;
      zoom *= k;
      requestDraw();
    }

    /* ── pointer ── */

    function pick(x, y) {
      let best = null, bestD = Infinity, bestZ = -Infinity;
      for (let i = 0; i < nodes.length; i++) {
        if (Z[i] <= HORIZON && !nodes[i].reference) continue;
        const d = Math.hypot(X[i] - x, Y[i] - y);
        if (nodes[i].reference && d <= Math.max(7,Rn[i]+2)) return nodes[i].id;
        if (d > Rn[i] + 4) continue;
        if (d < bestD - 1 || (d <= bestD + 1 && Z[i] > bestZ)) { best = nodes[i].id; bestD = d; bestZ = Z[i]; }
      }
      return best;
    }

    // Projected chords are straight lines. Only check them on a node miss
    // at pointer-up; avoid an extra scan through every edge on mousemove.
    function pickEdge(x, y) {
      let best = null, distance = 2.5;
      for (const e of edges) {
        const a=e.s, b=e.t, dx=X[b]-X[a], dy=Y[b]-Y[a];
        const t=((x-X[a])*dx+(y-Y[a])*dy)/(dx*dx+dy*dy);
        if (!(t>0 && t<1)) continue;
        const depth=fade(Z[a]+(Z[b]-Z[a])*t);
        if (!e.active && Math.round(EDGE_ALPHA*depth*LEVELS)===0) continue;
        const d=Math.hypot(x-X[a]-t*dx,y-Y[a]-t*dy) - (e.active ? 1 : 0);
        if (d < distance) { best=e.id; distance=d; }
      }
      return best;
    }

    function setHover(id) {
      if (id === hovered) return;
      hovered = id;
      canvas.style.cursor = id ? 'pointer' : 'grab';
      host.hover(id);
    }

    let drag = null;
    canvas.addEventListener('pointerdown', (ev) => {
      setSpinning(false);
      motion = null;
      canvas.setPointerCapture(ev.pointerId);
      drag = { x: ev.offsetX, y: ev.offsetY, x0: ev.offsetX, y0: ev.offsetY, moved: false,
        pan: ev.button !== 0 || ev.shiftKey, t: performance.now(), vx: 0, vy: 0 };
    });
    canvas.addEventListener('pointermove', (ev) => {
      if (!drag) { setHover(pick(ev.offsetX, ev.offsetY)); return; }
      const dx = ev.offsetX - drag.x, dy = ev.offsetY - drag.y;
      if (!drag.moved && Math.hypot(ev.offsetX - drag.x0, ev.offsetY - drag.y0) < 4) return;
      if (!drag.moved) { drag.moved = true; canvas.style.cursor = 'grabbing'; setHover(null); }
      const now = performance.now(), dt = Math.max(1, now - drag.t);
      if (drag.pan) { off.x += dx; off.y += dy; } else rotateBy(dx, dy);
      drag.vx = dx / dt; drag.vy = dy / dt;
      drag.x = ev.offsetX; drag.y = ev.offsetY; drag.t = now;
      requestDraw();
    });
    canvas.addEventListener('pointerup', (ev) => {
      if (!drag) return;
      const d = drag;
      drag = null;
      canvas.style.cursor = 'grab';
      if (!d.moved) {
        const id = pick(ev.offsetX, ev.offsetY);
        lastClick = { id, t: performance.now() };
        const edge = !id && host.clickEdge ? pickEdge(ev.offsetX,ev.offsetY) : null;
        if (edge !== null) host.clickEdge(edge);
        else host.click(id);
        return;
      }
      // a flick keeps the sphere turning for a moment
      if (!d.pan && performance.now() - d.t < 60 && Math.hypot(d.vx, d.vy) > 0.15) {
        let { vx, vy } = d, last = performance.now();
        motion = (now) => {
          const dt = now - last;
          last = now;
          rotateBy(vx * dt, vy * dt);
          const decay = Math.exp(-dt / 300);
          vx *= decay; vy *= decay;
          return Math.hypot(vx, vy) > 0.01;
        };
        requestDraw();
      }
    });
    canvas.addEventListener('pointercancel', () => { drag = null; });
    canvas.addEventListener('pointerleave', () => { if (!drag) setHover(null); });
    canvas.addEventListener('dblclick', (ev) => {
      // the first click may have started turning the node away from the pointer
      const id = performance.now() - lastClick.t < 600 && lastClick.id ? lastClick.id : pick(ev.offsetX, ev.offsetY);
      if (id) host.dblclick(id);
    });
    canvas.addEventListener('wheel', (ev) => {
      ev.preventDefault();
      setSpinning(false);
      motion = null;
      zoomAt(ev.offsetX, ev.offsetY, Math.exp(-ev.deltaY * (ev.ctrlKey ? 0.01 : 0.0015)));
    }, { passive: false });
    canvas.addEventListener('contextmenu', (ev) => ev.preventDefault());
    new ResizeObserver(() => { if (shown) resize(); }).observe(canvas);
    new IntersectionObserver(([entry]) => {
      inViewport = entry.isIntersecting;
      if (!inViewport) stopMotion();
      else requestDraw();
    }).observe(canvas);
    document.addEventListener('visibilitychange', () => {
      if (document.hidden) stopMotion();
      else requestDraw();
    });

    return {
      show() {
        shown = true;
        canvas.hidden = false;
        canvas.style.cursor = 'grab';
        resize();
        refresh();
      },
      hide() {
        shown = false;
        stopMotion();
        canvas.hidden = true;
        if (hovered) { hovered = null; host.hover(null); }
      },
      refresh,
      toggleSpin() { setSpinning(!spinning); },
      /** Bring a node to the front, in the middle of the view. */
      center(id) { if (shown) moveTo(id); },
      /** Back to the whole sphere: zoom and pan undone, `id` (if given) turned to the front. */
      reset(id) { if (shown) moveTo(id, 1); },
      zoomBy(factor) {
        if (!shown) return;
        setSpinning(false);
        const z0 = zoom, o0 = { ...off }, z1 = clamp(zoom * factor, ...ZOOM);
        animate(250, (e) => {
          zoom = z0 * (z1 / z0) ** e;
          off.x = o0.x * (zoom / z0); off.y = o0.y * (zoom / z0);
        });
      },
    };
  };
})();
