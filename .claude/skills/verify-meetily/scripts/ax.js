// ax.js: walk or act on the Meetily window's accessibility tree (WKWebView content included).
// osascript -l JavaScript ax.js tree
// osascript -l JavaScript ax.js press <AXRole> <text>   (exact match on name, description or title)
// osascript -l JavaScript ax.js set <AXRole> <text> <value>   (set value of a text field)
// Elements print as: role | name | description | value | x,y,w,h
function run(argv) {
  const se = Application('System Events');
  const proc = se.processes.byName('meetily-own');
  if (!proc.exists()) throw new Error('process meetily not running');
  const win = proc.windows[0];
  const mode = argv[0] || 'tree';
  const out = [];
  const str = (f) => { try { const v = f(); return v === null || v === undefined ? '' : String(v); } catch (e) { return ''; } };
  function label(e) { return [str(() => e.name()), str(() => e.description()), str(() => e.title())]; }
  function walk(e, depth, visit) {
    if (depth > 40) return false;
    let kids = [];
    try { kids = e.uiElements(); } catch (err) { return false; }
    for (const k of kids) {
      if (visit(k)) return true;
      if (walk(k, depth + 1, visit)) return true;
    }
    return false;
  }
  if (mode === 'tree') {
    walk(win, 0, (e) => {
      const role = str(() => e.role());
      const [n, d] = label(e);
      const v = str(() => e.value());
      if (n || d || v) {
        let geo = '';
        try { const p = e.position(), s = e.size(); geo = `${p[0]},${p[1]},${s[0]},${s[1]}`; } catch (err) {}
        out.push(`${role} | ${n} | ${d} | ${v.replace(/\n/g, ' ').slice(0, 200)} | ${geo}`);
      }
      return false;
    });
    return out.join('\n');
  }
  const [, role, text, value] = argv;
  proc.frontmost = true;
  let hit = null;
  walk(win, 0, (e) => {
    if (str(() => e.role()) !== role) return false;
    if (label(e).includes(text)) { hit = e; return true; }
    return false;
  });
  if (!hit) throw new Error(`not found: ${role} '${text}'`);
  if (mode === 'press') { hit.actions.byName('AXPress').perform(); return `pressed ${role} '${text}'`; }
  if (mode === 'set') { hit.focused = true; hit.value = value; return `set ${role} '${text}' = '${value}'`; }
  throw new Error('unknown mode ' + mode);
}
