'use strict'

// Keep complete sung phrases for translation. The smaller reading groups
// still control the original karaoke strip and its individual syllables.
function japaneseLines(track,language){
 const words=track?.words||[], groups=track?.groups||[]
 const starts=new Set(groups.map(g=>g[0])), japanese=new Set()
 for(const [a,b] of groups)for(let i=a;i<b;i++)japanese.add(i)
 const lines=[]
 let current=null
 for(const [i,w] of words.entries()){
  if((w.lang||(japanese.has(i)?'ja':language))!=='ja'||!w.text.trim()){
   current=null
   continue
  }
  const gap=current?w.start-current.end:0
  if(!current||gap>=.48||/[。！？!?]$/.test(current.text)||
     current.text.length+w.text.length>26||w.end-current.start>7||
     (starts.has(i)&&(current.text.length>=15||w.start-current.start>=4.8||
                         (gap>=.26&&current.text.length>=6)))){
   if(current&&gap>=0&&gap<.16)current.end=w.start
   current={start:w.start,end:w.end,text:''}
   lines.push(current)
  }
  current.text+=w.text.trim()
  current.end=w.end
 }
 return lines
}

function createTranslation(button,row,storage,request,clock,notifyError){
 const key='pitchbloom.jaTranslation'
 const cache=new Map()
 let enabled=storage.getItem(key)==='on',activeTrack=null,lines=[],generation=0,pending='',resized=false
 button.setAttribute('aria-pressed',enabled)

 function at(t){
  let left=0,right=lines.length
  while(left<right){
   const mid=(left+right)>>1
   if(lines[mid].end<=t)left=mid+1
   else right=mid
  }
  return left
 }
 function show(t){
  if(row.hidden)return
  const line=lines[at(t)]
  const current=line&&t>=line.start?line:null
  const text=current?cache.get(current.text):''
  const status=pending||(current&&text===undefined?'正在翻译…':'')
  const value=status||text||''
  if(row.textContent===value&&!resized)return
  resized=false
  row.textContent=value
  row.toggleAttribute('data-pending',!!status)
  row.style.fontSize=''
  if(value&&!status){
   for(let size=18;size>=13&&row.scrollHeight>row.clientHeight;size--)row.style.fontSize=size+'px'
  }
 }
 function toggle(value){
  enabled=value
  button.setAttribute('aria-pressed',enabled)
  storage.setItem(key,enabled?'on':'off')
  if(!enabled)request('translation-stop').catch(()=>{})
  refresh()
 }
 button.onclick=()=>toggle(!enabled)
 async function translate(id){
  if(lines.every(line=>cache.has(line.text)))return
  pending='正在准备日译中…'
  show(clock())
  const timer=setInterval(async()=>{
   try{
    const message=await request('translation-progress')
    if(id===generation&&pending&&message){pending=message;show(clock())}
   }catch{}
  },500)
  let prepared
  try{prepared=await request('translation-prepare')}
  finally{clearInterval(timer)}
  if(id!==generation)return
  if(!prepared){toggle(false);return}
  pending=''
  show(clock())
  // Re-evaluate the playhead for each batch so a seek gets priority.
  while(id===generation){
   const from=at(clock()),batch=new Set()
   for(let i=0;i<lines.length&&batch.size<4;i++){
    const source=lines[(from+i)%lines.length].text
    if(!cache.has(source))batch.add(source)
   }
   if(!batch.size)return
   const inputs=[...batch]
   const output=await request('translation-batch',{lines:inputs})
   if(id!==generation)return
   inputs.forEach((source,i)=>cache.set(source,output[i]))
   show(clock())
  }
 }
 function refresh(){
  const id=++generation
  pending=''
  row.hidden=!enabled||!lines.length
  row.textContent=''
  if(row.hidden)return
  show(clock())
  translate(id).catch(error=>{
   if(id!==generation)return
   toggle(false)
   notifyError(error.message)
  })
 }
 function load(track,language){
  if(track===activeTrack){resized=true;return}
  activeTrack=track
  lines=japaneseLines(track,language)
  button.hidden=!lines.length
  if(cache.size>2000)cache.clear()
  refresh()
 }
 return {load,show}
}

if(typeof module!=='undefined')module.exports={japaneseLines,createTranslation}
else window.japaneseTranslation=createTranslation($('translateJa'),$('translationLine'),localStorage,
 (action,data)=>api(action,data),()=>audio.currentTime,msg=>notify(msg))
