# 开源协议与第三方组件声明

## 本项目开源协议

　　PitchBloom 源代码与桌面端分发程序采用 **GNU General Public License v3.0 or later（GPL-3.0-or-later）** 协议开源，完整许可原文见仓库根目录 [LICENSE](LICENSE)。

## 第三方代码库与运行依赖

　　本项目及 Windows 打包版本内置的第三方开源依赖均与 `GPL-3.0-or-later` 兼容：

| 组件 | 开源协议 | 用途 |
| --- | --- | --- |
| Electron | MIT | Windows 桌面窗口壳层 |
| PyTorch / Torchaudio | BSD-3-Clause | 本地推理运行库 |
| faster-whisper / CTranslate2 | MIT | 语音歌词识别 |
| PyKakasi 2.3.0 | GPL-3.0-or-later | 日语词法与假名空耳转换 |
| BudouX 0.10.5 | Apache-2.0 | 日语分词断句 |
| pypinyin / OpenCC / PyAudioWPatch | MIT / Apache-2.0 | 拼音、繁简转换与 Windows 系统内录 |

## 外部模型权重说明

　　本仓库及 Windows 安装包、ZIP 分发包**均不包含任何第三方模型权重文件**。首次启动软件时由用户自行从对应上游来源或镜像下载到本地使用，各模型权重受其各自上游许可约束：

- **RMVPE**（音高提取）：请遵守其上游仓库许可条款。
- **Whisper Large-v3-Turbo**（歌词识别）：MIT 许可。
- **BS-RoFormer / HDEMUCS**（人声分离）：MIT 许可。
- **Meta MMS_FA**（词级声学强制对齐）：[CC BY-NC 4.0](https://docs.pytorch.org/audio/2.4.0/generated/torchaudio.pipelines.MMS_FA.html)，**仅限非商业用途**。

## 使用边界

　　本软件与配套流程仅面向个人练唱与学习用途。请勿将本软件及其生成的音频、分轨或衍生文件用于商业用途，亦请勿内录、二次分发受版权保护的商业音乐作品。
