// 10 ms sample clock. No DOM, model or platform dependencies.
'use strict'
const midi = hz => 69 + 12 * Math.log2(hz / 440)
const cents = (a,b) => 1200 * Math.log2(a/b)
const median = values => values.sort((a,b)=>a-b)[values.length>>1]

// Normalized squared difference with the first strong period as fundamental.
// The longer window only revises older samples. It never moves their timestamps.
class Pitch {
  constructor(rate) {
    this.rate = rate
    this.skip = Math.max(1, Math.floor(rate / 12000))
    this.fs = rate / this.skip
    this.wave = new Float32Array(Math.ceil(this.fs * .09))
    this.score = new Float64Array(Math.ceil(this.fs / 55) + 4)
  }
  read(pcm, center, refine=false) {
    const {fs,skip,wave:x,score:c} = this
    const radius = Math.floor(fs * (refine ? .038 : .021))
    const first = Math.max(0,center-radius*skip), last = Math.min(pcm.length,center+radius*skip)
    let n=0, sum=0, power=0, count=0
    for(let i=first;i+skip<=last;i+=skip){
      let s=0
      for(let j=i;j<i+skip;j++) s+=pcm[j]
      s/=skip
      x[n++]=s
      sum+=s
      if(Math.abs(i-center)<fs*skip*.005){power+=s*s; count++}
    }
    const db=10*Math.log10(power/Math.max(count,1)+1e-12)
    if(db < -70 || n < fs*.014) return [0,db,0]
    const mean=sum/n
    let energy=0
    for(let i=0;i<n;i++){x[i]-=mean;energy+=x[i]*x[i]}
    const max=Math.min(Math.floor(n*.55),Math.ceil(fs/55)+1)
    let denom=2*energy, best=0
    c[0]=1
    for(let lag=1;lag<=max;lag++){
      denom-=x[lag-1]**2+x[n-lag]**2
      let cross=0
      for(let i=lag;i<n;i++) cross+=x[i]*x[i-lag]
      c[lag]=2*cross/(denom+1e-12)
    }
    // Interpolate peak heights as well as periods so a harmonic landing
    // between samples is not penalized against an integer-period overtone.
    const min=Math.max(2,Math.floor(fs/1300))
    for(let k=min;k<max;k++){
      if(c[k]<=c[k-1] || c[k]<c[k+1])continue
      const frac=.5*(c[k-1]-c[k+1])/(c[k-1]+c[k+1]-2*c[k])
      best=Math.max(best,c[k]-.25*(c[k-1]-c[k+1])*frac)
    }
    if(best < .61) return [0,db,best]
    const threshold=best*(refine&&best>.96?.986:.93)
    for(let k=min;k<max;k++){
      if(c[k]<=c[k-1] || c[k]<c[k+1])continue
      const frac=.5*(c[k-1]-c[k+1])/(c[k-1]+c[k+1]-2*c[k])
      const quality=c[k]-.25*(c[k-1]-c[k+1])*frac
      if(quality>=threshold)return [fs/(k+frac),db,quality]
    }
    return [0,db,0]
  }
}

function correct(frames,i) {
  // A quiet attack can be much softer than a held vowel. Only suppress a
  // spurious octave if both neighbours agree. Preserve real note changes.
  const [f,db,q]=frames[i]
  const left=frames[i-1],right=frames[i+1]
  if(!left || !right) return f
  const a=left[0], b=right[0]
  if(a && b && Math.abs(cents(a,b))<65){
    if(!f) return db>Math.min(left[1],right[1])-12 && q>.38 ? Math.sqrt(a*b) : 0
    if(Math.abs(Math.abs(cents(f,a))-1200)<75) return Math.sqrt(a*b)
    if(Math.abs(cents(f,a))<60) return median([a,b,f])
  }
  return f
}

// A note begins at the first changed sample, once the change persists.
// Unquantized Hz remains available for vibrato, slides and the tuner.
function notesFrom(hz,base=0) {
  const out=[]
  let start=-1,note,change=-1
  function finish(end){
    if(start<0 || end-start<3) return
    out.push({start:(base+start)/100,end:(base+end)/100,hz:median(Array.from(hz.slice(start,end)))})
  }
  for(let i=0;i<hz.length;i++){
    if(!hz[i]){finish(i);start=change=-1;continue}
    const p=midi(hz[i])
    if(start<0){start=i;note=p;continue}
    if(Math.abs(p-note)<.72){
      change=-1
      note+=.16*(p-note)
    } else {
      if(change<0) change=i
      if(i-change>=2){
        finish(change)
        start=change;note=p;change=-1
      }
    }
  }
  finish(hz.length)
  return out
}
if(typeof module!=='undefined') module.exports={Pitch,correct,notesFrom,cents}
