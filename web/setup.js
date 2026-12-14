'use strict'
const el=id=>document.getElementById(id)
let timer,shown=false,action=''
const size=n=>{
 if(n>=1024**3)return (n/1024**3).toFixed(2)+' GB'
 if(n>=1024**2)return (n/1024**2).toFixed(1)+' MB'
 if(n>=1024)return Math.ceil(n/1024)+' KB'
 return n+' B'
}
const speedText=bps=>bps>0?size(bps)+'/s':''
async function request(op,body={}){
 const response=await fetch('api/setup-'+op,{method:'POST',headers:{'X-Yinyu':'1','Content-Type':'application/json'},body:JSON.stringify(body)})
 const result=await response.json()
 if(!response.ok)throw Error(result.error)
 return result
}
async function refresh(){
 clearTimeout(timer)
 try{
  const s=await request('status')
  if(s.ready&&!s.busy){location.replace('index.html');return}
  if(!s.busy)shown=true
  el('message').textContent=s.message
  el('details').hidden=!shown
  if(shown){
   const total=s.items.reduce((a,r)=>a+r.missing,0)
   const remain=Math.max(0,(s.totalBytes||0)-(s.doneBytes||0))
   el('heading').textContent=total?'练唱模型未就绪':'分析环境未就绪'
   el('intro').textContent=total
    ?'还需下载 '+size(remain)+'（共 '+size(s.totalBytes||total)+'）。支持按模型切换下载链接、断点续传与清理未完成缓存。'
    :'安装分析组件后即可练唱。首次安装需要联网，已有模型会保留。'
   el('error').textContent=s.error

   const hasMulti=s.items.some(r=>r.missing&&r.sources&&r.sources.length>1)
   el('source-bar').hidden=!hasMulti
   el('global-source').disabled=!!s.busy

   const showProg=total>0&&(s.downloading||(s.doneBytes||0)>0)
   el('progress-box').hidden=!showProg
   if(showProg){
    const pct=s.totalBytes?Math.min(100,(100*(s.doneBytes||0)/s.totalBytes)):0
    el('prog-label').textContent=s.downloading
     ?(s.activeName?('正在下载 '+s.activeName+(s.activeSource?' · '+s.activeSource:'')):'正在下载')
     :'已下载进度（可继续下载）'
    const spd=s.downloading?speedText(s.speed):''
    el('prog-meta').textContent=pct.toFixed(1)+'% · '+size(s.doneBytes||0)+' / '+size(s.totalBytes||0)+(spd?' · '+spd:'')
    el('prog-fill').style.width=pct.toFixed(1)+'%'
   }

   el('items').replaceChildren()
   for(const row of [...s.items,{name:'本地分析组件',runtime:true}]){
    const li=document.createElement('li')
    const top=document.createElement('div');top.className='row-top'
    const left=document.createElement('div');left.className='row-left'
    const name=document.createElement('span');name.className='row-name';name.textContent=row.name
    left.append(name)

    if(!row.runtime&&row.missing&&row.sources&&row.sources.length>1){
     const sel=document.createElement('select');sel.className='item-src';sel.disabled=!!s.busy
     const autoOpt=document.createElement('option');autoOpt.value='auto';autoOpt.textContent='自动切换';sel.append(autoOpt)
     for(const src of row.sources){
      const opt=document.createElement('option');opt.value=src.id;opt.textContent=src.label;sel.append(opt)
     }
     sel.value=row.source||'auto'
     sel.onchange=async()=>{
      try{await request('source',{name:row.name,source:sel.value});await refresh()}
      catch(e){el('error').textContent=e.message}
     }
     left.append(sel)
    }

    const right=document.createElement('div');right.className='row-right'
    const status=document.createElement('span');status.className='row-status'
    if(row.runtime){
     status.textContent=s.env?'已安装':'待安装'
    }else if(!row.missing){
     status.textContent=row.checking?'校验中':'已就绪'
    }else if(row.active&&s.downloading){
     const p=row.total?Math.min(100,Math.floor(100*(row.done||0)/row.total)):0
     status.textContent='下载中 · '+p+'%（'+size(row.done||0)+' / '+size(row.total)+'）'
    }else if((row.done||0)>0){
     const p=row.total?Math.min(100,Math.floor(100*row.done/row.total)):0
     status.textContent='已缓存 '+p+'%（'+size(row.done)+' / '+size(row.total)+'）'
    }else{
     status.textContent=(row.invalid?'文件不匹配 · ':'待下载 · ')+size(row.missing)
    }
    right.append(status)

    if(!row.runtime&&row.missing&&!s.busy&&(row.cacheBytes>0||row.invalid)){
     const clr=document.createElement('button');clr.className='mini-btn';clr.textContent='清缓存'
     clr.onclick=async()=>{
      clr.disabled=true
      try{await request('clear-cache',{name:row.name});await refresh()}
      catch(e){el('error').textContent=e.message}
      finally{clr.disabled=false}
     }
     right.append(clr)
    }

    top.append(left,right)
    li.append(top)

    if(!row.runtime&&row.missing&&(row.active||(row.done||0)>0)){
     const bar=document.createElement('div');bar.className='mini-bar'
     const fill=document.createElement('i')
     const p=row.total?Math.min(100,100*(row.done||0)/row.total):0
     fill.style.width=p.toFixed(1)+'%'
     bar.append(fill)
     li.append(bar)
    }

    li.classList.toggle('need',row.runtime?!s.env:!!row.missing)
    el('items').append(li)
   }

   el('install').hidden=s.env||s.busy
   el('download').hidden=!total||s.busy
   el('download').textContent=(s.cacheBytes||0)>0?'继续下载模型':'下载缺少的模型'
   el('clear-cache').hidden=s.busy||!(s.cacheBytes>0||s.items.some(r=>r.invalid))
   el('clear-cache').textContent=s.cacheBytes>0?'清理未完成缓存（'+size(s.cacheBytes)+'）':'清理损坏缓存'
   el('python').hidden=!s.error.includes('Python 3.13')||s.busy
   el('pause').hidden=!s.downloading
   el('choose').hidden=el('retry').hidden=s.busy
  }
  if(s.busy)timer=setTimeout(refresh,250)
 }catch(e){
  shown=true;el('details').hidden=false
  el('error').textContent=e.message
 }
}
el('global-source').onchange=async()=>{
 const sel=el('global-source')
 try{await request('source',{name:'*',source:sel.value});await refresh()}
 catch(e){el('error').textContent=e.message}
}
for(const btn of document.querySelectorAll('footer button')){
 btn.onclick=async()=>{
  clearTimeout(timer);action=btn.id;btn.disabled=true
  try{await request(action);await refresh()}
  catch(e){el('error').textContent=e.message}
  finally{btn.disabled=false}
 }
}
refresh()
