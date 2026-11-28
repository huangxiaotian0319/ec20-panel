export interface SeriesPoint { t: number; registered?: boolean; [key: string]: number | boolean | null | undefined }
export interface ChartShape {
  lines: string[]            // one SVG path per unbroken run of samples
  area: string[]             // the same runs closed down to the baseline
  gaps: { x: number; width: number }[]   // time without registration or without a reading
  min: number | null; max: number | null; avg: number | null; last: number | null
  lo: number; hi: number     // value range of the vertical axis
  x: (t: number) => number; y: (v: number) => number
}

// Geometry for a line chart with gaps. Pure so it can be tested without a DOM.
export function chartShape(points: SeriesPoint[], key: string, since: number, until: number, width: number, height: number, bucket = 60): ChartShape {
  const values = points.map(p => (p.registered === false ? null : (p[key] as number | null | undefined) ?? null))
  const present = values.filter((v): v is number => v != null)
  const min = present.length ? Math.min(...present) : null
  const max = present.length ? Math.max(...present) : null
  const pad = min != null && max != null ? Math.max(2, Math.round((max - min) * 0.15)) : 1
  const lo = min != null ? min - pad : 0
  const hi = max != null ? max + pad : 1
  const span = Math.max(1, until - since)
  const x = (t: number) => Math.round(((t - since) / span) * width * 100) / 100
  const y = (v: number) => Math.round((height - ((v - lo) / (hi - lo)) * height) * 100) / 100
  const lines: string[] = []
  const area: string[] = []
  const gaps: { x: number; width: number }[] = []
  let run: [number, number][] = []
  const flush = () => {
    if (run.length) {
      const d = run.map(([px, py], i) => (i ? 'L' : 'M') + px + ' ' + py).join(' ')
      lines.push(run.length === 1 ? d + ' l0.01 0' : d)
      area.push(d + ` L${run[run.length - 1][0]} ${height} L${run[0][0]} ${height} Z`)
    }
    run = []
  }
  points.forEach((p, i) => {
    const v = values[i]
    // a hole in the timeline (missing buckets) also breaks the line
    if (i && p.t - points[i - 1].t > bucket * 1.5) flush()
    if (v == null) {
      flush()
      const gx = x(p.t)
      const last = gaps[gaps.length - 1]
      const w = Math.max(1, x(p.t + bucket) - gx)
      if (last && Math.abs(last.x + last.width - gx) < 0.5) last.width += w
      else gaps.push({ x: gx, width: w })
    } else run.push([x(p.t), y(v)])
  })
  flush()
  const avg = present.length ? Math.round(present.reduce((a, b) => a + b, 0) / present.length) : null
  return { lines, area, gaps, min, max, avg, last: present.length ? present[present.length - 1] : null, lo, hi, x, y }
}
