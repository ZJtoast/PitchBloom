import zipfile
from model_store import model_file
import threading
import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F
import torchaudio


class BiGRU(nn.Module):
    def __init__(self, input_features, hidden_features, num_layers):
        super().__init__()
        self.gru = nn.GRU(
            input_features,
            hidden_features,
            num_layers=num_layers,
            batch_first=True,
            bidirectional=True,
        )

    def forward(self, x):
        return self.gru(x)[0]


class ConvBlockRes(nn.Module):
    def __init__(self, in_channels, out_channels, momentum=0.01):
        super().__init__()
        self.conv = nn.Sequential(
            nn.Conv2d(in_channels, out_channels, (3, 3), (1, 1), (1, 1), bias=False),
            nn.BatchNorm2d(out_channels, momentum=momentum),
            nn.ReLU(),
            nn.Conv2d(out_channels, out_channels, (3, 3), (1, 1), (1, 1), bias=False),
            nn.BatchNorm2d(out_channels, momentum=momentum),
            nn.ReLU(),
        )
        if in_channels != out_channels:
            self.shortcut = nn.Conv2d(in_channels, out_channels, (1, 1))
            self.is_shortcut = True
        else:
            self.is_shortcut = False

    def forward(self, x):
        if self.is_shortcut:
            return self.conv(x) + self.shortcut(x)
        return self.conv(x) + x


class ResEncoderBlock(nn.Module):
    def __init__(self, in_channels, out_channels, kernel_size, n_blocks=1, momentum=0.01):
        super().__init__()
        self.conv = nn.ModuleList()
        self.conv.append(ConvBlockRes(in_channels, out_channels, momentum))
        for _ in range(n_blocks - 1):
            self.conv.append(ConvBlockRes(out_channels, out_channels, momentum))
        self.kernel_size = kernel_size
        if kernel_size is not None:
            self.pool = nn.AvgPool2d(kernel_size=kernel_size)

    def forward(self, x):
        for conv in self.conv:
            x = conv(x)
        if self.kernel_size is not None:
            return x, self.pool(x)
        return x


class Encoder(nn.Module):
    def __init__(self, in_channels, in_size, n_encoders, kernel_size, n_blocks, out_channels=16, momentum=0.01):
        super().__init__()
        self.bn = nn.BatchNorm2d(in_channels, momentum=momentum)
        self.layers = nn.ModuleList()
        for _ in range(n_encoders):
            self.layers.append(ResEncoderBlock(in_channels, out_channels, kernel_size, n_blocks, momentum))
            in_channels = out_channels
            out_channels *= 2

    def forward(self, x):
        concat_tensors = []
        x = self.bn(x)
        for layer in self.layers:
            t, x = layer(x)
            concat_tensors.append(t)
        return x, concat_tensors


class Intermediate(nn.Module):
    def __init__(self, in_channels, out_channels, n_inters, n_blocks, momentum=0.01):
        super().__init__()
        self.layers = nn.ModuleList()
        self.layers.append(ResEncoderBlock(in_channels, out_channels, None, n_blocks, momentum))
        for _ in range(n_inters - 1):
            self.layers.append(ResEncoderBlock(out_channels, out_channels, None, n_blocks, momentum))

    def forward(self, x):
        for layer in self.layers:
            x = layer(x)
        return x


class ResDecoderBlock(nn.Module):
    def __init__(self, in_channels, out_channels, stride, n_blocks=1, momentum=0.01):
        super().__init__()
        out_padding = (0, 1) if stride == (1, 2) else (1, 1)
        self.conv1 = nn.Sequential(
            nn.ConvTranspose2d(in_channels, out_channels, (3, 3), stride, (1, 1), out_padding, bias=False),
            nn.BatchNorm2d(out_channels, momentum=momentum),
            nn.ReLU(),
        )
        self.conv2 = nn.ModuleList()
        self.conv2.append(ConvBlockRes(out_channels * 2, out_channels, momentum))
        for _ in range(n_blocks - 1):
            self.conv2.append(ConvBlockRes(out_channels, out_channels, momentum))

    def forward(self, x, concat_tensor):
        x = self.conv1(x)
        x = torch.cat((x, concat_tensor), dim=1)
        for conv in self.conv2:
            x = conv(x)
        return x


class Decoder(nn.Module):
    def __init__(self, in_channels, n_decoders, stride, n_blocks, momentum=0.01):
        super().__init__()
        self.layers = nn.ModuleList()
        for _ in range(n_decoders):
            out_channels = in_channels // 2
            self.layers.append(ResDecoderBlock(in_channels, out_channels, stride, n_blocks, momentum))
            in_channels = out_channels

    def forward(self, x, concat_tensors):
        for i, layer in enumerate(self.layers):
            x = layer(x, concat_tensors[-1 - i])
        return x


class DeepUnet(nn.Module):
    def __init__(self, kernel_size, n_blocks, en_de_layers=5, inter_layers=4, in_channels=1, en_out_channels=16):
        super().__init__()
        self.encoder = Encoder(in_channels, 128, en_de_layers, kernel_size, n_blocks, en_out_channels)
        self.intermediate = Intermediate(
            en_out_channels * (2 ** (en_de_layers - 1)),
            en_out_channels * (2 ** en_de_layers),
            inter_layers,
            n_blocks,
        )
        self.decoder = Decoder(en_out_channels * (2 ** en_de_layers), en_de_layers, kernel_size, n_blocks)

    def forward(self, x):
        x, concat_tensors = self.encoder(x)
        x = self.intermediate(x)
        x = self.decoder(x, concat_tensors)
        return x


