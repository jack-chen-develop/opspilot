import {test} from 'node:test'
import assert from 'node:assert/strict'
import {estimate} from './src/estimate.ts'

test('cache, local baseline and missing rates',()=>{
  const row={kind:'economy',model:'b',baseline:'a',prompt:1000000,cached:500000,completion:100000,calls:1,missing:0}
  const data=estimate([row,{...row,model:'unknown'},{...row,kind:'local',calls:2,prompt:0,cached:0,completion:0}],{
    inspection:0.5, rates:{a:{input:10,output:20,cached:2},b:{input:4,output:10,cached:null}}
  })
  assert.equal(data.spend,5)
  assert.equal(data.delta,4)
  assert.equal(data.unknown,1)
  assert.equal(data.local,2)
})
