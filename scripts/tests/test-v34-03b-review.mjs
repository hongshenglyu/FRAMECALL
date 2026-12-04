import assert from 'node:assert/strict';
import test from 'node:test';
import { classify, rectFromDrag } from '../match-annotation/review-query.mjs';

const near = [.5, .7], far = [.1, .2];
const region = { confirmed:true, near:[.25,.25,.75,.75], startPts:20, endPts:80 };
const entry = (...episodes) => ({ startPts:10, endPts:90, episodes:episodes.map(samples=>({samples})) });

test('双方须在同一真实支持帧命中，跨帧或子事件不拼接', () => {
  assert.deepEqual(rectFromDrag([.75,.75],[.25,.25]),region.near);
  assert.equal(classify(entry([[30,1,[near,near]]]),20,80,region),'NEAR_PLAY');
  assert.equal(classify(entry([[30,1,[near,far]]],[[40,2,[far,near]]]),20,80,region),'BOUNDARY_OR_MIXED');
  assert.equal(classify(entry([[30,1,[near,near]],[40,2,[far,far]]]),20,80,region),'BOUNDARY_OR_MIXED');
});

test('窗口重叠仅作上下文，区间外的 ROI 或不可信脚点保留待核', () => {
  const candidate=entry([[30,1,[near,near]]]);
  assert.equal(classify(candidate,30,35,region),'NEAR_PLAY');
  assert.equal(classify(candidate,20,30,region),'CONTEXT_ONLY');
  assert.equal(classify(candidate,0,10,region),null);
  assert.equal(classify(candidate,15,35,region),'UNKNOWN');
  assert.equal(classify(candidate,20,80,null),'UNKNOWN');
  assert.equal(classify(entry([[30,1,[near,[.5,1.1]]]]),20,80,region),'UNKNOWN');
  assert.equal(classify(candidate,20,80,{...region,outside:[.4,.4,.8,.8]}),'BOUNDARY_OR_MIXED');
});
