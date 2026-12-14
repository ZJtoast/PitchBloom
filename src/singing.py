"""Short, overlapping microphone frames on the CPU, independent of the music model."""
import numpy as np


def detect(mono, rate, threshold=-55.):
    # Keep enough samples per cycle for high voices while bounding FFT work.
    stride=max(1,rate//12000)
    wave=mono[:len(mono)//stride*stride].reshape(-1,stride).mean(1,dtype=np.float64)
    wave-=wave.mean()
    if np.mean(wave*wave)<10**(threshold/10):
        return 0.
    size=1<<(2*len(wave)-1).bit_length()
    spectrum=np.fft.rfft(wave,size)
    auto=np.fft.irfft(spectrum.real**2+spectrum.imag**2,size)
    energy=np.r_[0.,np.cumsum(wave*wave)]
    fs=rate/stride
    lags=np.arange(1,min(int(fs/55)+2,len(wave)//2))
    norm=energy[-1]-energy[lags]+energy[len(wave)-lags]
    sim=2*auto[lags]/np.maximum(norm,1e-14)
    maxima=np.flatnonzero((sim[1:-1]>sim[:-2]) & (sim[1:-1]>=sim[2:]))+1
    maxima=maxima[(maxima+1>=fs/1350)&(sim[maxima]>.60)]
    if not len(maxima):
        return 0.
    left,mid,right=sim[maxima-1],sim[maxima],sim[maxima+1]
    delta=(left-right)*.5/(left-2*mid+right)
    peaks=mid-.25*(left-right)*delta
    best=peaks.max()
    selected=np.argmax(peaks>=best*(.985 if best>.96 else .93))
    return float(fs/(maxima[selected]+1+delta[selected]))
