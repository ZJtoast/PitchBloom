'use strict'
const fs=require('node:fs')
const path=require('node:path')
const os=require('node:os')
const {createHash}=require('node:crypto')
const {pipeline}=require('node:stream/promises')
const {Readable,Transform}=require('node:stream')
const manifest=require('./weights.json')

function locations(home,override,env=process.env){
  const torch=env.TORCH_HOME || path.join(env.XDG_CACHE_HOME||path.join(os.homedir(),'.cache'),'torch')
  const shared=path.join(env.LOCALAPPDATA||os.homedir(),'PitchBloom','models')
  const roots=[override,env.PITCHBLOOM_MODELS,path.join(home,'models'),shared].filter(Boolean)
  return {torch:[torch],models:[...new Set(roots)]}
}

async function digest(file){
  const hash=createHash('sha256')
  for await(const block of fs.createReadStream(file,{highWaterMark:1024*1024}))hash.update(block)
  return hash.digest('hex')
}

function scan(roots,files=manifest){
  // A model and its tokenizer/configuration must come from one folder.
  const groups=new Map()
  for(const item of files){
    if(!groups.has(item.name))groups.set(item.name,[])
    groups.get(item.name).push(item)
  }
  const rows=[]
  for(const group of groups.values()){
    const folders=roots[group[0].root]
    const primary=group.find(f=>f.bytes===Math.max(...group.map(i=>i.bytes)))
    const root=folders.find(dir=>fs.existsSync(path.join(dir,primary.file))) || folders[0]
    for(const f of group){
      const file=path.join(root,f.file)
      const stat=fs.statSync(file,{throwIfNoEntry:false})
      rows.push({...f,path:file,stamp:stat?[stat.size,stat.mtimeMs,stat.ctimeMs].join(':'):'',
        state:!stat?'missing':stat.isFile()&&stat.size===f.bytes?'check':'invalid'})
    }
  }
  return rows
}

async function verify(rows,cache,onProgress=()=>{}){
  for(const row of rows){
    if(row.state!=='check')continue
    const key=row.stamp+':'+row.sha256
    if(cache[row.path]!==key){
      onProgress(row)
      if(await digest(row.path)!==row.sha256){row.state='invalid';continue}
      cache[row.path]=key
    }
    row.state='ok'
  }
  return rows
}

function mirrorUrls(url){
  const list=[]
  if(url.startsWith('https://huggingface.co/')){
    list.push(url.replace('https://huggingface.co/','https://hf-mirror.com/'))
    list.push(url)
  }else if(url.startsWith('https://github.com/')){
    list.push(url)
    list.push('https://gh-proxy.com/'+url)
  }else{
    list.push(url)
  }
  return list
}

async function downloadFrom(row,url,get,progress,signal){
  const partial=row.path+'.part'
  fs.mkdirSync(path.dirname(row.path),{recursive:true})
  let start=fs.statSync(partial,{throwIfNoEntry:false})?.size||0
  if(start>=row.bytes)start=0
  const response=await get(url,{headers:start?{Range:'bytes='+start+'-'}:{},signal})
  if(!response.ok)throw Error(row.name+' 下载失败（HTTP '+response.status+'）')
  if(response.status===206){
    if(!response.headers.get('content-range')?.startsWith('bytes '+start+'-'))throw Error('下载进度不匹配，请重试')
  }else start=0
  let done=start
  await pipeline(Readable.fromWeb(response.body),new Transform({transform(data,encoding,next){
    done+=data.length
    if(done>row.bytes)return next(Error(row.name+' 下载内容大小不符'))
    progress(done)
    next(null,data)
  }}),fs.createWriteStream(partial,{flags:start?'a':'w'}),{signal})
  if(done!==row.bytes)throw Error('下载未完成，可继续下载')
  if(await digest(partial)!==row.sha256){
    fs.renameSync(partial,partial+'.invalid-'+Date.now())
    throw Error(row.name+' 校验失败，未替换原文件')
  }
  const backup=row.path+'.backup-'+Date.now()
  if(fs.existsSync(row.path))fs.renameSync(row.path,backup)
  try{fs.renameSync(partial,row.path)}
  catch(error){if(fs.existsSync(backup))fs.renameSync(backup,row.path);throw error}
}

async function download(row,get,progress,signal){
  const urls=mirrorUrls(row.url)
  let lastErr=null
  for(const url of urls){
    try{
      await downloadFrom(row,url,get,progress,signal)
      return
    }catch(err){
      if(err?.name==='AbortError'||signal?.aborted)throw err
      lastErr=err
    }
  }
  throw lastErr||Error(row.name+' 下载失败')
}
module.exports={locations,scan,verify,download}
