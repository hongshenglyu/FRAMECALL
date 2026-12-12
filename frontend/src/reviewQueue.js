const metadata = event => JSON.parse(event.contactMetadataJson || '{}')

// Keep whole source windows. The budget measures footage, never time spent reviewing.
function quickRows(rows) {
  const picked = []
  let remaining = 300
  for (const row of rows.sort((a,b) => b.score - a.score ||
    String(a.window.segmentId).localeCompare(String(b.window.segmentId)) ||
    a.window.startPts - b.window.startPts || a.event.externalId.localeCompare(b.event.externalId))) {
    const w = row.window
    const [n,d] = w.timeBase.split('/').map(Number)
    const seconds = (w.endPts - w.startPts) * n / d
    if (!(seconds > 0 && seconds <= remaining)) continue
    if (picked.some(({window: other}) => other.segmentId === w.segmentId &&
      w.startPts < other.endPts && other.startPts < w.endPts)) continue
    picked.push(row)
    remaining -= seconds
    if (remaining < 1) break
  }
  return picked
}

export function reviewQueue(events, mode, range = []) {
  const scope = event => event.attemptId ?? 'legacy'
  const byId = new Map(events.map(event => [`${scope(event)}:${event.externalId}`, event]))
  const rows = new Map()
  const add = (key, event, window, process, linked) => {
    const origin = metadata(event).source?.mediaOriginMs || 0
    const [from, to] = range
    const start = (window?.startMs ?? event.windowStartMs) - origin
    const end = (window?.endMs ?? event.windowEndMs) - origin
    if ((from != null && end < from) || (to != null && start > to)) return
    key = `${scope(event)}:${key}`
    if (!rows.has(key)) rows.set(key, { key, event, window, origin, processes: [], linked: [] })
    const row = rows.get(key)
    if (mode === 'QUICK') {
      const score = metadata(event).candidate.candidateScore
      if (row.score == null || score > row.score) Object.assign(row, { score, event })
    }
    if (process) row.processes.push(process)
    for (const item of linked) if (item && !row.linked.some(other => other.id === item.id)) row.linked.push(item)
  }
  for (const event of events) {
    const meta = metadata(event)
    const w = meta.reviewWindow
    if (mode === 'QUICK' && (!w || event.externalId.startsWith('MANUAL-') ||
      !Number.isFinite(meta.candidate?.candidateScore))) continue
    if (mode === 'V1') {
      for (const process of meta.v1Processes || []) {
        const [lo, hi] = process.window
        const [n, d] = w.timeBase.split('/').map(Number)
        const sameW0 = process.candidateIds.length === 1 && lo === w.startPts && hi === w.endPts
        const key = sameW0 ? `V1:${event.id}:${lo}:${hi}` : `V1:${process.id}`
        add(key, event, { ...w, startPts: lo, endPts: hi, startMs: lo*n/d*1000, endMs: hi*n/d*1000 },
          process, process.candidateIds.map(id => byId.get(`${scope(event)}:${id}`)))
      }
    } else {
      const key = w ? `${mode}:${w.segmentId}:${w.startPts}:${w.endPts}` :
        event.clipPath && !event.externalId.startsWith('MANUAL-') ? event.clipPath : `event:${event.id}`
      add(key, event, w, null, [event])
    }
  }
  const result = mode === 'QUICK' ? quickRows([...rows.values()]) : [...rows.values()]
  return result.sort((a,b) => (a.window?.startMs ?? a.event.timestampMs) - (b.window?.startMs ?? b.event.timestampMs))
}

export function continuousWindow(rows, current) {
  if (!current?.window) return null
  const target = current.window
  const group = []
  for (const {window: w, event} of rows) {
    if (!w || event.attemptId !== current.event.attemptId || w.segmentId !== target.segmentId || w.timeBase !== target.timeBase) continue
    const last = group.at(-1)
    if (last && w.startPts < last.endPts) {
      if (w.endPts > last.endPts) Object.assign(last, { endPts: w.endPts, endMs: w.endMs })
    } else group.push({ ...w })
  }
  return group.find(w => w.startPts <= target.startPts && w.endPts >= target.endPts)
}
