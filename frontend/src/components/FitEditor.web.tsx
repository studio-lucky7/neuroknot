import { useCallback, useEffect, useRef, useState, type CSSProperties, type KeyboardEvent, type PointerEvent } from 'react';
import { ArrowDown, ArrowLeft, ArrowRight, ArrowUp, Check, Download, Maximize2, Minus, Move, Plus, Redo2, RotateCcw, Save, Undo2, Upload, ZoomIn, ZoomOut } from 'lucide-react-native';
import { NutAvatar } from '@/components/NutAvatar';
import { wardrobeAssets } from '@/lib/wardrobe-assets';
import savedFrames from '@/lib/wardrobe-frames.json';
import { framesEqual, moveFrame, parseFrames, REFERENCE_SIZE, resizeFrame, scaleFrame, type ArtworkBounds, type WardrobeFrame, type WardrobeFrames } from '@/lib/fit-editor';

type Item = { id: string; name: string; category: string };
type Snapshot = { frames: WardrobeFrames; items: Item[]; version: string; token: string };
type Draft = { frames: WardrobeFrames; baseVersion: string; updatedAt: number };
type Gesture = { id: string; mode: 'move' | 'resize'; x: number; y: number; before: WardrobeFrames; bounds: ArtworkBounds; size: number };
// An alternate local port lets integration checks use disposable layout files.
const requestedPort = typeof window === 'undefined' ? 8788 : Number(new URLSearchParams(window.location.search).get('savePort') || 8788);
const savePort = Number.isInteger(requestedPort) && requestedPort >= 1024 && requestedPort <= 65535 ? requestedPort : 8788;
const BRIDGE = `http://127.0.0.1:${savePort}`;
const DRAFT_KEY = 'neuroknot-fit-draft-v1' + (savePort === 8788 ? '' : `:${savePort}`);
const IDS = Object.keys(wardrobeAssets);
const CATEGORIES: Record<string, string> = { wig: '가발', glasses: '안경', scarf: '목도리', top: '상의' };
const alphaBounds = new Map<string, ArtworkBounds>();

async function readBounds(id: string): Promise<ArtworkBounds> {
  const cached = alphaBounds.get(id);
  if (cached) return cached;
  // Metro returns { uri, width, height } virtual image modules on web.
  const source = wardrobeAssets[id] as unknown as { uri?: string };
  if (!source?.uri) throw Error('아이템 이미지를 확인하지 못했어요.');
  const image = new window.Image();
  image.src = source.uri;
  await image.decode();
  const canvas = document.createElement('canvas');
  canvas.width = image.naturalWidth; canvas.height = image.naturalHeight;
  const context = canvas.getContext('2d', { willReadFrequently: true });
  if (!context) throw Error('아이템 윤곽을 확인하지 못했어요.');
  context.drawImage(image, 0, 0);
  const { data } = context.getImageData(0, 0, canvas.width, canvas.height);
  let left = canvas.width, top = canvas.height, right = -1, bottom = -1;
  for (let y = 0; y < canvas.height; y++) for (let x = 0; x < canvas.width; x++) {
    if (data[(y * canvas.width + x) * 4 + 3] > 32) { left = Math.min(left, x); right = Math.max(right, x); top = Math.min(top, y); bottom = Math.max(bottom, y); }
  }
  const bounds = right < left ? { left: 0, top: 0, width: 1, height: 1 } : { left: left / canvas.width, top: top / canvas.height, width: (right - left + 1) / canvas.width, height: (bottom - top + 1) / canvas.height };
  alphaBounds.set(id, bounds);
  return bounds;
}

