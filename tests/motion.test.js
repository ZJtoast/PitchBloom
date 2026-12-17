const assert=require('node:assert/strict')
global.midi=hz=>69+12*Math.log2(hz/440)
const Viewport=require('../web/motion')
const view=new Viewport()
const note=(pitch,start=0)=>({start,end:start+.2,hz:440*2**((pitch-69)/12)})
const sustained=(pitch,start,end)=>({...note(pitch,start),end})
function runLive(seconds,notes,span=4.5){
 const v=new Viewport(),positions=[]
 for(let frame=0;frame<=seconds*60;frame++){
  const t=frame/60,old=v.center
  v.update(t,notes,t,span,1,true)
  assert(Math.abs(v.center-old)<=8/60+1e-7,'live scroll speed')
  positions.push(v.center)
 }
 return positions
}
const flurry=Array.from({length:60},(_,i)=>sustained(i%2?58:62,i/10,i/10+.1))
assert(runLive(6,flurry).every(p=>p===60))
assert(runLive(3,[sustained(60,0,1),sustained(84,1,1.14),sustained(60,1.14,3)]).every(p=>p===60))
const high=runLive(3,[sustained(72,0,3)])
assert(high.at(-1)>70&&high.at(-1)<72)
assert.deepEqual(high,runLive(3,[sustained(72,0,3)],15))
view.manual(55,2)
view.update(5.99,[note(72)],5.99,4.5,1,true)
assert.equal(view.target,55)
view.load([note(55),note(57)])
assert.equal(view.center,56)
view.update(10,[note(56,9),note(64,11.3),note(78,12)],10,4.5,1,false)
assert.equal(view.target,64)
const dense=Array.from({length:18},(_,i)=>note(70,9+i/10))
view.update(12,dense,10,4.5,1,false)
assert(Math.abs(view.duration-.37)<1e-8)
view.reset(65)
view.update(13,dense,10,4.5,.5,false)
assert(view.duration>.37&&view.duration<.82)
view.reset(55)
view.update(14,[note(51,7),note(52,7.6),{...note(66,8),end:10.2},note(68,10.3)],10,4.5,1,false)
assert.equal(view.target,66)
const downward=runLive(3,[sustained(48,0,2.5)])
assert(downward.at(-1)<51)
assert(Math.abs(downward.at(-1)-downward.at(-6))<.02)
console.log('Pitch viewport checks passed')

// A syllable stays on the block with the greatest overlap, including when
// multiple syllables share one block. A gap has no graph label.
const fs=require('node:fs'),vm=require('node:vm')
const script=fs.readFileSync(require.resolve('../web/view.js'),'utf8')
const {bindLyrics,trackLabels}=vm.runInNewContext(script+'\n;({bindLyrics,trackLabels})',{
 NoteViewport:Viewport,document:{querySelectorAll:()=>[]}
})
const bars=[note(60),note(62,.2)]
const syllables=[{start:0,end:.1,text:'你'},{start:.1,end:.22,text:'好'},
 {start:.22,end:.38,text:'呀'},{start:.5,end:.6,text:'空'}]
const anchors=bindLyrics(syllables,bars)
assert.equal(anchors[1],bars[0])
assert.equal(anchors[3],null)
assert.equal(trackLabels.get(bars[0]),'你好')
assert.equal(trackLabels.get(bars[1]),'呀')
bindLyrics([],[])
assert.equal(trackLabels.size,0)

// Do not glue a stranded word to an occupied tail across a rest.
const held=sustained(64,0,1),entry=sustained(62,1.45,1.92)
const line=[{start:0,end:.92,text:'く'},{start:.92,end:1.4,text:'あ'}]
assert.equal(bindLyrics(line,[held,entry],[],[1])[1],null)
assert.equal(trackLabels.get(held),'く')
assert.equal(trackLabels.has(entry),false)
// Genuine short syllables still belong to the sustained note. A phrase
// break on one pitch gets a space, without splitting the pitch block.
assert.equal(bindLyrics(line,[held,entry])[1],held)
line[1].end=1
assert.equal(bindLyrics(line,[held,entry])[1],held)
assert.equal(trackLabels.get(held),'くあ')
line[0].end=.78
bindLyrics(line,[held,entry],[[0,1],[1,2]])
assert.equal(trackLabels.get(held),'く あ')
bindLyrics([{start:0,end:.5,text:'hold'},{start:.5,end:1,text:'on'}],[held])
assert.equal(trackLabels.get(held),'hold on')
// Repaired words on a scoop, sustained note and release keep distinct anchors.
const glide=sustained(58,1.35,1.45),release=sustained(61,1.95,2.45)
const result=bindLyrics([line[0],{start:1.35,end:1.92,text:'あ'},
 {start:1.92,end:2.45,text:'あ'}],[held,glide,entry,release])
assert.equal(result[0],held)
assert.equal(result[1],entry)
assert.equal(result[2],release)
