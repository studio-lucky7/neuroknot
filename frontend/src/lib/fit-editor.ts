export type WardrobeFrame = { left: number; top: number; width: number; height: number };
export type WardrobeFrames = Record<string, WardrobeFrame>;
export type ArtworkBounds = { left: number; top: number; width: number; height: number };
export const REFERENCE_SIZE = 1024;
export const MIN_SCALE = 0.1;
export const MAX_SCALE = 3;

const clamp = (value: number, min: number, max: number) => Math.min(max, Math.max(min, value));

export function moveFrame(frame: WardrobeFrame, dx: number, dy: number): WardrobeFrame {
  return { ...frame, left: clamp(frame.left + dx, -2, 2), top: clamp(frame.top + dy, -2, 2) };
}

// Scale about the visible artwork, rather than the transparent PNG's center.
export function scaleFrame(frame: WardrobeFrame, bounds: ArtworkBounds, factor: number): WardrobeFrame {
  const width = clamp(frame.width * factor, MIN_SCALE, MAX_SCALE);
  return {
    left: clamp(frame.left + (frame.width - width) * (bounds.left + bounds.width / 2), -2, 2),
    top: clamp(frame.top + (frame.width - width) * (bounds.top + bounds.height / 2), -2, 2),
    width, height: width,
  };
}

// The bottom-right handle preserves aspect ratio and the visible top-left corner.
export function resizeFrame(frame: WardrobeFrame, bounds: ArtworkBounds, dx: number, dy: number): WardrobeFrame {
  const w = bounds.width * frame.width, h = bounds.height * frame.width;
  const factor = 1 + (dx * w + dy * h) / (w * w + h * h);
  const width = clamp(frame.width * factor, MIN_SCALE, MAX_SCALE);
  return {
    left: clamp(frame.left + (frame.width - width) * bounds.left, -2, 2),
    top: clamp(frame.top + (frame.width - width) * bounds.top, -2, 2),
    width, height: width,
  };
}

export function parseFrames(value: unknown, ids: string[]): WardrobeFrames {
  if (!value || typeof value !== 'object' || Array.isArray(value)) throw new Error('배치 파일 형식을 확인해 주세요.');
  const record = value as Record<string, unknown>;
  // Older drafts/exports include the retired hoodie. Drop only that known item.
  const keys = Object.keys(record).filter(id => id !== 'top-4' || ids.includes(id));
  if (keys.length !== ids.length || ids.some(id => !Object.hasOwn(record, id))) throw new Error(`${ids.length}개 아이템이 모두 있는 배치 파일을 선택해 주세요.`);
  const result: WardrobeFrames = {};
  for (const id of ids) {
    const frame = record[id] as WardrobeFrame | undefined;
    if (!frame || typeof frame !== 'object' || Object.keys(frame).sort().join() !== 'height,left,top,width' ||
      ![frame.left, frame.top, frame.width, frame.height].every(v => typeof v === 'number' && Number.isFinite(v)) ||
      Math.abs(frame.left) > 2 || Math.abs(frame.top) > 2 || frame.width < MIN_SCALE || frame.width > MAX_SCALE || frame.width !== frame.height) {
      throw new Error(`${id}: 위치·크기 또는 원본 비율을 확인해 주세요.`);
    }
    result[id] = { left: frame.left, top: frame.top, width: frame.width, height: frame.height };
  }
  return result;
}

export function framesEqual(a: WardrobeFrames, b: WardrobeFrames) {
  const ids = Object.keys(a);
  return ids.length === Object.keys(b).length && ids.every(id => b[id] &&
    a[id].left === b[id].left && a[id].top === b[id].top && a[id].width === b[id].width && a[id].height === b[id].height);
}
