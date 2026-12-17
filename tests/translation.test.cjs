'use strict'
const {test}=require('node:test')
const assert=require('node:assert/strict')
const {japaneseLines,createTranslation}=require('../web/translation')
const {translationService}=require('../desktop/translation.cjs')
const word=(text,start,end,lang='ja')=>({text,start,end,lang})
const mixed={
 words:[word('君と',0,.4),word('歩きたい',.4,1.4),word('sing',1.4,2,'en'),
        word('春',2,2.3),word('向前',2.3,3,'zh'),word('明日',3,4),word('晴れる',5,6)],
 groups:[[0,1],[1,2],[3,4],[5,6],[6,7]]
}
const tick=()=>new Promise(resolve=>setImmediate(resolve))
function harness(request){
 const button={setAttribute(k,v){this[k]=v}}
 const row={hidden:true,style:{},toggleAttribute(){}}
 const storage={getItem(){return null},setItem(k,v){this.saved=v}}
 const controller=createTranslation(button,row,storage,request,()=>0,assert.fail)
 return {button,row,storage,...controller}
}
test('Japanese lines preserve word times and stop at other languages and rests',()=>{
 const original=structuredClone(mixed)
 assert.deepEqual(japaneseLines(mixed,'zh+ja+en'),[
  {start:0,end:1.4,text:'君と歩きたい'},{start:2,end:2.3,text:'春'},
  {start:3,end:4,text:'明日'},{start:5,end:6,text:'晴れる'}])
 assert.deepEqual(mixed,original)
 assert.deepEqual(japaneseLines({words:[{text:'空',start:0,end:1}]},'ja'),[{text:'空',start:0,end:1}])
})
test('default off, phrase cache, seek and independent toggle',async()=>{
 const calls=[]
 const ui=harness(async(action,data)=>{
  calls.push(action)
  if(action==='translation-batch')return data.lines.map(s=>'译'+s)
  return true
 })
 ui.load(mixed)
 assert.deepEqual(calls,[])
 assert(ui.row.hidden&&!ui.button.hidden)
 ui.button.onclick()
 await tick()
 assert.equal(ui.row.textContent,'译君と歩きたい')
 assert.equal(ui.storage.saved,'on')
 ui.show(1.6);assert.equal(ui.row.textContent,'')
 ui.show(3.1);assert.equal(ui.row.textContent,'译明日')
 ui.show(4.8);assert.equal(ui.row.textContent,'')
 ui.button.onclick();assert(ui.row.hidden)
 ui.button.onclick();assert.equal(ui.row.textContent,'译君と歩きたい')
 assert.equal(calls.filter(x=>x==='translation-batch').length,1)
 ui.load({words:[word('大家好',0,1,'zh')]},'zh')
 assert(ui.row.hidden&&ui.button.hidden)
})
test('a late result cannot replace another recording',async()=>{
 let finish
 const ui=harness(async(action,data)=>{
  if(action==='translation-prepare')return true
  if(data.lines[0]==='君と歩きたい')return new Promise(r=>finish=r)
  return ['再见']
 })
 ui.load(mixed);ui.button.onclick();await tick()
 ui.load({words:[word('さよなら',0,1)]});await tick()
 finish(['旧译文']);await tick()
 assert.equal(ui.row.textContent,'再见')
})
test('declining an optional model starts neither inference nor a download',async()=>{
 const service=translationService(()=>({models:[__dirname]}),assert.fail,assert.fail,async mb=>{
  assert.equal(mb,84)
  return false
 })
 const ui=harness(service.call)
 ui.load(mixed);ui.button.onclick()
 await tick()
 assert.equal(ui.storage.saved,'off')
 assert(ui.row.hidden)
})
