'use strict'
const $=id=>document.getElementById(id)
const icons={
 restart:'M5 4v16m14-16L8 12l11 8Z',upload:'M12 16V3m-6 6 6-6 6 6M4 15v5h16v-5',
 tune:'M4 7h5m4 0h7M4 17h10m4 0h2M9 4v6m8 4v6',
 library:'M4 4v16m5-16v16m5-15 6 14',close:'M5 5l14 14M5 19 19 5',
 search:'M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0M15 15l6 6',
 play:'M6 4v16l14-8Z',pause:'M8 4v16m8-16v16',
 mic:'M9 6a3 3 0 0 1 6 0v6a3 3 0 1 1-6 0ZM5 11a7 7 0 0 0 14 0m-7 7v4m-4 0h8',
 record:'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0',stop:'M5 5h14v14H5Z',
 back:'M11 4 3 12l8 8m10-16-8 8 8 8',next:'m3 4 8 8-8 8m10-16 8 8-8 8',end:'m4 4 10 8-10 8zM19 4v16',
 text:'M4 7V4h16v3M12 4v16m-4 0h8',refresh:'M20 10a8 8 0 1 0-2 8m2-14v6h-6',
 edit:'m4 16 13-13 4 4-13 13-5 1ZM14 6l4 4',wave:'M2 10v4m4-8v12m4-15v18m4-13v8m4-11v14m4-9v4'
}
function icon(key){
 const svg=document.createElementNS('http://www.w3.org/2000/svg','svg')
 svg.setAttribute('viewBox','0 0 24 24')
 svg.innerHTML='<path d="'+icons[key]+'" fill="inherit" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>'
 svg.setAttribute('fill','none')
 return svg
}
function button(node,key,text=''){
 if(node.dataset.state===key+text)return
 node.dataset.state=key+text
 node.replaceChildren(icon(key),text)
}
document.querySelectorAll('[data-icon]').forEach(el=>button(el,el.dataset.icon,el.textContent))
const names='C C# D D# E F F# G G# A A# B'.split(' ')
function pitchName(hz){
 if(!hz)return '—'
 const n=Math.round(midi(hz))
 return names[(n%12+12)%12]+(Math.floor(n/12)-1)
}
const noteColors=['#e98b88','#f19b68','#edb85c','#efcf5c','#bdd675','#79cd92','#64d6bc','#73ccdc','#78abe5','#949feb','#b89de6','#e8a6cf']
// Match each lyric to its note, with stronger contrast on a light grid.
const noteInk=['#6a0b19','#682504','#643800','#574100','#314900','#074625','#004442','#004357','#073469','#1d206d','#441869','#671345']
const lyricColors=['#c23546','#b3480b','#995c00','#856400','#537700','#14814a','#007767','#007991','#1866b4','#494ac4','#813fb2','#b22e84']
function toneColor(hz,colors=noteColors){return colors[(Math.round(midi(hz))%12+12)%12]}
function clock(t){
 return [Math.floor(t/60),Math.floor(t%60)].map(v=>String(v).padStart(2,'0')).join(':')
}
function upper(items,t,field='start'){
 let lo=0,hi=items.length
 while(lo<hi){const mid=(lo+hi)>>1;if(items[mid][field]<=t) lo=mid+1;else hi=mid}
 return lo
}
// The strip and the graph use the same note for each syllable. A raw pitch
// sample in a gap isn't a rendered note and must not create a floating label.
const trackLabels=new Map()
const lyricOffsets=new Map()
let labelScale=''
function layoutTrack(ctx,dx,dy,size,height){
 const scale=dx+' '+dy+' '+size
 if(labelScale===scale)return
 labelScale=scale
 lyricOffsets.clear()
 const recent=[]
 let widest=0
 for(const label of trackLabels.values())widest=Math.max(widest,ctx.measureText(label).width/2+4)
 // Distances are relative to the music, so scrolling does not reshuffle labels.
 for(const [bar,label] of trackLabels){
  const center=(bar.start+bar.end)*dx/2
  const half=ctx.measureText(label).width/2+4
  const y=-Math.round(midi(bar.hz))*dy
  const left=center-half,right=center+half
  while(recent.length&&recent[0].right<center-widest)recent.shift()
  let offset=height/2+size/2+3
  while(recent.some(other=>left<other.right&&right>other.left&&Math.abs(y-offset-other.y)<size+4)){
   offset=offset>0?-offset:-offset+size+5
  }
  lyricOffsets.set(bar,-offset)
  recent.push({right,left,y:y-offset})
 }
}
function bindLyrics(words,notes,groups=[],restTails=[]){
 trackLabels.clear()
 labelScale=''
 const boundaries=new Set(groups.flatMap(([a,b])=>[a,b]))
 const quiet=new Set(restTails)
 return words.map(({start,end,text},index)=>{
  let best=null,overlap=0,after=null
  for(let i=Math.max(0,upper(notes,start)-1);i<notes.length&&notes[i].start<end;i++){
   const n=notes[i],length=Math.min(n.end,end)-Math.max(n.start,start)
   if(length>overlap){overlap=length;best=n;after=notes[i+1]}
  }
  if(best&&text){
   const prev=trackLabels.get(best)||''
   // A sliver of an occupied tail before a rest is not a new pitch.
   // Keep short pickups and several genuine syllables on one sustained note.
   if(prev&&quiet.has(index)&&overlap<.10&&overlap<.24*Math.min(end-start,best.end-best.start)
      &&end-best.end>=.18&&(!after||after.start-best.end>=.18))return null
   const phraseGap=boundaries.has(index) ? .12 : .18
   const separated=prev&&start-words[index-1].end>=phraseGap
   const space=separated||(/[a-z0-9]$/i.test(prev)&&/^[a-z0-9]/i.test(text))?' ':''
   trackLabels.set(best,prev+space+text)
  }
  return best
 })
}
let scrollLyrics=()=>{},lastStrip=null,lastWidth=0,lastBar=false,lastJaMode=''
function currentJaMode(){
 return $('jaMode')?.querySelector('button[aria-pressed="true"]')?.dataset.ja||'soramimi'
}
function layoutLyrics(track){
 const enabled=pressed('subtitleBar'),stripWidth=$('plot').clientWidth,jaMode=currentJaMode()
 if($('jaMode'))$('jaMode').hidden=!(track?.groups?.length)
 if(lastStrip===track&&lastWidth===stripWidth&&lastBar===enabled&&lastJaMode===jaMode)return
 lastStrip=track;lastWidth=stripWidth;lastBar=enabled;lastJaMode=jaMode
 const {words=[],groups=[],notes=[]}=track||{}
 const anchors=bindLyrics(words,notes,groups,track?.restTails)
 const box=$('lyrics'), strip=document.createElement('div')
 box.hidden=!words.length || !pressed('subtitleBar')
 box.replaceChildren()
 scrollLyrics=()=>{}
 if(box.hidden)return
 box.append(strip)
 box.classList.toggle('compact',!groups.length)
 const width=box.clientWidth, cols=[], blocks=[], path=[]
 let x=0
 function block(start,end,left,w){
  const el=document.createElement('span')
  el.style.left=left+'px';el.style.width=w+'px'
  strip.append(el)
  blocks.push({start,end,el})
  return el
 }
 // Construct one fixed strip, leaving space for silent instrumental breaks.
 for(const [i,word] of words.entries()){
  const {text,start,end}=word, prev=words[i-1]
  if(prev && start-prev.end>3){
   path.push([prev.end+1.4,x+width/2],[start-1.4,x+width/2]); x+=width
  }
  const subText=jaMode==='romaji'?(word.roman||''):(word.soramimi||'')
  const subWide=jaMode==='romaji'?subText.length*11+14:subText.length*22+12
  const wide=Math.max(62,text.length*24+14,subWide)
  const w=Math.max(wide,Math.min(140,Math.round(56*((end-start)/.22)**.63)))
  if(!i)path.push([start-1.4,-width/2])
  path.push([start,x],[end,x+w])
  const el=block(start,end,x,w), top=document.createElement('b')
  if(anchors[i])top.textContent=anchors[i].name||pitchName(anchors[i].hz)
  if(top.textContent){
   el.style.setProperty('--tone',toneColor(anchors[i].hz))
   el.style.setProperty('--note-ink',toneColor(anchors[i].hz,noteInk))
  }
  if(groups.length)top.style.marginBottom='36px'
  el.append(top,text)
  cols.push({x,w})
  x+=w+9
 }
 path.push([words.at(-1).end+1.4,x+width/2])
 for(const [a,b,reading,roman] of groups){
  const l=cols[a].x, r=cols[b-1].x+cols[b-1].w
  const el=block(words[a].start,words[b-1].end,l,r-l)
  const isRomaji=jaMode==='romaji'
  const textLabel=isRomaji?(roman||words.slice(a,b).map(w=>w.roman||'').filter(Boolean).join(' ')||reading):reading
  const charW=isRomaji?11:22
  el.className=isRomaji?'sora romaji':'sora'
  if(r-l+textLabel.length*charW<=width-12)el.textContent=textLabel
  else{
   // Keep one pill but spread the reading under the syllables on narrow screens.
   for(let j=a;j<b;j++){
    const syllable=document.createElement('i')
    syllable.style.left=cols[j].x-l+'px'
    syllable.style.width=cols[j].w+'px'
    syllable.textContent=isRomaji?(words[j].roman||''):(words[j].soramimi||'')
    el.append(syllable)
   }
   if(!el.textContent)el.textContent=textLabel
  }
  // Constrain a long reading to the viewport when singing its outer syllables.
  if(r-l+textLabel.length*charW>width-10)el.style.fontSize=isRomaji?'16px':'19px'
 }
 const position=t=>{
  const i=upper(path,t,0)
  if(!i)return path[0][1]
  if(i>=path.length)return path.at(-1)[1]
  const [s,left]=path[i-1],[e,right]=path[i]
  return left+(right-left)*(t-s)/(e-s)
 }
 let index=-2
 // Hold the current highlight across brief gaps without changing word times.
 const order=[...new Set(blocks.flatMap(b=>[b.start,b.end]))].sort((a,b)=>a-b)
 const split=words.length
 const rows=[blocks.slice(0,split),blocks.slice(split)]
 for(let i=0;i<blocks.length;i++){
  const current=blocks[i],next=i===split-1?null:blocks[i+1]
  if(next&&next.start-current.end<.12)current.end=next.start
 }
 scrollLyrics=t=>{
  let center=0,weight=0
  for(let i=-16;i<=16;i++){
   const w=1+Math.cos(i*Math.PI/17)
   center+=w*position(t+i*.02);weight+=w
  }
  strip.style.transform='translate3d('+Math.round(width/2-center/weight)+'px,0,0)'
  let lo=0,hi=order.length
  while(lo<hi){const mid=(lo+hi)>>1;if(order[mid]<=t)lo=mid+1;else hi=mid}
  if(lo===index)return
  index=lo
  for(const seq of rows){
   const next=upper(seq,t)
   const active=next>0&&t<seq[next-1].end?next-1:-1
   for(let i=0;i<seq.length;i++){
    const el=seq[i].el
    const phase=i===active?'active':i<next?'past':'upcoming'
    const state=phase+(i===next?' next':i===(active<0?next-1:active-1)?' recent':'')
    if(el.dataset.phase===state)continue
    el.className=(el.classList.contains('sora')?(jaMode==='romaji'?'sora romaji ':'sora '):'')+state
    el.dataset.phase=state
   }
  }
 }
}
const viewport=new NoteViewport()
const reduceMotion=typeof matchMedia==='function'?matchMedia('(prefers-reduced-motion: reduce)'):{matches:false}
let palette={},viewTime=0,viewSpan=6
const pitchStep=()=>$('graph').clientWidth<510?20:24
const graphMargin=()=>$('graph').clientWidth<510?40:55
const paintedNotes=[]
function noteAt(x,y){
 if(x<graphMargin()||y>=$('graph').clientHeight-22)return
 for(let i=paintedNotes.length-1;i>=0;i--){
  const {left,right,top,bottom,bar}=paintedNotes[i]
  if(x>=left&&x<=right&&y>=top&&y<=bottom)return bar
 }
}
function colors(){
 const s=getComputedStyle(document.documentElement)
 for(const key of ['bg','border','soft','ink','accent','paper','tint','bar','purple','line','orange'])
   palette[key]=s.getPropertyValue('--'+key)
}
function put(id,value){if($(id).textContent!==value)$(id).textContent=value}
function paint({t,base=0,hz,notes,mic=0,compare=[],live=false,offset=0,standalone=false,micOnly=false,moving=false}){
 const canvas=$('graph'),ctx=canvas.getContext('2d')
 const w=canvas.clientWidth,h=canvas.clientHeight,scale=Math.min(devicePixelRatio,2)
 if(canvas.width!==Math.round(w*scale)||canvas.height!==Math.round(h*scale)){
  canvas.width=Math.round(w*scale);canvas.height=Math.round(h*scale)
 }
 ctx.setTransform(scale,0,0,scale,0,0)
 ctx.clearRect(0,0,w,h)
 const reference=hz[Math.round(t*100)-base]||0,actual=reference
 const comparing=!$('vocal').hidden
 const matched=!!(mic && reference && comparing)
 const tolerance=+$('tolerance').value
 function difference(a,b){
  let value=cents(a,b)
  const oct=$('octave').value
  if(oct==='any')value-=1200*Math.round(value/1200)
  else if(oct==='down'&&Math.abs(value+1200)<Math.abs(value))value+=1200
  return value
 }
 const inTune=matched&&Math.abs(difference(mic,reference))<=tolerance
 put('micPitch',pitchName(mic))
 put('micFreq',mic?'('+mic.toFixed(1)+' Hz)':'')
 put('which',standalone?'当前音高':'歌曲音高')
 put('note',pitchName(actual))
 put('freq',actual?'('+actual.toFixed(1)+' Hz)':'')
 put('match',inTune?'✓ 音高一致':'')
 $('match').classList.toggle('matched',inTune)
 $('vocal').classList.toggle('matched',inTune)
 const span=+$('span').value, margin=graphMargin(), dx=(w-margin)/span
 const start=live?t-span:t-span/2,end=live?t:start+span
 viewTime=t;viewSpan=span
 const visible=notes.slice(Math.max(0,upper(notes,start)-1),upper(notes,end)).filter(n=>n.end>=start)
 const first=Math.max(0,Math.floor(start*100)-offset)
 const lastMic=Math.ceil(t*100)+1-offset
 const micNotes=comparing&&compare.length?notesFrom(compare.slice(first,Math.max(first,lastMic)),first).filter(n=>n.end-n.start>=(live?.055:.05)):[]
 const now=performance.now()/1000
 const pulse=moving&&!reduceMotion.matches?(.5-.5*Math.cos(now*Math.PI*1.12)):0
 if(!micOnly)viewport.update(now,live?visible:notes,t,span,live?1:$('audio').playbackRate,live,(h-22)/pitchStep())
 const centerPitch=viewport.center
 const dy=pitchStep()
 paintedNotes.length=0
 const slider=$('pitchScroll')
 if(Math.abs(+slider.value-centerPitch)>=.125)slider.value=centerPitch
 slider.setAttribute('aria-valuetext',pitchName(440*2**((centerPitch-69)/12)))
 const dark=document.documentElement.classList.contains('dark')
 const x=s=>margin+(s-start)*dx,y=p=>(h-22)/2+(centerPitch-p)*dy
 const head=live?w-1:x(t)
 function rect(color,l,top,width,height){ctx.fillStyle=color;ctx.fillRect(l,top,width,height)}
 function text(str,l,top,color,size=12,align='center'){
  ctx.fillStyle=color;ctx.font='600 '+size+'px "Times New Roman","Microsoft YaHei",sans-serif'
  ctx.textAlign=align;ctx.textBaseline='middle';ctx.fillText(str,l,top)
 }
 ctx.save()
 ctx.beginPath();ctx.rect(0,0,w,h-21);ctx.clip()
 for(let n=Math.max(0,Math.floor(centerPitch-h/(2*dy)));n<=Math.min(127,centerPitch+h/(2*dy));n++){
  const yy=y(n)
  if(yy<-dy||yy>h)continue
  const name=pitchName(440*2**((n-69)/12)),active=reference && Math.round(midi(reference))===n
  if(name.includes('#'))rect(palette.bg,0,yy-dy/2,w,dy)
  if(active)rect(palette.tint,0,yy-dy/2,w,dy)
  rect(palette.border,0,Math.round(yy+dy/2),w,.65)
  if(yy>7 && yy<h-28)text(name,margin/2,yy,(dark?noteColors:noteInk)[n%12],17)
 }
 rect(palette.border,margin-1,0,1,h)
 ctx.beginPath();ctx.rect(margin,0,w-margin,h);ctx.clip()
 const tick=dx<42?3:dx<64?2:1
 for(let s=live?t-tick:Math.floor(end/tick)*tick;s>=start;s-=tick)rect(palette.border,Math.round(x(s)),0,.8,h)
 const blockHeight=Math.max(12,dy*1.32)
 const showLyrics=pressed('trackText')&&trackLabels.size>0
 const lyricSize=Math.round(Math.max(24,Math.min(34,dy*1.4)))
 const lyricFont='700 '+lyricSize+'px "Microsoft YaHei","PingFang SC",sans-serif'
 if(showLyrics){
  ctx.font=lyricFont
  layoutTrack(ctx,dx,dy,lyricSize,blockHeight)
 }
 function labelOffset(bar){
  const delta=lyricOffsets.get(bar)
  const row=blockY(bar)+delta
  return row<lyricSize/2+2||row>h-24-lyricSize/2?-delta:delta
 }
 const noteSize=Math.min(34,Math.max(18,blockHeight*.85))
 const blockWidth=bar=>Math.max(2,x(bar.end)-x(bar.start)-2)
 const blockY=bar=>y(Math.round(midi(bar.hz)))
 function drawBlock(bar,isMic,hit=false){
  const l=x(bar.start),r=x(bar.end),len=blockWidth(bar)
  const cy=blockY(bar)
  const active=bar.start<=t&&t<=bar.end+(live?.065:0)
  const height=isMic?blockHeight-6:blockHeight
  const yy=cy,top=yy-height/2,bottom=yy+height/2
  paintedNotes.push({left:l,right:l+len,top,bottom,bar})
  const bevel=Math.min(5,len/4,height/3)
  ctx.beginPath()
  ctx.moveTo(l,top+bevel);ctx.lineTo(l+bevel,top)
  ctx.lineTo(l+len-bevel,top);ctx.lineTo(l+len,top+bevel)
  ctx.lineTo(l+len,bottom-bevel);ctx.lineTo(l+len-bevel,bottom)
  ctx.lineTo(l+bevel,bottom);ctx.lineTo(l,bottom-bevel);ctx.closePath()
  const deepGreen=dark?'#18995d':'#12824f'
  ctx.fillStyle=isMic?(hit?deepGreen:'#59c8ed'):live&&bar.conf<.28?'#89919e':toneColor(bar.hz)
  ctx.globalAlpha=isMic||live||r<=head?1:(dark?.9:.56)
  if(active&&moving&&!reduceMotion.matches){
   ctx.shadowColor=ctx.fillStyle
   ctx.shadowBlur=(3+5*pulse)*scale
  }
  ctx.fill();ctx.globalAlpha=1;ctx.shadowBlur=0
  if(!isMic&&!live&&l<head&&r>head){
   ctx.save();ctx.clip();rect(ctx.fillStyle,l,top,head-l,height);ctx.restore()
  }
  const cx=l+len/2
  const name=pitchName(bar.hz)
  const ink=isMic?(hit?'#ffffff':'#003651'):toneColor(bar.hz,noteInk)
  const size=Math.min(noteSize,height*.91)
  if(len>=size*(name.length>2?1.8:1.29)+3)
   text(name,cx,cy,ink,size)
  else if(len>=11){
   const below=top<size+3||bottom+size+3<h-22&&showLyrics&&!isMic&&trackLabels.has(bar)&&labelOffset(bar)<0
   text(name,cx,below?bottom+size/2+2:top-size/2-2,dark?ctx.fillStyle:ink,size)
  }
 }
 for(const bar of visible)drawBlock(bar,false)
 let count=0,hits=0
 for(const bar of micNotes){
  const mid=(bar.start+bar.end)/2
  const overlapping=visible.filter(n=>n.start-.08<=mid&&n.end+.08>=mid)
  const hit=overlapping.some(n=>Math.abs(difference(bar.hz,n.hz))<=tolerance)
  if(overlapping.length){count++;if(hit)hits++}
  if(hit){
   for(const n of overlapping){
    if(Math.abs(difference(bar.hz,n.hz))<=tolerance){
     const nl=Math.max(x(n.start),x(bar.start)),nr=Math.min(x(n.end),x(bar.end))
     if(nr>nl){
      const ncy=blockY(n)
      ctx.fillStyle=dark?'#18995d':'#12824f'
      ctx.globalAlpha=0.72
      ctx.fillRect(nl,ncy-blockHeight/2,nr-nl,blockHeight)
      ctx.globalAlpha=1
     }
    }
   }
  }
  drawBlock(bar,true,hit)
 }
 put('ratio',comparing?'一致率 '+(count?Math.round(100*hits/count)+'%':'—'):'')
 if(!live)rect(palette.ink,head-.8,0,1.6,h)
 if(showLyrics){
  const ink=dark?noteColors:lyricColors
  ctx.font=lyricFont
  ctx.textAlign='center';ctx.textBaseline='middle'
  ctx.lineWidth=4;ctx.strokeStyle=palette.paper;ctx.lineJoin='round'
  for(const bar of visible){
   const label=trackLabels.get(bar)
   if(!label)continue
   const len=blockWidth(bar)
   const cx=x(bar.start)+len/2
   const row=blockY(bar)+labelOffset(bar)
   ctx.fillStyle=toneColor(bar.hz,ink)
   const active=bar.start<=t&&t<=bar.end
   if(active&&pulse){
    ctx.shadowColor=toneColor(bar.hz)
    ctx.shadowBlur=6*scale*pulse
   }
   ctx.strokeText(label,cx,row)
   ctx.fillText(label,cx,row)
   ctx.shadowBlur=0
  }
 }
 const marker=live?w-12:head
 function dot(f,color,r){
  if(!f)return
  const cy=y(midi(f))
  ctx.beginPath();ctx.arc(marker,cy,r,0,7);ctx.fillStyle=color;ctx.fill()
  ctx.strokeStyle=palette.paper;ctx.lineWidth=1.5;ctx.stroke()
 }
 dot(reference,'#e4a234',7)
 if(comparing)dot(mic,inTune?'#14c880':'#25aad8',inTune?5:7)
 ctx.restore()
 for(let s=live?t-tick:Math.floor(end/tick)*tick;s>=start;s-=tick){
  if(x(s)<w-18&&x(s)>margin+15&&(live||s>=0))
   text(live?'-'+Math.round(t-s)+'s':clock(s),x(s),h-10,palette.soft,11)
 }
 scrollLyrics(t)
}
