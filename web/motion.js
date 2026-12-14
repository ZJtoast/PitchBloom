'use strict'
// Pitch coordinates use MIDI (C4 = 60). The visible range grows with the window.
class NoteViewport {
  constructor(){
    this.center=this.origin=this.target=60
    this.check=-Infinity
    this.until=0
    this.duration=0
    this.velocity=this.initialVelocity=0
    this.started=0
    this.lastLive=null
    this.pendingSince=null
  }
  limit(value){return Math.min(96,Math.max(36,value))}
  reset(value){
    this.center=this.origin=this.target=this.limit(value)
    this.duration=0
    this.velocity=this.initialVelocity=0
    this.check=-Infinity
    this.until=0
    this.lastLive=null
    this.pendingSince=null
  }
  manual(value,now){
    this.reset(value)
    this.until=now+4
  }
  load(notes){
    if(notes.length)this.reset(this.middle(notes))
  }
  middle(notes){
    const values=notes.map(n=>Math.round(midi(n.hz))).sort((a,b)=>a-b)
    return (values[values.length>>1]+values[(values.length-1)>>1])/2
  }
  move(now){
    if(this.duration===0)return
    const u=Math.min(1,Math.max(0,(now-this.started)/this.duration))
    // Keep velocity continuous when the next phrase arrives mid-glide.
    const d=this.target-this.origin,v=this.initialVelocity
    const ease=u*u*u*(10+u*(-15+6*u))
    this.center=this.origin+d*ease+v*this.duration*u*(1-u)**3*(1+3*u)
    this.velocity=d*30*u*u*(1-u)**2/this.duration+v*(1-u)**2*(1+2*u-15*u*u)
    if(u===1)this.duration=0
  }
  // Live has no future context. Integrate actual singing time so that a
  // burst of short fragments never counts more than a sustained phrase.
  followLive(now,notes,time,rows){
    const dt=this.lastLive==null?0:Math.min(.05,Math.max(0,now-this.lastLive))
    this.lastLive=now
    if(now<this.until)return
    if(now-this.check>=.06){
      this.check=now
      let sum=0,total=0,recent=0
      const samples=[]
      for(const n of notes){
        if(!(n.hz>0)||n.start>time||n.end<time-1.65)continue
        const age=Math.max(0,time-n.end),length=Math.min(1.65,time-n.start)-age
        if(length<.055)continue
        const value=midi(n.hz)
        if(!Number.isFinite(value))continue
        const weight=Math.min(.85,length)*Math.exp(-age*1.45)*(n.conf<.28?.35:1)
        samples.push([value,weight])
        if(age<.22)recent+=length
        total+=weight
      }
      if(recent>0&&total>=.16){
        samples.sort((a,b)=>a[0]-b[0])
        let median=samples[0][0],half=total*.5
        for(const [value,weight] of samples){
          half-=weight
          if(half<=0){median=value;break}
        }
        // Limit the influence of a brief octave error on the phrase average.
        for(const [value,weight] of samples)
          sum+=weight*(median+Math.max(-3,Math.min(3,value-median)))
        const pitch=sum/total
        const band=Math.max(1.8,Math.min(4,rows*.19))
        const difference=pitch-this.center
        const direction=Math.sign(difference)
        if(Math.abs(difference)>band){
          if(this.pendingSince===null||direction!==this.direction){
            this.direction=direction
            this.pendingSince=now
          }
          const nearEdge=Math.abs(difference)>Math.max(4,rows/2-2)
          if(now-this.pendingSince>=(nearEdge?.10:.22)){
            this.target=this.limit(pitch-direction*band*.42)
          }
        }else{
          this.pendingSince=null
          if((this.target-this.center)*difference<0||Math.abs(difference)<band*.5)
            this.target=this.center
        }
      }else{
        this.pendingSince=null
        if(!recent)this.target=this.center
      }
    }
    const delta=this.target-this.center
    const desired=Math.max(-8,Math.min(8,delta*3.6))
    this.velocity+=(desired-this.velocity)*(1-Math.exp(-dt*8))
    this.center=this.limit(this.center+this.velocity*dt)
    this.duration=Math.abs(this.velocity)>.025||Math.abs(delta)>.025?1:0
    if(!this.duration)this.velocity=0
  }
  update(now,notes,time,span,speed,live,rows=16){
    if(live){this.followLive(now,notes,time,rows);return}
    if(this.lastLive!=null)this.reset(this.center)
    this.move(now)
    if(now<this.until||now-this.check<.12||!notes.length)return
    const lookahead=Math.min(2.25,Math.max(1.35,span*.43))*Math.max(.72,speed)
    const candidates=notes.filter(n=>n.end>=time-1&&n.start<=time+lookahead)
    const density=candidates.length*Math.max(.4,speed)/(1+lookahead)
    const tempo=Math.max(0,Math.min(1,(density-1)/3.5))
    if(now-this.check<.38-.24*tempo)return
    this.check=now
    const nearby=[]
    let weight=0,edge=false,playing=null
    for(const n of candidates){
      const ahead=n.start-time,age=Math.max(0,time-n.end)
      const value=Math.round(midi(n.hz))
      // A held note is current even after its midpoint. Keep some history
      // for stability, but move towards the next phrase before it starts.
      const current=ahead<=0&&age<=0
      if(current)playing=value
      const importance=current?2.5:ahead>0?2.35-.85*Math.min(1,ahead/lookahead):
          .45/(1+.8*age)
      if((current||ahead>0&&ahead<=1.5)&&Math.abs(value-this.center)>=Math.max(1.5,rows/2-2))edge=true
      weight+=importance
      nearby.push([value,importance])
    }
    if(!nearby.length)return
    const threshold=edge?.85:1.5
    let remaining=weight/2,goal=this.center
    for(const [value,w] of nearby.sort((a,b)=>a[0]-b[0])){
      remaining-=w
      if(remaining<=0){goal=value;break}
    }
    if(playing!==null){
      const safe=Math.max(0,rows/2-2)
      goal=Math.max(playing-safe,Math.min(playing+safe,goal))
    }
    goal=this.limit(goal)
    if(Math.abs(goal-this.target)<threshold)return
    this.origin=this.center
    this.target=goal
    this.duration=.82-.45*tempo
    const speedLimit=2*Math.abs(goal-this.center)/this.duration
    this.initialVelocity=Math.max(-speedLimit,Math.min(speedLimit,this.velocity))
    this.started=now
  }
}
if(typeof module!=='undefined')module.exports=NoteViewport
