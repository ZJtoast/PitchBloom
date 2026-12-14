'use strict'
const el=id=>document.getElementById(id)
let timer,shown=false,action=''
const size=n=>n>1024**3?(n/1024**3).toFixed(2)+' GB':Math.ceil(n/1024**2)+' MB'
async function request(op){
 const response=await fetch('api/setup-'+op,{method:'POST',headers:{'X-Yinyu':'1'},body:'{}'})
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
   el('heading').textContent=total?'练唱模型未就绪':'分析环境未就绪'
   el('intro').textContent=total?'还需下载 '+size(total)+'。已有模型可以直接选目录，校验通过后即可练唱。':'安装分析组件后即可练唱。首次安装需要联网，已有模型会保留。'
   el('error').textContent=s.error
   el('items').replaceChildren()
   for(const row of [...s.items,{name:'本地分析组件',runtime:true}]){
    const li=document.createElement('li'),name=document.createElement('span'),status=document.createElement('span')
    name.textContent=row.name
    status.textContent=row.runtime?(s.env?'已安装':'待安装'):row.missing?(row.invalid?'文件不匹配 · ':'待下载 · ')+size(row.missing):row.checking?'校验中':'已就绪'
    li.classList.toggle('need',row.runtime?!s.env:!!row.missing)
    li.append(name,status);el('items').append(li)
   }
   el('install').hidden=s.env||s.busy
   el('download').hidden=!total||s.busy
   el('python').hidden=!s.error.includes('Python 3.13')||s.busy
   el('pause').hidden=action!=='download'||!s.busy
   el('choose').hidden=el('retry').hidden=s.busy
  }
  if(s.busy)timer=setTimeout(refresh,250)
 }catch(e){
  shown=true;el('details').hidden=false
  el('error').textContent=e.message
 }
}
for(const btn of document.querySelectorAll('button')){
 btn.onclick=async()=>{
  clearTimeout(timer);action=btn.id;btn.disabled=true
  try{await request(action);await refresh()}
  catch(e){el('error').textContent=e.message}
  finally{btn.disabled=false}
 }
}
refresh()