async function bridgeRequest(body?: unknown, token?: string): Promise<Snapshot> {
  const response = await fetch(BRIDGE + '/frames', {
    method: body ? 'POST' : 'GET', signal: AbortSignal.timeout(7000),
    headers: body ? { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` } : {},
    ...(body ? { body: JSON.stringify(body) } : {}),
  });
  const data = await response.json();
  if (!response.ok) throw Object.assign(new Error(data.message || '연결을 확인해 주세요.'), { status: response.status });
  data.frames = parseFrames(data.frames, IDS);
  return data;
}

export default function FitEditor() {
  const [frames, setFrames] = useState<WardrobeFrames>(savedFrames);
  const framesRef = useRef<WardrobeFrames>(savedFrames);
  const [canonical, setCanonical] = useState<WardrobeFrames>(savedFrames);
  const [items, setItems] = useState<Item[]>(IDS.map(id => ({ id, name: id, category: id.split('-')[0] })));
  const [active, setActive] = useState('wig-1');
  const [category, setCategory] = useState('wig');
  const [outfit, setOutfit] = useState<Record<string, string>>({ wig: 'wig-1' });
  const [connection, setConnection] = useState<{ version: string; token: string } | null>(null);
  const [conflict, setConflict] = useState(false);
  const [ready, setReady] = useState(false);
  const [saving, setSaving] = useState(false);
  const [connecting, setConnecting] = useState(false);
  const [notice, setNotice] = useState('아이템을 고르고 위치와 크기를 맞춰보세요.');
  const [error, setError] = useState('');
  const [bounds, setBounds] = useState<ArtworkBounds | null>(null);
  const [undo, setUndo] = useState<WardrobeFrames[]>([]);
  const [redo, setRedo] = useState<WardrobeFrames[]>([]);
  const [zoom, setZoom] = useState(1);
  const [step, setStep] = useState(1);
  const [baseFaint, setBaseFaint] = useState(false);
  const [grid, setGrid] = useState(false);
  const [outline, setOutline] = useState(true);
  const [viewportWidth, setViewportWidth] = useState(400);
  const viewport = useRef<HTMLDivElement>(null);
  const stage = useRef<HTMLDivElement>(null);
  const fileInput = useRef<HTMLInputElement>(null);
  const gesture = useRef<Gesture | null>(null);
  const savingRef = useRef(false);
  const connectingRef = useRef(false);
  const storageWarning = useRef(false);
  const dirty = !framesEqual(frames, canonical);
  const stageSize = Math.max(220, viewportWidth) * zoom;
  const activeItem = items.find(item => item.id === active) ?? items[0];
  const activeFrame = frames[active] ?? frames[activeItem.id];
  const activeVisible = outfit[activeItem.category] === active;
  const activeDirty = !framesEqual({ [active]: frames[active] }, { [active]: canonical[active] });

  function replace(next: WardrobeFrames) { framesRef.current = next; setFrames(next); }
  function commit(next: WardrobeFrames) {
    if (savingRef.current || connectingRef.current || framesEqual(framesRef.current, next)) return;
    const before = framesRef.current;
    setUndo(history => [...history.slice(-99), before]); setRedo([]); replace(next);
  }
  function changeFrame(next: WardrobeFrame) { commit({ ...framesRef.current, [active]: next }); }
  function useCapePlacement() {
    if (activeItem.category !== 'top' || active === 'top-9' || !activeVisible || savingRef.current || connectingRef.current) return;
    changeFrame({ ...framesRef.current['top-9'] });
    setNotice('별자리 망토의 현재 위치와 크기를 가져왔어요. 미세 조절한 뒤 앱에 적용해 주세요.');
  }
  function undoEdit() {
    if (savingRef.current || !undo.length) return;
    const before = framesRef.current;
    setRedo(history => [...history, before]); replace(undo[undo.length - 1]); setUndo(undo.slice(0, -1));
  }
  function redoEdit() {
    if (savingRef.current || !redo.length) return;
    const before = framesRef.current;
    setUndo(history => [...history, before]); replace(redo[redo.length - 1]); setRedo(redo.slice(0, -1));
  }
  function choose(item: Item) {
    setActive(item.id); setCategory(item.category); setOutfit(previous => ({ ...previous, [item.category]: item.id }));
  }

  const connect = useCallback(async () => {
    connectingRef.current = true; setConnecting(true); setError('');
    try {
      const data = await bridgeRequest();
      setItems(data.items); setCanonical(data.frames); setConflict(false);
      setOutfit(previous => Object.fromEntries(Object.entries(previous).filter(([, id]) => data.items.some(item => item.id === id))));
      let draft: Draft | null = null;
      try { const raw = localStorage.getItem(DRAFT_KEY); if (raw) { draft = JSON.parse(raw); if (draft) draft.frames = parseFrames(draft.frames, IDS); } } catch { setNotice('임시 보관 파일을 읽지 못했어요. 저장된 앱 배치를 불러왔어요.'); }
      if (draft && !framesEqual(draft.frames, data.frames)) {
        replace(draft.frames);
        setConnection({ token: data.token, version: draft.baseVersion || data.version });
        setConflict(!!draft.baseVersion && draft.baseVersion !== data.version);
        setNotice('이전에 조절하던 배치를 이어서 불러왔어요.');
      } else {
        replace(data.frames); setConnection({ token: data.token, version: data.version });
        try { localStorage.removeItem(DRAFT_KEY); } catch { /* Editing still works without browser storage. */ }
        setNotice('저장된 앱 배치를 불러왔어요.');
      }
      setUndo([]); setRedo([]);
    } catch (e) {
      setConnection(null); setError(e instanceof Error && 'status' in e ? e.message : '저장 연결이 꺼져 있어요. 아래 실행 방법으로 연결해 주세요.');
      try { const raw = localStorage.getItem(DRAFT_KEY); if (raw) replace(parseFrames(JSON.parse(raw).frames, IDS)); } catch { /* Keep the bundled placements. */ }
    } finally { connectingRef.current = false; setConnecting(false); setReady(true); }
  }, []);

  useEffect(() => { void connect(); }, [connect]);
  useEffect(() => {
    if (!items.some(item => item.id === active)) {
      const replacement = items.find(item => item.category === category) ?? items[0];
      if (replacement) choose(replacement);
    }
  }, [items, active, category]);
  useEffect(() => {
    let cancelled = false; setBounds(null);
    if (!wardrobeAssets[active]) return;
    readBounds(active).then(value => { if (!cancelled) setBounds(value); }).catch(() => { if (!cancelled) setError('아이템 윤곽을 불러오지 못했어요. 화면을 새로 열어 주세요.'); });
    return () => { cancelled = true; };
  }, [active]);
  useEffect(() => {
    const element = viewport.current;
    if (!element) return;
    const measure = () => setViewportWidth(Math.max(220, Math.min(element.clientWidth - 2, Math.floor(window.innerHeight * 0.6), 600)));
    const observer = new ResizeObserver(measure);
    observer.observe(element); window.addEventListener('resize', measure);
    return () => { observer.disconnect(); window.removeEventListener('resize', measure); };
  }, []);
  useEffect(() => {
    if (!ready) return;
    try {
      if (dirty) localStorage.setItem(DRAFT_KEY, JSON.stringify({ frames, baseVersion: connection?.version ?? '', updatedAt: Date.now() }));
      else localStorage.removeItem(DRAFT_KEY);
    } catch { if (!storageWarning.current) { storageWarning.current = true; setError('브라우저에 임시 보관하지 못했어요. 닫기 전에 적용하거나 배치 파일로 내보내 주세요.'); } }
  }, [frames, ready, dirty, connection?.version]);
  useEffect(() => {
    if (!dirty) return;
    const warn = (event: BeforeUnloadEvent) => { if (!savingRef.current) { event.preventDefault(); event.returnValue = ''; } };
    window.addEventListener('beforeunload', warn); return () => window.removeEventListener('beforeunload', warn);
  }, [dirty]);

  function startGesture(event: PointerEvent<HTMLElement>, mode: Gesture['mode']) {
    if (event.button !== 0 || !bounds || !activeVisible || savingRef.current || connectingRef.current) return;
    event.preventDefault(); event.stopPropagation(); event.currentTarget.setPointerCapture(event.pointerId); stage.current?.focus();
    gesture.current = { id: active, mode, x: event.clientX, y: event.clientY, before: framesRef.current, bounds, size: stageSize };
  }
  function drag(event: PointerEvent<HTMLElement>) {
    const g = gesture.current; if (!g) return;
    const dx = (event.clientX - g.x) / g.size, dy = (event.clientY - g.y) / g.size;
    const initial = g.before[g.id];
    const next = g.mode === 'move' ? moveFrame(initial, dx, dy) : resizeFrame(initial, g.bounds, dx, dy);
    replace({ ...g.before, [g.id]: next });
  }
  function finishGesture(event: PointerEvent<HTMLElement>, cancelled = false) {
    const g = gesture.current; if (!g) return;
    if (cancelled) replace(g.before);
    else if (!framesEqual(g.before, framesRef.current)) { setUndo(history => [...history.slice(-99), g.before]); setRedo([]); }
    gesture.current = null;
    if (event.currentTarget.hasPointerCapture(event.pointerId)) event.currentTarget.releasePointerCapture(event.pointerId);
  }
  function keyboard(event: KeyboardEvent<HTMLDivElement>) {
    if (savingRef.current || connectingRef.current || event.target !== stage.current) return;
    const command = event.metaKey || event.ctrlKey;
    if (command && event.key.toLowerCase() === 'z') { event.preventDefault(); event.shiftKey ? redoEdit() : undoEdit(); return; }
    if (!activeVisible) return;
    const delta = (event.shiftKey ? 10 : step) / REFERENCE_SIZE;
    const directions: Record<string, [number, number]> = { ArrowLeft: [-delta, 0], ArrowRight: [delta, 0], ArrowUp: [0, -delta], ArrowDown: [0, delta] };
    if (directions[event.key]) { event.preventDefault(); changeFrame(moveFrame(framesRef.current[active], ...directions[event.key])); }
    else if (bounds && ['+', '=', '-'].includes(event.key)) { event.preventDefault(); changeFrame(scaleFrame(framesRef.current[active], bounds, event.key === '-' ? 1 / 1.02 : 1.02)); }
  }

  async function save() {
    if (!connection || conflict || !dirty || savingRef.current || gesture.current) return;
    savingRef.current = true; setSaving(true); setError('');
    try {
      const data = await bridgeRequest({ frames: framesRef.current, version: connection.version }, connection.token);
      replace(data.frames); setCanonical(data.frames); setConnection({ version: data.version, token: connection.token });
      try { localStorage.removeItem(DRAFT_KEY); } catch { /* The committed frames remain authoritative. */ }
      setNotice('앱에 적용했어요. 옷장과 프로필에도 같은 배치가 사용돼요.');
    } catch (e) {
      if (e instanceof Error && 'status' in e && e.status === 409) setConflict(true);
      setError(e instanceof Error && 'status' in e ? e.message : '적용하지 못했어요. 저장 연결을 확인한 뒤 다시 눌러 주세요.');
    } finally { savingRef.current = false; setSaving(false); }
  }
  async function reloadSaved() {
    if (dirty && !window.confirm('조절 중인 배치를 지우고 앱에 저장된 배치를 불러올까요?')) return;
    try { localStorage.removeItem(DRAFT_KEY); } catch { /* The next connection will surface a storage error. */ }
    await connect();
  }
  function exportFrames() {
    const url = URL.createObjectURL(new Blob([JSON.stringify(framesRef.current, null, 2) + '\n'], { type: 'application/json' }));
    const link = document.createElement('a'); link.href = url; link.download = 'wardrobe-frames.json'; link.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    setNotice('배치 파일을 내보냈어요. 앱에 반영하려면 앱에 적용을 눌러 주세요.');
  }
  async function importFrames(file?: File) {
    if (!file) return;
    try { if (file.size > 65536) throw Error('배치 파일이 너무 커요.'); commit(parseFrames(JSON.parse(await file.text()), IDS)); setNotice('배치 파일을 불러왔어요. 확인한 뒤 앱에 적용해 주세요.'); setError(''); }
    catch (e) { setError(e instanceof Error ? e.message : '배치 파일을 확인해 주세요.'); }
    if (fileInput.current) fileInput.current.value = '';
  }

  const box: CSSProperties | null = bounds ? { left: (activeFrame.left + bounds.left * activeFrame.width) * stageSize, top: (activeFrame.top + bounds.top * activeFrame.width) * stageSize, width: bounds.width * activeFrame.width * stageSize, height: bounds.height * activeFrame.width * stageSize } : null;
  const blocked = saving || connecting;

  return <main className="fit-editor">
    <style>{styles}</style>
    <header className="fit-header">
      <div><a className="fit-back" href="/">← 앱으로</a><h1>뉴로넛 피팅룸</h1><p>내 눈으로 맞추고, 그대로 입혀요.</p></div>
      <div className="fit-save-group"><span className={'fit-status ' + (dirty ? 'is-dirty' : '')}>{dirty ? '조절 중 · 아직 적용 전' : '저장된 배치'}</span><button className="fit-primary" disabled={!dirty || !connection || conflict || blocked} onClick={() => void save()}><Save size={17} color="currentColor" />{saving ? '적용 중…' : '앱에 적용'}</button></div>
    </header>
    <div className="fit-announcement" role={error || conflict ? 'alert' : 'status'}>
      <span>{conflict ? '다른 창에서 저장된 배치가 있어요. 내보내기로 보관하거나 앱 배치를 다시 불러와 주세요.' : error || notice}</span>
      {!connection && <button disabled={connecting} onClick={() => void connect()}>{connecting ? '연결 중…' : '다시 연결'}</button>}
      {conflict && <button onClick={() => void reloadSaved()}>앱 배치 다시 불러오기</button>}
    </div>
    <div className="fit-workspace">
      <section className="fit-preview-panel" aria-label="캐릭터 미리보기">
        <div className="fit-preview-heading"><div><small>{activeVisible ? '지금 맞추는 아이템' : '선택한 아이템 · 입지 않음'}</small><h2>{activeItem.name}</h2></div><div className="fit-history"><button aria-label="되돌리기" title="되돌리기" disabled={!undo.length || blocked} onClick={undoEdit}><Undo2 size={19} color="currentColor" /></button><button aria-label="다시 실행" title="다시 실행" disabled={!redo.length || blocked} onClick={redoEdit}><Redo2 size={19} color="currentColor" /></button></div></div>
        {!activeVisible && <div className="fit-hidden-note">아이템을 벗었어요. 위치를 조절하려면 다시 입혀 주세요.<button disabled={blocked} onClick={() => choose(activeItem)}>다시 입고 조절</button></div>}
        <div className="fit-canvas-viewport" ref={viewport}>
          <div ref={stage} className={'fit-stage ' + (grid ? 'has-grid' : '')} role="group" aria-label="캐릭터 배치 편집 영역" tabIndex={0} onKeyDown={keyboard} style={{ width: stageSize, height: stageSize }}>
            <NutAvatar equipped={outfit} size={stageSize} framesOverride={frames} baseOpacity={baseFaint ? 0.35 : 1} />
            {activeVisible && <div className="fit-drag-surface" onPointerDown={e => startGesture(e, 'move')} onPointerMove={drag} onPointerUp={e => finishGesture(e)} onPointerCancel={e => finishGesture(e, true)} onLostPointerCapture={e => finishGesture(e)} />}
            {box && outline && activeVisible && <div className="fit-selection" style={box}><span className="fit-selection-label">{activeItem.name}</span><button className="fit-resize-handle" aria-label="선택 아이템 크기 조절" title="끌어서 크기 조절 · 원본 비율 유지" onPointerDown={e => startGesture(e, 'resize')} onPointerMove={drag} onPointerUp={e => finishGesture(e)} onPointerCancel={e => finishGesture(e, true)} onLostPointerCapture={e => finishGesture(e)}><Maximize2 size={14} color="white" /></button></div>}
          </div>
        </div>
        <div className="fit-preview-toolbar"><div><button aria-label="미리보기 축소" disabled={zoom <= 1} onClick={() => setZoom(z => Math.max(1, z - 0.25))}><ZoomOut size={18} color="currentColor" /></button><output aria-label="미리보기 확대율">{Math.round(zoom * 100)}%</output><button aria-label="미리보기 확대" disabled={zoom >= 2} onClick={() => setZoom(z => Math.min(2, z + 0.25))}><ZoomIn size={18} color="currentColor" /></button></div><label><input type="checkbox" checked={outline} onChange={e => setOutline(e.target.checked)} />선택 테두리</label><label><input type="checkbox" checked={grid} onChange={e => setGrid(e.target.checked)} />격자</label><label><input type="checkbox" checked={baseFaint} onChange={e => setBaseFaint(e.target.checked)} />캐릭터 연하게</label></div>
        <p className="fit-instruction"><Move size={15} color="currentColor" />화면에서 끌어 이동 · 오른쪽 아래 손잡이로 크기 조절</p>
        <p className="fit-keyboard-hint">화면을 누른 뒤 방향키로 미세 조절할 수 있어요. Shift+방향키는 10px씩 이동해요.</p>
        <div className="fit-outfit" aria-label="함께 입어보기">{Object.entries(CATEGORIES).map(([slot, label]) => <label key={slot}><span>{label}</span><select aria-label={label + ' 함께 입기'} value={outfit[slot] ?? ''} disabled={blocked} onChange={e => { const id = e.target.value; if (id) choose(items.find(item => item.id === id)!); else setOutfit(previous => { const next = { ...previous }; delete next[slot]; return next; }); }}><option value="">입지 않기</option>{items.filter(item => item.category === slot).map(item => <option key={item.id} value={item.id}>{item.name}</option>)}</select></label>)}</div>
        <p className="fit-layer-note">상의 → 목도리 → 안경 → 머리 순으로 겹쳐져요. 각 부위는 입지 않기를 선택해 따로 벗길 수 있어요.</p>
      </section>
      <aside className="fit-controls">
        <section className="fit-card"><div className="fit-card-heading"><h2>아이템 고르기</h2><small>총 {items.length}개</small></div><div className="fit-tabs" role="tablist" aria-label="아이템 종류">{Object.entries(CATEGORIES).map(([id, name]) => <button key={id} role="tab" aria-selected={category === id} disabled={blocked} onClick={() => { setCategory(id); const first = items.find(item => item.category === id); if (first && activeItem.category !== id) choose(items.find(item => item.id === outfit[id]) ?? first); }}>{name}</button>)}</div>
          <div className="fit-item-list">{items.filter(item => item.category === category).map(item => <button key={item.id} className={active === item.id ? 'selected' : ''} aria-pressed={active === item.id} disabled={blocked} onClick={() => choose(item)}><span>{item.name}</span>{active === item.id && <Check size={15} color="currentColor" />}{!framesEqual({ [item.id]: frames[item.id] }, { [item.id]: canonical[item.id] }) && <span className="fit-item-dot" aria-label="적용 전 변경 있음" />}</button>)}</div>
        </section>
        <section className="fit-card"><div className="fit-card-heading"><h2>위치와 크기</h2><button className="fit-text-button" disabled={blocked || !activeVisible || !activeDirty} onClick={() => changeFrame(canonical[active])}><RotateCcw size={13} color="currentColor" />선택 초기화</button></div>
          <div className="fit-move-control"><div className="fit-direction-pad"><button aria-label="위로 이동" disabled={blocked || !activeVisible} onClick={() => changeFrame(moveFrame(activeFrame, 0, -step / REFERENCE_SIZE))}><ArrowUp size={19} color="currentColor" /></button><div><button aria-label="왼쪽으로 이동" disabled={blocked || !activeVisible} onClick={() => changeFrame(moveFrame(activeFrame, -step / REFERENCE_SIZE, 0))}><ArrowLeft size={19} color="currentColor" /></button><span><Move size={17} color="currentColor" /></span><button aria-label="오른쪽으로 이동" disabled={blocked || !activeVisible} onClick={() => changeFrame(moveFrame(activeFrame, step / REFERENCE_SIZE, 0))}><ArrowRight size={19} color="currentColor" /></button></div><button aria-label="아래로 이동" disabled={blocked || !activeVisible} onClick={() => changeFrame(moveFrame(activeFrame, 0, step / REFERENCE_SIZE))}><ArrowDown size={19} color="currentColor" /></button></div><label className="fit-step-label">한 번에 이동<select aria-label="미세 이동 간격" value={step} onChange={e => setStep(Number(e.target.value))}>{[1, 5, 10].map(v => <option key={v} value={v}>{v}px</option>)}</select><small>1024px 기준</small></label></div>
          <div className="fit-scale-control"><span>아이템 크기</span><div><button aria-label="아이템 작게" disabled={blocked || !activeVisible || !bounds || activeFrame.width <= 0.1} onClick={() => bounds && changeFrame(scaleFrame(activeFrame, bounds, 1 / 1.02))}><Minus size={17} color="currentColor" /></button><output aria-label="아이템 크기">{(activeFrame.width * 100).toFixed(1)}%</output><button aria-label="아이템 크게" disabled={blocked || !activeVisible || !bounds || activeFrame.width >= 3} onClick={() => bounds && changeFrame(scaleFrame(activeFrame, bounds, 1.02))}><Plus size={17} color="currentColor" /></button></div></div>
          {activeItem.category === 'top' && <div className="fit-cape-template"><p className="fit-hint">상의는 별자리 망토와 같은 목선과 몸통 틀을 사용해요. 망토를 먼저 맞췄다면 그 배치에서 시작할 수 있어요.</p><button disabled={blocked || !activeVisible || active === 'top-9'} onClick={useCapePlacement}>별자리 망토 배치 가져오기</button></div>}
          <p className="fit-hint">그림이 찌그러지지 않도록 가로·세로 비율을 함께 유지해요. 초기화는 이 아이템을 마지막 저장 위치로 돌려요.</p>
        </section>
        <details className="fit-card fit-files"><summary>배치 파일과 복원</summary><p className="fit-hint">적용 전 배치를 따로 보관하거나, 이전에 내보낸 파일을 불러올 수 있어요.</p><div><button onClick={exportFrames}><Download size={15} color="currentColor" />내보내기</button><button disabled={blocked} onClick={() => fileInput.current?.click()}><Upload size={15} color="currentColor" />불러오기</button></div><button className="fit-text-button" disabled={blocked} onClick={() => void reloadSaved()}>앱에 저장된 전체 배치 다시 불러오기</button><input ref={fileInput} hidden type="file" accept="application/json,.json" onChange={e => void importFrames(e.target.files?.[0])} /></details>
        {!connection && <section className="fit-card fit-connection-help"><h2>저장 연결하기</h2><p>프로젝트의 frontend 폴더에서 실행한 뒤 ‘다시 연결’을 눌러 주세요.</p><code>npm run fit</code><p>이 화면은 컴퓨터의 localhost 주소에서 사용해 주세요.</p></section>}
      </aside>
    </div>
  </main>;
}

const styles = `
.fit-editor{font-family:system-ui,-apple-system,sans-serif;background:#fff9f0;color:#3d2b1f;min-height:100vh;padding:24px;box-sizing:border-box;font-size:14px;line-height:1.5}
.fit-editor *{box-sizing:border-box}.fit-editor button,.fit-editor select{font:inherit;color:inherit}.fit-editor button{display:inline-flex;align-items:center;justify-content:center;gap:7px;border:1px solid #eadfce;background:white;cursor:pointer;border-radius:12px;min-height:38px;padding:8px 12px;font-weight:650;touch-action:manipulation}.fit-editor button:hover:not(:disabled){background:#fff0d3;border-color:#cf9b4d}.fit-editor button:disabled{opacity:.4;cursor:default}.fit-editor button:focus-visible,.fit-editor select:focus-visible{outline:3px solid #d18e34;outline-offset:3px}.fit-editor h1,.fit-editor h2,.fit-editor p{margin:0}.fit-editor h1{font-size:26px;letter-spacing:-1px;margin-top:4px}.fit-editor h2{font-size:17px}.fit-editor small,.fit-editor p{color:#8c7b6e}.fit-header,.fit-announcement,.fit-workspace{max-width:1180px;margin:0 auto}.fit-header{display:flex;align-items:center;justify-content:space-between;gap:16px;margin-bottom:18px}.fit-back{color:#8c7b6e;text-decoration:none;font-size:12px}.fit-save-group{display:flex;gap:12px;align-items:center}.fit-editor .fit-primary{background:#a66a1f;border-color:#a66a1f;color:white;min-height:46px;padding:10px 22px}.fit-editor .fit-primary:hover:not(:disabled){background:#885019}.fit-status{font-size:12px;color:#7b806a;white-space:nowrap}.fit-status.is-dirty{color:#aa6c21}.fit-announcement{display:flex;align-items:center;justify-content:space-between;gap:12px;background:#f4ecdf;border-radius:14px;padding:12px 16px;min-height:46px;margin-bottom:20px;font-size:13px}.fit-announcement[role=alert]{background:#fbebe2;color:#9a402f}.fit-announcement button{flex-shrink:0}.fit-workspace{display:grid;grid-template-columns:minmax(0,1fr) 330px;gap:22px;align-items:start}.fit-preview-panel{min-width:0;background:#fffdf8;border:1px solid #eadfce;border-radius:24px;padding:20px;position:sticky;top:18px}.fit-preview-heading{display:flex;justify-content:space-between;align-items:center;gap:12px;margin-bottom:16px}.fit-preview-heading h2{font-size:20px;margin-top:3px}.fit-hidden-note{display:flex;align-items:center;justify-content:space-between;gap:8px;padding:10px 12px;margin-bottom:12px;border-radius:12px;background:#f4ecdf;font-size:12px;color:#8c7b6e}.fit-hidden-note button{flex-shrink:0;font-size:12px}.fit-history{display:flex;gap:6px}.fit-canvas-viewport{width:100%;max-height:64vh;overflow:auto;border:1px solid #eadfce;border-radius:18px;background:#f9efdc;overscroll-behavior:contain}.fit-stage{position:relative;background:#fff7e8;overflow:hidden;margin:auto;outline:none}.fit-stage:focus-visible{box-shadow:inset 0 0 0 3px #b67e3d}.fit-stage.has-grid{background-image:linear-gradient(#ddccb055 1px,transparent 1px),linear-gradient(90deg,#ddccb055 1px,transparent 1px);background-size:24px 24px}.fit-drag-surface{position:absolute;inset:0;touch-action:none;cursor:grab}.fit-drag-surface:active{cursor:grabbing}.fit-selection{position:absolute;border:1.5px solid #b47c35;pointer-events:none}.fit-selection-label{position:absolute;left:0;top:-25px;background:#9a642b;color:white;font-size:11px;white-space:nowrap;border-radius:5px;padding:3px 7px}.fit-editor .fit-resize-handle{pointer-events:auto;position:absolute;bottom:-12px;right:-12px;width:26px;height:26px;min-height:0;padding:0;background:#9a642b;border:2px solid white;border-radius:8px;cursor:nwse-resize;touch-action:none}.fit-editor .fit-resize-handle:hover{background:#885019}.fit-preview-toolbar{display:flex;align-items:center;gap:12px;flex-wrap:wrap;padding:12px 0}.fit-preview-toolbar>div{display:flex;align-items:center;gap:7px;margin-right:auto}.fit-preview-toolbar button{min-height:32px;padding:6px}.fit-preview-toolbar output{font-size:12px;min-width:36px;text-align:center}.fit-preview-toolbar label{font-size:11px;display:flex;align-items:center;gap:4px;white-space:nowrap}.fit-editor input[type=checkbox]{accent-color:#a66a1f}.fit-instruction{display:flex;align-items:center;justify-content:center;gap:7px;font-size:12px}.fit-editor .fit-keyboard-hint{text-align:center;font-size:11px;margin-top:5px}.fit-outfit{display:grid;grid-template-columns:1fr 1fr;gap:10px;margin-top:18px}.fit-outfit label{display:flex;align-items:center;gap:8px;font-size:12px}.fit-outfit label>span{min-width:36px;color:#8c7b6e}.fit-editor select{min-width:0;width:100%;background:white;border:1px solid #eadfce;border-radius:10px;padding:9px 6px;font-size:12px}.fit-editor .fit-layer-note{font-size:11px;margin-top:12px}.fit-controls{display:flex;flex-direction:column;gap:16px}.fit-card{padding:18px;border:1px solid #eadfce;border-radius:20px;background:white}.fit-card-heading{display:flex;align-items:center;justify-content:space-between;gap:8px;margin-bottom:14px}.fit-card-heading small{font-size:11px}.fit-tabs{display:flex;gap:5px;margin-bottom:12px}.fit-tabs button{flex:1;font-size:12px;padding:7px;min-height:34px}.fit-tabs button[aria-selected=true]{background:#5b3d2a;border-color:#5b3d2a;color:white}.fit-item-list{display:grid;grid-template-columns:1fr 1fr;gap:7px}.fit-item-list button{justify-content:space-between;text-align:left;font-size:12px;min-height:48px;padding:9px 10px;font-weight:500}.fit-item-list button.selected{background:#fff2d8;border-color:#b67e3d;font-weight:750}.fit-item-dot{width:6px;height:6px;background:#bb7c25;border-radius:50%;flex-shrink:0}.fit-editor .fit-text-button{font-size:11px;border:0;background:transparent;padding:4px 0;min-height:28px;color:#9a642b}.fit-move-control{display:flex;gap:26px;align-items:center;justify-content:center;margin:16px 0}.fit-direction-pad{display:flex;flex-direction:column;align-items:center;gap:4px}.fit-direction-pad>div{display:flex;align-items:center;gap:4px}.fit-direction-pad button,.fit-direction-pad span{width:34px;height:34px;min-height:34px;padding:5px;display:flex;align-items:center;justify-content:center}.fit-direction-pad span{color:#c2b7a8}.fit-step-label{display:flex;flex-direction:column;gap:6px;font-size:12px;color:#8c7b6e}.fit-step-label small{font-size:10px}.fit-scale-control{border-top:1px solid #f0e5d8;padding-top:15px;display:flex;align-items:center;justify-content:space-between;font-size:13px}.fit-scale-control>div{display:flex;align-items:center;gap:4px}.fit-scale-control button{padding:6px;min-height:32px}.fit-scale-control output{min-width:58px;text-align:center;font-variant-numeric:tabular-nums}.fit-editor .fit-hint{font-size:11px;line-height:1.8;margin-top:12px}.fit-files summary{cursor:pointer;font-weight:700;font-size:13px}.fit-files>div{display:flex;gap:8px;margin:12px 0 4px}.fit-files button{font-size:12px}.fit-connection-help p{font-size:12px;margin-top:10px}.fit-connection-help code{display:block;background:#f5eee4;border-radius:8px;padding:9px;margin-top:10px}
@media(max-width:800px){.fit-editor{padding:16px}.fit-workspace{grid-template-columns:1fr}.fit-preview-panel{position:static;padding:14px}.fit-header h1{font-size:23px}.fit-save-group{flex-direction:column;align-items:flex-end;gap:4px}.fit-editor .fit-primary{padding:8px 14px;min-height:42px}.fit-status{font-size:10px}.fit-controls{display:grid;grid-template-columns:1fr 1fr;gap:12px}.fit-card{padding:14px}.fit-files,.fit-connection-help{grid-column:1/-1}.fit-canvas-viewport{max-height:58vh}.fit-outfit{gap:8px}.fit-move-control{gap:14px}.fit-keyboard-hint{display:none}}
@media(max-width:500px){.fit-controls{grid-template-columns:1fr}.fit-announcement{font-size:12px;padding:10px 12px}.fit-editor .fit-instruction{font-size:11px}.fit-preview-toolbar{gap:8px}.fit-outfit label{gap:4px}.fit-outfit label>span{min-width:30px}.fit-editor .fit-card h2{font-size:16px}}
`;
