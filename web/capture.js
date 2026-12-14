// Batch ~20 ms at a time. The audio thread only copies samples.
class Capture extends AudioWorkletProcessor {
  constructor(){
    super()
    this.block=new Float32Array(Math.ceil(sampleRate*.02/128)*128)
    this.at=0
  }
  process(inputs){
    const channel=inputs[0]?.[0]
    if(channel){
      this.block.set(channel,this.at)
      this.at+=channel.length
      if(this.at===this.block.length){
        this.port.postMessage(this.block,[this.block.buffer])
        this.block=new Float32Array(this.at)
        this.at=0
      }
    }
    return true
  }
}
registerProcessor('capture',Capture)
