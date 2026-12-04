const contains = (rect, [x,y]) => rect && x>=rect[0] && y>=rect[1] && x<=rect[2] && y<=rect[3];

export function rectFromDrag(start,end) {
  return [Math.min(start[0],end[0]),Math.min(start[1],end[1]),Math.max(start[0],end[0]),Math.max(start[1],end[1])];
}

export function classify(entry, lo, hi, region) {
  if (entry.startPts>=hi || entry.endPts<=lo) return null;
  const samples=entry.episodes.flatMap(e=>e.samples.filter(([pts])=>pts>=lo && pts<hi));
  if (!samples.length) return "CONTEXT_ONLY";
  if (!region?.confirmed || !region.near || lo<region.startPts || hi>region.endPts) return "UNKNOWN";
  const kinds=new Set(samples.map(([, , points])=>{
    if (points.some(([x,y])=>x<0 || x>1 || y<0 || y>1)) return "UNKNOWN";
    if (points.some(point=>contains(region.outside,point))) return "BOUNDARY_OR_MIXED";
    const count=points.filter(point=>contains(region.near,point)).length;
    return count===2?"NEAR_PLAY":count===0?"OTHER_PLAY":"BOUNDARY_OR_MIXED";
  }));
  if (kinds.has("UNKNOWN")) return "UNKNOWN";
  return kinds.size===1?[...kinds][0]:"BOUNDARY_OR_MIXED";
}
