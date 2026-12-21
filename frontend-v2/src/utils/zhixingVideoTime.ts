export interface VideoMarker {
  id: string
  title: string
  span: string
  start: number
  end: number
}

// Match zhixing_video_media.py. MM:SS allows long minute counts, HH:MM:SS does not.
const stamp = /^(?:(\d{2,4}):)?(\d{2,4}):([0-5]\d)(?:\.(\d{1,3}))?$/
const endSlopMs = 100

function milliseconds(text: string): number | undefined {
  const match = stamp.exec(text.trim())
  if (!match) return
  const [, hours, minutes, seconds, fraction = ''] = match
  if (hours && (minutes?.length !== 2 || Number(minutes) >= 60)) return
  return ((Number(hours || 0) * 60 + Number(minutes)) * 60 + Number(seconds)) * 1000
    + Number(fraction.padEnd(3, '0'))
}

/** Return a half-open interval in seconds, allowing source rounding only at the end. */
export function parseVideoSpan(span: string, durationMs: number): {start:number; end:number} | undefined {
  if (typeof span !== 'string' || span.length > 64 || !Number.isSafeInteger(durationMs) || durationMs < 1) return
  const parts = span.split(/[-–—]/)
  if (parts.length !== 2) return
  const start = milliseconds(parts[0]!)
  const end = milliseconds(parts[1]!)
  if (start === undefined || end === undefined || start >= end || start >= durationMs || end > durationMs + endSlopMs) return
  return {start: start / 1000, end: Math.min(end, durationMs) / 1000}
}