class E2E(nn.Module):
    def __init__(self, n_blocks=4, n_gru=1, kernel_size=(2, 2), en_de_layers=5, inter_layers=4,
                 in_channels=1, en_out_channels=16):
        super().__init__()
        self.unet = DeepUnet(kernel_size, n_blocks, en_de_layers, inter_layers, in_channels, en_out_channels)
        self.cnn = nn.Conv2d(en_out_channels, 3, (3, 3), padding=(1, 1))
        self.fc = nn.Sequential(
            BiGRU(3 * 128, 256, n_gru),
            nn.Linear(512, 360),
            nn.Dropout(0.25),
            nn.Sigmoid(),
        )

    def forward(self, mel):
        mel = mel.transpose(-1, -2).unsqueeze(1)
        x = self.cnn(self.unet(mel)).transpose(1, 2).flatten(-2)
        return self.fc(x)


class MelSpectrogram(nn.Module):
    def __init__(self, is_half, n_mel_channels=128, sampling_rate=16000,
                 win_length=1024, hop_length=160, mel_fmin=30.0, mel_fmax=8000.0, clamp=1e-5):
        super().__init__()
        self.is_half = is_half
        self.n_fft = win_length
        self.win_length = win_length
        self.hop_length = hop_length
        self.clamp = clamp

        mel_basis = torchaudio.functional.melscale_fbanks(
            n_freqs=win_length // 2 + 1,
            f_min=mel_fmin,
            f_max=mel_fmax,
            n_mels=n_mel_channels,
            sample_rate=sampling_rate,
            norm="slaney",
            mel_scale="htk",
        ).T.contiguous()
        self.register_buffer("mel_basis", mel_basis)
        self.register_buffer("hann_window", torch.hann_window(win_length))

    def forward(self, audio):
        # audio: [B, T] float32
        fft = torch.stft(
            audio,
            n_fft=self.n_fft,
            hop_length=self.hop_length,
            win_length=self.win_length,
            window=self.hann_window,
            center=True,
            return_complex=True,
        )
        magnitude = torch.abs(fft)
        mel = torch.matmul(self.mel_basis, magnitude)
        log_mel = torch.log(torch.clamp(mel, min=self.clamp))
        return log_mel.half() if self.is_half else log_mel


class RMVPEEngine:
    """Thread-safe GPU-accelerated RMVPE vocal pitch extractor."""

    def __init__(self, model_path, device=None, is_half=None):
        if device is None:
            device = "cuda" if torch.cuda.is_available() else "cpu"
        if is_half is None:
            is_half = (device == "cuda")

        self.device = torch.device(device)
        self.is_half = bool(is_half and self.device.type == "cuda")
        self._lock = threading.Lock()

        model = E2E(4, 1, (2, 2))
        # Map modern checkpoints instead of allocating a second full copy in RAM.
        ckpt = torch.load(model_path, map_location="cpu", weights_only=True,
                          mmap=zipfile.is_zipfile(model_path))
        model.load_state_dict(ckpt)
        del ckpt
        model.eval()
        if self.is_half:
            model = model.half()
        self.model = model.to(self.device)

        self.mel_extractor = MelSpectrogram(is_half=self.is_half).to(self.device)
        self.cents_mapping = 20.0 * np.arange(-4,364) + 1997.3794084376191

        # Warm up CUDA kernels once at startup
        dummy = np.zeros(5120, dtype=np.float32)
        self.infer_latest(dummy, threshold=0.05)

    @torch.inference_mode()
    def infer_sequence(self, audio_16k, threshold=0.05):
        """Returns (f0_array_hz, confidence_array) at 10 ms per frame for 16 kHz mono audio."""
        orig_len = len(audio_16k)
        if orig_len < 1024:
            audio_16k = np.pad(audio_16k, (0, 1024 - orig_len), mode="constant")
        audio_t = torch.from_numpy(audio_16k).float().unsqueeze(0).to(self.device)
        with self._lock:
            mel = self.mel_extractor(audio_t)
            n_frames = mel.shape[-1]
            n_pad = (32 - (n_frames % 32)) % 32
            if n_pad > 0:
                mel = F.pad(mel, (0, n_pad), mode="reflect" if n_pad < n_frames else "replicate")
            hidden = self.model(mel)[0, :n_frames].float().cpu().numpy()

        # Local average decoding around argmax bin
        center = np.argmax(hidden, axis=1)
        conf = hidden[np.arange(len(center)), center]

        salience = np.pad(hidden, ((0, 0), (4, 4)))
        idx = center[:, None] + np.arange(9)[None, :]
        local_sal = np.take_along_axis(salience, idx, axis=1)
        local_cents = self.cents_mapping[idx]
        denom = np.sum(local_sal, axis=1) + 1e-12
        cents = np.sum(local_sal * local_cents, axis=1) / denom

        f0 = 10.0 * (2.0 ** (cents / 1200.0))
        f0[conf < threshold] = 0.0
        return f0, conf

    def infer_latest(self, audio_16k, threshold=0.05):
        """Returns (pitch_hz, confidence) for the latest frame of a rolling 16 kHz buffer."""
        f0, conf = self.infer_sequence(audio_16k, threshold=threshold)
        if len(f0) == 0:
            return 0.0, 0.0
        # Use frame -2 (10 ms behind edge) to avoid STFT right-boundary reflection artifacts
        idx = -2 if len(f0) >= 2 else -1
        return float(f0[idx]), float(conf[idx])


_SHARED_ENGINE = None
_SHARED_LOCK = threading.Lock()


def get_shared_rmvpe(model_path=None):
    global _SHARED_ENGINE
    with _SHARED_LOCK:
        if _SHARED_ENGINE is None:
            if model_path is None:
                model_path = model_file("rmvpe.pt")
            _SHARED_ENGINE = RMVPEEngine(model_path)
        return _SHARED_ENGINE
