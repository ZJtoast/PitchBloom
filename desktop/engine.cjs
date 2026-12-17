'use strict'
const {spawn}=require('node:child_process')
const path=require('node:path')
const fs=require('node:fs')
const readline=require('node:readline')

const pythonIn=(home,bundled)=>{
  const local=path.join(home,'.venv','Scripts','python.exe')
  if(fs.existsSync(local))return local
  if(bundled&&fs.existsSync(bundled))return bundled
  return local
}

class Engine {
  constructor(home,src,models,bundled,script='main.py'){
    this.home=home
    this.script=path.join(src,script)
    this.models=models
    this.bundled=bundled
    this.queue=[]
    this.recording=false
    this.child=null
  }
  open(){
    const py=pythonIn(this.home,this.bundled)
    const env={...process.env,PITCHBLOOM_HOME:this.home,PYTHONUTF8:'1',PATH:path.dirname(py)+path.delimiter+(process.env.PATH||'')}
    if(this.models)env.PITCHBLOOM_MODELS=this.models
    delete env.PYTHONPATH
    const p=spawn(py,['-E','-X','utf8','-u',this.script],
      {cwd:this.home,windowsHide:true,stdio:['pipe','pipe','pipe'],env})
    this.child=p
    let log=''
    p.stderr.on('data',b=>{log=(log+b.toString()).slice(-1000)})
    const failed=err=>{
      if(this.child!==p)return
      this.child=null
      for(const job of this.queue.splice(0))job.reject(Error(err?.message||log||'分析进程已退出'))
    }
    p.stdin.on('error',failed)
    p.once('error',failed)
    p.once('close',()=>failed())
    readline.createInterface({input:p.stdout}).on('line',line=>{
      if(this.child!==p)return
      const current=this.queue.shift()
      if(!current)return
      try{
        const data=JSON.parse(line)
        if(data.error)throw Error(data.error)
        if(current.action==='record')this.recording=true
        if(current.action==='save')this.recording=false
        current.resolve(data.value)
      }catch(e){current.reject(e)}
    })
  }
  call(action,payload={}){
    if(!this.child)this.open()
    return new Promise((resolve,reject)=>{
      this.queue.push({action,resolve,reject})
      this.child.stdin.write(JSON.stringify({...payload,action})+'\n')
    })
  }
  async close(){
    const p=this.child
    if(!p||p.exitCode!==null)return
    const finished=new Promise(resolve=>p.once('close',resolve))
    p.stdin.end()
    await finished
  }
}
function run(file,args,env,cwd,status){
  return new Promise((resolve,reject)=>{
    const p=spawn(file,args,{cwd,env,windowsHide:true,stdio:['ignore','pipe','pipe']})
    let last=''
    for(const stream of [p.stdout,p.stderr]){
      stream.on('data',buf=>{last=buf.toString().trim().split('\n').at(-1).slice(0,160);status(last)})
    }
    p.once('error',reject)
    p.once('close',code=>code?reject(Error(last||'安装失败，请检查网络与 Python 环境')):resolve())
  })
}
async function install(home,src,status){
  const env={...process.env,PYTHONUTF8:'1'}
  const python=pythonIn(home)
  fs.mkdirSync(home,{recursive:true})
  if(!fs.existsSync(python)){
    try{await run('py',['-3.13','-m','venv','.venv'],env,home,status)}
    catch{throw Error('需要 Python 3.13 x64 和 Python Launcher。安装后请重试。')}
  }
  const pip=['-m','pip','install','--disable-pip-version-check']
  try{await run(python,['-c','import torch,torchaudio'],env,home,status)}
  catch{await run(python,[...pip,'--index-url','https://download.pytorch.org/whl/cpu','torch==2.11.0','torchaudio==2.11.0'],env,home,status)}
  await run(python,[...pip,'-r',path.join(src,'requirements.txt')],env,home,status)
}
module.exports={Engine,install,pythonIn}
