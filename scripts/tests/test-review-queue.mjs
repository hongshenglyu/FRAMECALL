import test from 'node:test'
import assert from 'node:assert/strict'
import { reviewQueue, continuousWindow } from '../../frontend/src/reviewQueue.js'

function candidate(id, attemptId, startPts, endPts, options = {}) {
  const externalId = `CONTACT-${id}`
  const {segmentId = 0, processes = []} = options
  return {id, attemptId, externalId, contactMetadataJson: JSON.stringify({
    reviewWindow: {startPts, endPts, startMs:startPts, endMs:endPts, segmentId, timeBase:'1/1000'},
    v1Processes: processes.map(p => ({ id:p, window:[startPts,endPts], candidateIds:[externalId] }))
  })}
}

test('Shared V1 playback preserves each process and original episode link scope', () => {
  const input = [candidate(1,8,100,600,{processes:[1,2]}), candidate(2,7,100,600,{processes:[1]})]
  const rows = reviewQueue(input,'V1')
  assert.equal(rows.length,2)
  assert.deepEqual(rows[0].processes.map(p=>p.id),[1,2])
  assert.deepEqual(rows[0].linked.map(x=>x.externalId),['CONTACT-1'])
  assert.equal(reviewQueue(input,'A').length,2)
})

test('Continuous playback expands only overlapping source windows within one attempt and segment', () => {
  const rows = reviewQueue([candidate(1,8,100,500),candidate(2,8,450,700),candidate(3,8,650,900,{segmentId:1}),
    candidate(4,7,680,990),candidate(5,8,700,1000)],'A')
  const merged = continuousWindow(rows,rows[0])
  assert.deepEqual([merged.startPts,merged.endPts],[100,700])
  assert.deepEqual(reviewQueue([candidate(1,8,100,500),candidate(2,8,650,700)],'A',[600,750])
    .map(r=>r.event.id),[2])
})
