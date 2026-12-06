const fingerprint = row => JSON.stringify(Object.entries(row)
  .filter(([key]) => !["savedAt", "revision", "revisesRow"].includes(key)).sort());

// Legacy revisions without explicit lineage can contain two independent contests.
export function reviewRows(events) {
  const families = new Map(), byRow = new Map(), result = [];
  events.forEach((event, index) => {
    const row = index + 1, signature = fingerprint(event);
    const candidates = families.get(event.id) ?? [];
    const previous = byRow.get(event.revisesRow);
    const existing = previous?.event.id === event.id ? previous :
      candidates.find(x => fingerprint(x.event) === signature);
    if (existing) {
      existing.event = event;
      existing.rows.push(row);
    } else {
      const item = { event, rows: [row] };
      candidates.push(item);
      families.set(event.id, candidates);
      result.push(item);
    }
    byRow.set(row, existing ?? candidates.at(-1));
  });
  return result.map(({event, rows}) => ({
    ...event,
    id: families.get(event.id).length === 1 ? event.id : `${event.id}:row-${rows[0]}`,
    originalId: event.id,
    originalRows: rows,
  }));
}

export function validateAppend(previous, events) {
  if (!Array.isArray(events) || events.length < previous.length ||
      events.slice(0, previous.length).some((e, i) => JSON.stringify(e) !== JSON.stringify(previous[i]))) {
    throw Error("原事件记录须保留，请重新打开比赛");
  }
  const ids = new Set(previous.map(e => e.id));
  events.slice(previous.length).forEach((event, index) => {
    if (event.revisesRow !== undefined) {
      const parent = events[event.revisesRow - 1];
      if (!Number.isInteger(event.revisesRow) || event.revisesRow > previous.length + index ||
          parent?.id !== event.id || event.revision !== parent.revision + 1) {
        throw Error("修订须指向实际原记录");
      }
    } else if (ids.has(event.id)) {
      throw Error("新事件 ID 重复，请重新点击新记录");
    }
    ids.add(event.id);
  });
}
