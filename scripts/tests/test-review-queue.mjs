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

function scored(id, start, end, score) {
  const event = candidate(id,8,start*1000,end*1000)
  const meta = JSON.parse(event.contactMetadataJson)
  Object.assign(meta.reviewWindow, { startPts:start*90000, endPts:end*90000, timeBase:'1/90000' })
  meta.candidate = { candidateScore:score }
  return { ...event, contactMetadataJson:JSON.stringify(meta) }
}

test('Quick review fits whole windows in five minutes, preserving A links and chronological playback', () => {
  const input = [scored(1,200,400,0.1), scored(2,150,230,0.8), scored(3,400,501,0.7),
    scored(4,0,100,0.6), scored(5,200,400,0.9), scored(6,501,510,0.5)]
  const original = reviewQueue(input,'A')
  const rows = reviewQueue(input,'QUICK')
  assert.deepEqual(rows.map(row=>row.event.id),[4,5])
  assert.deepEqual(rows[1].linked.map(event=>event.id),[1,5])
  assert.deepEqual(rows.map(row=>row.window.endMs-row.window.startMs),[100000,200000])
  assert.deepEqual(reviewQueue(input,'A'),original)
})

test('Only scored A windows inside the requested search range spend the preview budget', () => {
  const input = [scored(1,0,300,0.95), { ...scored(2,310,315,1), externalId:'MANUAL-2' },
    candidate(3,8,320000,325000), scored(4,330,335,0.3)]
  assert.deepEqual(reviewQueue(input,'QUICK',[310000,340000]).map(row=>row.event.id),[4])
  assert.equal(reviewQueue(input,'A',[310000,340000]).length,3)
})
