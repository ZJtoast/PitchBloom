'use strict'
const path=require('node:path')
const {scan,verify,download}=require('./models.cjs')

// Optional, so missing translation files do not block recording or replay.
const repo='https://huggingface.co/guxiangzhuier/opus-mt-ja-zh-ct2-int8/resolve/095091cc2a8642db847f8d20359a68ead0723cf6/'
const files=[
 ['config.json',234,'93022870e65ce5864615f9bc688c8004a745d9cde30d2e991d2dd4513d6ade42'],
 ['source.spm',1312134,'25103859c8bbbe317e69b07551c55c53dc7943eebf078c56fbf5bc7f96d63289'],
 ['target.spm',1312134,'fe81460cde65383464718c26789ff8c5d818719c3f2c2c3cd36f42532579c56e'],
 ['shared_vocabulary.json',1427317,'7070c03f37d0671cdf4400ca77504ea6ffbc5084aeb2e6d0e89e0001fb5edd51'],
 ['model.bin',79568155,'7ab464d2b671fa1f1245e5565bf1fca90bbeefdcfb8b2fc88e80839bd31f746e']
].map(([file,bytes,sha256])=>({name:'日译中',root:'models',file:'opus-mt-ja-zh/'+file,bytes,sha256,url:repo+file}))

function translationService(roots,createWorker,get,confirm){
 let folder,worker,idle,pending,controller,progress=''
 async function prepare(signal){
  const rows=scan(roots(),files)
  progress='正在检查日译中模型…'
  await verify(rows,{})
  const missing=rows.filter(row=>row.state!=='ok')
  if(missing.length){
   const total=missing.reduce((sum,r)=>sum+r.bytes,0)
   if(signal.aborted||!await confirm(Math.ceil(total/1e6)))return false
   let done=0
   for(const row of missing){
    signal.throwIfAborted()
    await download(row,get,n=>{
     progress='正在下载日译中模型 '+Math.floor(100*(done+n)/total)+'%'
    },signal)
    done+=row.bytes
   }
  }
  folder=path.dirname(rows[0].path)
  return true
 }
 async function close(){
  clearTimeout(idle)
  controller?.abort()
  const current=worker
  worker=null
  await current?.close()
 }
 async function call(action,{lines}={}){
  if(action==='translation-progress')return progress
  if(action==='translation-stop'){await close();return true}
  if(action==='translation-prepare'){
   if(folder)return true
   if(!pending){
    controller=new AbortController()
    pending=prepare(controller.signal).finally(()=>{pending=null;controller=null;progress=''})
   }
   return pending
  }
  if(action!=='translation-batch'||!folder||!Array.isArray(lines)||!lines.length||lines.length>8||
     lines.some(line=>typeof line!=='string'||!line.length||line.length>256))throw Error('无效的翻译请求')
  clearTimeout(idle)
  const current=worker??=createWorker()
  try{return await current.call('translate',{folder,lines})}
  finally{
   if(worker===current&&!current.queue.length)idle=setTimeout(close,60000)
  }
 }
 return {call,close}
}
module.exports={translationService,files}
