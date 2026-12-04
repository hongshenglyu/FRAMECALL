import assert from 'node:assert/strict';
import test from 'node:test';
import {splitReasons,union} from '../v34-03b-2a-owner-roi.mjs';

test('split subjects and a pair crossing between frames are distinct observations',()=>{
  const region={near:[0,.6,1,1]}, a=[.5,.8], b=[.5,.4];
  assert.deepEqual(splitReasons([[1,1,[a,b]],[2,2,[a,a]]],region),{split:true,bothMoveAcross:false});
  assert.deepEqual(splitReasons([[1,1,[b,b]],[2,2,[a,a]]],region),{split:false,bothMoveAcross:true});
});

test('overlapping original replay windows are counted once inside the confirmed interval',()=>{
  assert.equal(union([[8,17],[10,20],[21,28]],12,25),12);
});
